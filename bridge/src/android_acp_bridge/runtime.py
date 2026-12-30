from __future__ import annotations

import secrets
import threading
import time
import sqlite3
import logging
from copy import deepcopy
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Protocol

from . import __version__
from .acp_agent import AcpAgentError, AcpAgentManager, AcpPromptRequest, AcpSessionBinding
from .agents import discover_agents
from .config import BridgeConfig
from .device_tokens import DeviceTokenStore
from .history import HistoryError, HistoryStore
from .pairing import PairingStore
from .account_pairing import AccountPairing, AccountPairingError
from .console_log import ConsoleLog
from .shared_state import ControlError, SharedState, prompt_digest
from .attachments import AttachmentStore, MAX_IMAGE_BYTES, IMAGE_MIME_TYPES, image_metadata
from .elicitation import validate_form, validate_answers


@dataclass(frozen=True)
class DeviceInfo:
    name: str
    platform: str
    app_version: str


class PairingDeniedError(Exception):
    pass


class InvalidPairingTokenError(Exception):
    pass


@dataclass
class PendingApproval:
    options: list[dict[str, Any]]
    condition: threading.Condition
    requested: dict[str, Any]
    emit: Callable[[dict[str, Any]], None] | None
    decision: str | None = None
    option_id: str | None = None
    answers: dict[str, Any] | None = None


@dataclass
class PromptOperation:
    chat_id: str
    operation_id: str
    agent_id: str
    workspace_path: str
    content: str
    session_id: str | None
    session_resumable: bool
    emit: Callable[[dict[str, Any]], None] | None
    responses: list[dict[str, Any]]
    completed: threading.Event
    state: str = "queued"
    waiters: list[Callable[[dict[str, Any]], None]] | None = None
    batch_members: list["PromptOperation"] | None = None
    source: str = "human"
    image: dict[str, Any] | None = None
    digest: str = ""
    background_result: str | None = None
    accepts_input: bool = True
    input_queue: deque["PromptOperation"] | None = None
    input_idle: threading.Event | None = None
    parent_operation_id: str | None = None
    input_failed: bool = False


class AgentManager(Protocol):
    def rename_session(self, chat_id: str, agent_id: str, workspace_path: str,
                       session_id: str | None, title: str) -> bool:
        ...

    def release_chat(self, chat_id: str) -> None:
        ...

    def prompt(
        self,
        request: AcpPromptRequest,
        permission_callback: Callable[[dict[str, Any]], str] | None = None,
        update_callback: Callable[[dict[str, Any]], None] | None = None,
        session_callback: Callable[[AcpSessionBinding], None] | None = None,
    ) -> list[dict[str, Any]]:
        ...

    def list_sessions(self, agent_id: str, workspace_path: str) -> list[dict[str, Any]]:
        ...

    def load_session(self, chat_id: str, agent_id: str, workspace_path: str, session_id: str) -> list[dict[str, Any]]:
        ...

    def resume_session(self, chat_id: str, agent_id: str, workspace_path: str, session_id: str) -> tuple[AcpSessionBinding, list[dict[str, Any]]]:
        ...

    def load_recent_session(self, chat_id: str, agent_id: str, workspace_path: str, session_id: str, limit: int) -> dict[str, Any]:
        ...

    def restore_session(
        self,
        chat_id: str,
        agent_id: str,
        workspace_path: str,
        session_id: str,
        session_resumable: bool,
        session_callback: Callable[[AcpSessionBinding], None],
    ) -> None:
        ...

    def refresh_config_options(
        self,
        chat_id: str,
        agent_id: str,
        workspace_path: str,
        session_id: str | None = None,
        session_resumable: bool = False,
        session_callback: Callable[[AcpSessionBinding], None] | None = None,
    ) -> list[dict[str, Any]]:
        ...

    def set_config_option(
        self,
        chat_id: str,
        agent_id: str,
        workspace_path: str,
        config_id: str,
        value: str,
        session_id: str | None = None,
        session_resumable: bool = False,
        session_callback: Callable[[AcpSessionBinding], None] | None = None,
    ) -> list[dict[str, Any]]:
        ...


class LocalClient(Protocol):
    def observe_request(self, payload: dict[str, Any]) -> None: ...
    def observe_event(self, event: dict[str, Any]) -> None: ...
    def confirm_pairing(self, device_name: str, code: str | None) -> bool: ...


class BridgeRuntime:
    def __init__(
        self,
        config: BridgeConfig,
        pairing_store: PairingStore,
        require_local_pairing_confirmation: bool = True,
        agent_manager: AgentManager | None = None,
        account_pairing_enabled: bool = False,
        console: ConsoleLog | None = None,
        local_client: LocalClient | None = None,
    ) -> None:
        self.config = config
        self.console = console or ConsoleLog()
        self.local_client = local_client
        self.pairing_store = pairing_store
        self.require_local_pairing_confirmation = require_local_pairing_confirmation
        self._device_tokens = DeviceTokenStore(config.device_token_store)
        self._console_pairing_lock = threading.Lock()
        self.account_pairing_enabled = account_pairing_enabled
        self._account_pairing = AccountPairing(self._pairing_result, self._confirm_account_pairing)
        self.agent_manager = agent_manager or AcpAgentManager(copilot_transport=config.copilot_transport)
        self._pending_approvals: dict[str, PendingApproval] = {}
        self._approval_results: dict[str, dict[str, Any]] = {}
        self._approval_answers: dict[str, dict[str, Any]] = {}
        self._prompt_queues: dict[str, deque[PromptOperation]] = {}
        self._active_prompts: dict[str, PromptOperation] = {}
        self._prompt_operations: dict[tuple[str, str], PromptOperation] = {}
        self._pre_cancelled_prompt_ids: set[tuple[str, str]] = set()
        self._cancelled_prompt_ids: dict[tuple[str, str], None] = {}
        self._prompt_lock = threading.RLock()
        self._chat_requests: dict[str, int] = {}
        self._chat_emitters: dict[str, Callable[[dict[str, Any]], None]] = {}
        self._chat_subscribers: dict[str, list[Callable[[dict[str, Any]], None]]] = {}
        self._event_logs: dict[str, list[dict[str, Any]]] = {}
        self._next_event_ids: dict[str, int] = {}
        self._event_generation = secrets.token_hex(16)
        self._chat_event_generations: dict[str, str] = {}
        self._chat_status: dict[str, str] = {}
        self._copilot_activity: dict[str, dict[str, Any]] = {}
        self._event_lock = threading.RLock()
        self._approval_lock = self._event_lock
        self._history = HistoryStore()
        self._history_loading_chats: set[str] = set()
        self._configuring_chats: set[str] = set()
        self.shared = SharedState(config.shared_state_store)
        from .tool_details import ToolDetails
        self.tool_details = ToolDetails(self.shared)
        self.attachments = AttachmentStore(self.shared)
        self._event_generation = self.shared.generation
        for workspace in config.workspaces:
            self.shared.workspace(workspace.absolute_path, workspace.id, workspace.display_name)
        for chat in self.shared.chats():
            chat_id = chat["chatId"]
            page = self.shared.events(chat_id, max(0, chat["revision"] - CHAT_EVENT_LOG_LIMIT), CHAT_EVENT_LOG_LIMIT)
            self._event_logs[chat_id] = page["events"]
            self._next_event_ids[chat_id] = chat["revision"] + 1
            self._chat_status[chat_id] = chat["status"]
            self._chat_event_generations[chat_id] = chat.get("eventGeneration", self._event_generation)
            if local_client:
                local_client.observe_request({"type": "chat.attach", **chat})

    def health_response(self) -> dict[str, Any]:
        return {
            "status": "ok", "bridgeVersion": __version__,
            "machineId": self.config.machine_name, "machineName": self.config.machine_name,
            "bridgeFingerprint": self.config.bridge_fingerprint,
            "accountPairing": self.account_pairing_enabled,
        }

    def account_pairing_request(self, body: Any) -> dict[str, Any]:
        if not self.account_pairing_enabled:
            raise AccountPairingError(403, "account_pairing_disabled")
        device = parse_device_info(body.get("device")) if isinstance(body, dict) else None
        if device is None or len(device.name) > 80 or any(ord(c) < 32 or ord(c) > 126 for c in device.name):
            raise AccountPairingError(400, "invalid_device_name")
        return self._account_pairing.request(device.name)

    def account_pairing_status(self, body: Any) -> dict[str, Any]:
        if not self.account_pairing_enabled:
            raise AccountPairingError(403, "account_pairing_disabled")
        if not isinstance(body, dict) or any(
            not isinstance(body.get(key), str) or not 1 <= len(body[key]) <= 128
            for key in ("requestId", "pollToken")
        ):
            raise AccountPairingError(400, "invalid_pairing_request")
        return self._account_pairing.poll(body["requestId"], body["pollToken"])

    def _confirm_account_pairing(self, device_name: str, code: str) -> bool:
        if not self._console_pairing_lock.acquire(blocking=False):
            return False
        try:
            if self.local_client is not None:
                return self.local_client.confirm_pairing(device_name, code)
            with self.console.pairing_prompt():
                print(f"\nNew phone pairing request (unverified device label: {device_name}).", flush=True)
                print(f"Compare code {code} with the code displayed in AgentLink on YOUR phone.", flush=True)
                return input("Do the codes match? Allow this phone to pair within 2 minutes? [y/N] ").strip().lower() in {"y", "yes"}
        finally:
            self._console_pairing_lock.release()

    def _pairing_result(self) -> dict[str, str]:
        return {
            "machineId": self.config.machine_name,
            "deviceToken": self.issue_device_token(),
            "bridgeFingerprint": self.config.bridge_fingerprint,
        }

    def agents_response(self) -> dict[str, Any]:
        return {"agents": [agent.to_wire() for agent in discover_agents()]}

    def image_capabilities(self, chat_id: str) -> dict[str, Any]:
        self.shared.chat(chat_id)
        supports = getattr(self.agent_manager, "supports_images", None)
        return {"version": 1, "imageSupported": supports is not None and supports(chat_id),
                "maxBytes": MAX_IMAGE_BYTES, "mimeTypes": list(IMAGE_MIME_TYPES)}

    def workspaces_response(self) -> dict[str, Any]:
        return {"workspaces": self.shared.workspaces()}

    def public_workspaces_response(self) -> dict[str, Any]:
        # Historical discovery endpoint is unauthenticated; don't expose the private catalog.
        return {"workspaces": [{"id": w.id, "displayName": w.display_name, "absolutePath": w.absolute_path}
                               for w in self.config.workspaces]}

    def redeem_pairing(self, pairing_id: str, pairing_token: str, device: DeviceInfo) -> dict[str, str]:
        if not self.confirm_pairing(device):
            raise PairingDeniedError("Pairing was denied on the developer machine.")

        if not self.pairing_store.redeem(pairing_id, pairing_token):
            raise InvalidPairingTokenError("Pairing token is invalid, expired, or already used.")

        return {
            "machineId": self.config.machine_name,
            "deviceToken": self.issue_device_token(),
            "bridgeFingerprint": self.config.bridge_fingerprint,
        }

    def issue_device_token(self) -> str:
        return self._device_tokens.issue()

    def is_device_token_valid(self, token: str) -> bool:
        return self._device_tokens.contains(token)

    def websocket_responses(self, payload: Any, emit: Callable[[dict[str, Any]], None] | None = None) -> list[dict[str, Any]]:
        chat_id = payload.get("chatId") if isinstance(payload, dict) else None
        deleting = isinstance(payload, dict) and payload.get("type") == "control.request" and payload.get("action") == "chat.delete"
        if not isinstance(chat_id, str) or deleting:
            return self._websocket_responses(payload, emit)
        with self._prompt_lock:
            if self.shared.is_deleted(chat_id):
                error = {"chatId": chat_id, "code": "DELETED", "error": "This shared chat was deleted. Create a new chat to resume its agent session."}
                if payload.get("type") == "control.request":
                    error.update(type="control.result", requestId=payload.get("requestId"), status="error", message=error["error"])
                else:
                    error["type"] = "bridge.error"
                return [error, {"type": "bridge.done", "chatId": chat_id}]
            self._chat_requests[chat_id] = self._chat_requests.get(chat_id, 0) + 1
        try:
            responses = self._websocket_responses(payload, emit)
            scope = self.tool_details.scope(chat_id)
            return [self.tool_details.capture(chat_id, response, scope) for response in responses]
        finally:
            with self._prompt_lock:
                self._chat_requests[chat_id] -= 1
                if self._chat_requests[chat_id] == 0:
                    del self._chat_requests[chat_id]

    def delete_shared_chat(self, chat_id: str) -> dict[str, Any]:
        with self._prompt_lock, self._event_lock:
            if (self._chat_requests.get(chat_id) or chat_id in self._active_prompts
                    or self._has_background_work(chat_id)
                    or self._prompt_queues.get(chat_id) or chat_id in self._history_loading_chats
                    or chat_id in self._configuring_chats
                    or any(p.requested["chatId"] == chat_id for p in self._pending_approvals.values())):
                raise ControlError("CONFLICT", "Chat is busy. Stop or finish tasks and session changes before deleting it.")
            if not self.shared.is_deleted(chat_id):
                self.shared.delete_chat(chat_id)
                self._record_broadcast(chat_id, {"type": "chat.deleted", "chatId": chat_id})
            for mapping in (self._chat_emitters, self._chat_subscribers, self._event_logs, self._next_event_ids,
                            self._chat_event_generations, self._chat_status, self._prompt_queues):
                mapping.pop(chat_id, None)
            for key in list(self._prompt_operations):
                if key[0] == chat_id:
                    del self._prompt_operations[key]
            self._pre_cancelled_prompt_ids = {key for key in self._pre_cancelled_prompt_ids if key[0] != chat_id}
            for key in list(self._cancelled_prompt_ids):
                if key[0] == chat_id:
                    del self._cancelled_prompt_ids[key]
            self._history.remove_chat(chat_id)
        self.agent_manager.release_chat(chat_id)
        return {"chatId": chat_id, "deleted": True}

    def rename_shared_chat(self, chat_id: str, title: str, payload: dict[str, Any]) -> dict[str, Any]:
        with self._prompt_lock:
            chat = self.shared.chat(chat_id)
            if (chat_id in self._active_prompts or self._has_background_work(chat_id) or self._prompt_queues.get(chat_id)
                    or chat_id in self._history_loading_chats or chat_id in self._configuring_chats
                    or any(p.requested["chatId"] == chat_id for p in self._pending_approvals.values())):
                raise ControlError("CONFLICT", "Chat is busy. Finish tasks, approvals and session changes before renaming.")
            if "expectedSessionId" in payload and payload["expectedSessionId"] != chat.get("sessionId"):
                raise ControlError("CONFLICT", "Session changed. Refresh before renaming.")
            self._configuring_chats.add(chat_id)
        try:
            renamed = self.agent_manager.rename_session(
                chat_id, chat["agentId"], chat["workspacePath"], chat.get("sessionId"), title,
            )
            with self._event_lock:
                targets = [self.shared.chat(chat_id)]
                if chat.get("sessionId"):
                    targets += [other for other in self.shared.chats()
                                if other["chatId"] != chat_id and other["agentId"] == chat["agentId"]
                                and other.get("sessionId") == chat["sessionId"]
                                and other["workspaceId"] == chat["workspaceId"]]
                for current in targets:
                    self._record_broadcast(current["chatId"], {
                        "type": "chat.title", "chatId": current["chatId"], "chatTitle": title,
                        "titleRevision": current.get("titleRevision", 0) + 1,
                        "titleGeneration": self.shared.generation,
                    })
                return {"chat": self.shared.chat(chat_id), "providerRenamed": renamed}
        finally:
            with self._prompt_lock:
                self._configuring_chats.discard(chat_id)

    def _websocket_responses(self, payload: Any, emit: Callable[[dict[str, Any]], None] | None = None) -> list[dict[str, Any]]:
        if not isinstance(payload, dict):
            responses = [{"type": "bridge.echo", "payload": payload}, {"type": "bridge.done"}]
            self._log_responses(responses)
            return responses

        message_type = payload.get("type")
        if message_type == "control.request":
            from .control import control_response
            return control_response(self, payload)
        if message_type in {"chat.attach", "chat.prompt"}:
            try:
                registered = self.shared.register(payload)
                if registered is not None:
                    payload = {**payload, **{key: registered[key] for key in (
                        "agentId", "workspacePath", "sessionId", "sessionResumable", "chatTitle")}}
            except ControlError as error:
                return [{"type": "bridge.error", "chatId": payload.get("chatId"), "error": str(error)},
                        {"type": "bridge.done", "chatId": payload.get("chatId")}]
        if message_type == "session.load" or (message_type == "session.loadRecent" and payload.get("recoveryOnly", False) is False):
            self.shared.register(payload)
        if self.local_client is not None:
            self.local_client.observe_request(payload)
        if message_type == "chat.attach":
            responses = self._chat_attach_response(payload, emit)
            return responses
        if message_type == "chat.prompt":
            responses = self._chat_prompt_updates(payload, emit)
            self._log_responses(responses)
            return responses
        if message_type == "chat.prompt.remove":
            responses = self._remove_queued_prompt(payload, emit)
            self._log_responses(responses)
            return responses
        if message_type == "session.list":
            responses = self._session_list_response(payload)
            self._log_responses(responses)
            return responses
        if message_type == "session.resume":
            responses = self._session_resume_response(payload)
            self._log_responses(responses)
            return responses
        if message_type == "session.load":
            responses = self._session_load_response(payload)
            failures = sum(
                1 for response in responses
                if isinstance(response.get("update"), dict) and response["update"].get("status") == "failed"
            )
            self.console.message("warning" if failures else "info", "history.response",
                                 chat=payload.get("chatId", "-"), events=len(responses), failed_entries=failures)
            return responses
        if message_type == "session.loadRecent":
            responses = self._session_load_recent_response(payload)
            self._log_responses(responses)
            return responses
        if message_type == "session.history":
            responses = self._session_history_response(payload)
            self._log_responses(responses)
            return responses
        if message_type == "session.refreshConfigOptions":
            responses = self._shared_config_response(payload)
            self._log_responses(responses)
            return responses
        if message_type == "session.setConfigOption":
            responses = self._shared_config_response(payload)
            self._log_responses(responses)
            return responses
        if message_type == "approval.decide":
            responses = self._approval_decision_updates(payload)
            self._log_responses(responses)
            return responses
        responses = [{"type": "bridge.echo", "payload": payload}, {"type": "bridge.done"}]
        self._log_responses(responses)
        return responses

    def confirm_pairing(self, device: DeviceInfo) -> bool:
        if not self.require_local_pairing_confirmation:
            return True

        if not self._console_pairing_lock.acquire(blocking=False):
            return False
        prompt = f"Allow {device.name} ({device.platform}) to pair with this machine? [y/N] "
        try:
            if self.local_client is not None:
                return self.local_client.confirm_pairing(device.name, None)
            with self.console.pairing_prompt():
                answer = input(prompt)
        except EOFError:
            return False
        finally:
            self._console_pairing_lock.release()
        return answer.strip().lower() in {"y", "yes"}

    def _chat_prompt_updates(self, payload: dict[str, Any], emit: Callable[[dict[str, Any]], None] | None) -> list[dict[str, Any]]:
        chat_id = _string_or_default(payload.get("chatId"), "unknown-chat")
        operation_id = _string_or_default(payload.get("operationId"), "op_" + secrets.token_urlsafe(8))
        prompt = _string_or_default(payload.get("content"), "")
        try:
            if payload.get("image") is not None and (
                not isinstance(payload.get("content", ""), str) or len(prompt) > 64000 or "\x00" in prompt
            ):
                raise ControlError("INVALID_ARGS", "Image prompt content must be text no longer than 64000 characters.")
            image = image_metadata(payload.get("image"))
        except ControlError as exc:
            return [{"type": "operation.done", "operationType": "chat.prompt", "chatId": chat_id,
                     "operationId": operation_id, "status": "failed", "error": str(exc)},
                    {"type": "bridge.done", "chatId": chat_id}]
        agent_id = _string_or_default(payload.get("agentId"), "copilot-cli")
        workspace_path = _string_or_default(payload.get("workspacePath"), "")
        session_id = _optional_string(payload.get("sessionId"))
        session_resumable = _bool_or_default(payload.get("sessionResumable"), False)
        responses: list[dict[str, Any]] = []
        operation = PromptOperation(
            chat_id=chat_id,
            operation_id=operation_id,
            agent_id=agent_id,
            workspace_path=workspace_path,
            content=prompt,
            session_id=session_id,
            session_resumable=session_resumable,
            emit=emit,
            responses=responses,
            completed=threading.Event(),
            waiters=[],
            source="mochi" if payload.get("source") == "mochi" else
                   "cli" if operation_id.startswith("terminal_") else "human",
            image=image,
            digest=prompt_digest(prompt, image),
        )
        with self._prompt_lock:
            persisted = self.shared.task(chat_id, operation_id)
            if persisted is not None and (chat_id, operation_id) not in self._prompt_operations:
                if persisted.get("contentDigest") is not None and persisted["contentDigest"] != operation.digest:
                    return [{"type": "operation.done", "chatId": chat_id, "operationId": operation_id,
                             "status": "failed", "error": "Operation ID already used with different content."},
                            {"type": "bridge.done", "chatId": chat_id}]
                return [{"type": "operation.accepted", "chatId": chat_id, "operationId": operation_id,
                         "operationType": "chat.prompt", "content": prompt,
                         **({"image": image} if image is not None else {}),
                         "state": persisted["state"], "duplicate": True},
                        {"type": "bridge.done", "chatId": chat_id}]
            if chat_id in self._history_loading_chats or chat_id in self._configuring_chats:
                return [
                    {
                        "type": "operation.done", "chatId": chat_id, "operationId": operation_id,
                        "operationType": "chat.prompt", "status": "failed", "queueRemaining": 0,
                        "error": "Session history is loading or configuration is changing; retry the prompt after it completes.",
                    },
                    {"type": "bridge.done", "chatId": chat_id},
                ]
            operation_key = (chat_id, operation_id)
            if operation_key in self._pre_cancelled_prompt_ids:
                self._pre_cancelled_prompt_ids.remove(operation_key)
                self._remember_cancelled_prompt_id(operation_key)
            if operation_key in self._cancelled_prompt_ids:
                duplicate = {
                    "type": "operation.accepted",
                    "chatId": chat_id,
                    "operationId": operation_id,
                    "operationType": "chat.prompt",
                    "state": "cancelled",
                    "duplicate": True,
                }
                if emit is None:
                    responses.extend([duplicate, {"type": "bridge.done", "chatId": chat_id}])
                else:
                    emit(duplicate)
                    emit({"type": "bridge.done", "chatId": chat_id})
                return responses
            existing = self._prompt_operations.get(operation_key)
            if existing is not None:
                if existing.digest != operation.digest:
                    return [{"type": "operation.done", "operationType": "chat.prompt", "chatId": chat_id,
                             "operationId": operation_id, "status": "failed",
                             "error": "Operation ID already used with different content."},
                            {"type": "bridge.done", "chatId": chat_id}]
                duplicate = {
                    "type": "operation.accepted",
                    "chatId": chat_id,
                    "operationId": operation_id,
                    "operationType": "chat.prompt",
                    "state": existing.state,
                    "content": prompt,
                    **({"image": image} if image is not None else {}),
                    "duplicate": True,
                }
                if emit is None:
                    responses.append(duplicate)
                    if existing.completed.is_set():
                        responses.append({"type": "bridge.done", "chatId": chat_id})
                else:
                    if not existing.completed.is_set() and not _same_emitter(emit, [existing.emit] if existing.emit is not None else []):
                        existing.waiters = existing.waiters or []
                        if not _same_emitter(emit, existing.waiters):
                            existing.waiters.append(emit)
                    emit(duplicate)
                    if existing.completed.is_set():
                        emit({"type": "bridge.done", "chatId": chat_id})
                return responses

            try:
                self.attachments.resolve(chat_id, image)
                self.attachments.retain(chat_id, image)
            except ControlError as exc:
                return [{"type": "operation.done", "operationType": "chat.prompt", "chatId": chat_id,
                         "operationId": operation_id, "status": "failed", "error": str(exc)},
                        {"type": "bridge.done", "chatId": chat_id}]
            queue_for_chat = self._prompt_queues.setdefault(chat_id, deque())
            if operation.source != "mochi":
                for queued in list(queue_for_chat):
                    if queued.source == "mochi":
                        self._remove_queued_prompt({"chatId": chat_id, "operationId": queued.operation_id}, None)
            starts_immediately = chat_id not in self._active_prompts
            parent = self._active_prompts.get(chat_id)
            immediate_input = bool(
                parent and parent.accepts_input and all(item.state == "sending" for item in queue_for_chat) and image is None and
                operation.source != "mochi" and parent.agent_id == agent_id and
                parent.workspace_path == workspace_path and
                getattr(self.agent_manager, "supports_immediate_input", lambda _: False)(agent_id)
            )
            queue_position = 0 if starts_immediately else len(queue_for_chat) + 1
            operation.state = "starting" if starts_immediately else "sending" if immediate_input else "queued"
            self._prompt_operations[(chat_id, operation_id)] = operation
            if starts_immediately:
                self._active_prompts[chat_id] = operation
            else:
                queue_for_chat.append(operation)
            try:
                self._publish_prompt_event(
                    operation,
                    {
                        "type": "operation.accepted",
                        "chatId": chat_id,
                        "operationId": operation_id,
                        "operationType": "chat.prompt",
                        "state": operation.state,
                        "queuePosition": queue_position,
                        "content": prompt,
                        "source": operation.source,
                        **({"image": image} if image is not None else {}),
                    },
                )
                active_operation_id = self._active_prompts[chat_id].operation_id
                self._publish_prompt_event(
                    operation,
                    self._chat_status_event(chat_id,
                        "waitingApproval" if immediate_input and self._chat_status.get(chat_id) == "waitingApproval" else "busy",
                        active_operation_id, queued_count=queue_position),
                )
            except sqlite3.Error:
                self.attachments.release(chat_id, image)
                self._prompt_operations.pop((chat_id, operation_id), None)
                if starts_immediately:
                    self._active_prompts.pop(chat_id, None)
                else:
                    queue_for_chat.remove(operation)
                operation.completed.set()
                raise
            if immediate_input:
                operation.parent_operation_id = parent.operation_id
                if parent.input_queue is None:
                    parent.input_queue = deque()
                parent.input_queue.append(operation)
                if parent.input_idle is None or parent.input_idle.is_set():
                    parent.input_idle = threading.Event()
                    threading.Thread(target=self._send_immediate_inputs, args=(parent,), daemon=True).start()
        if starts_immediately:
            threading.Thread(target=self._run_prompt_queue, args=(chat_id,), daemon=True).start()

        if emit is None:
            operation.completed.wait(timeout=310)
        return responses

    def _send_immediate_inputs(self, parent: PromptOperation) -> None:
        try:
            self._drain_immediate_inputs(parent)
        except Exception:
            logging.getLogger(__name__).exception("Immediate input delivery failed; outcome is unconfirmed")
            with self._prompt_lock:
                parent.input_failed = True
                pending = self._prompt_queues.get(parent.chat_id, deque())
                for operation in self._prompt_operations.values():
                    if (operation.chat_id == parent.chat_id and operation.parent_operation_id == parent.operation_id
                            and not operation.completed.is_set() and operation.state in {"sending", "delivered", "delivery_unknown"}):
                        if operation in pending:
                            pending.remove(operation)
                        if operation.state == "sending":
                            operation.state = "delivery_unknown"
                        operation.completed.set()
                parent.input_queue.clear()
                parent.input_idle.set()

    def _drain_immediate_inputs(self, parent: PromptOperation) -> None:
        falling_back = False
        while True:
            with self._prompt_lock:
                if not parent.input_queue:
                    parent.input_idle.set()
                    return
                operation = parent.input_queue.popleft()
            try:
                message_id = None if falling_back else self.agent_manager.send_immediate(AcpPromptRequest(
                    chat_id=operation.chat_id, agent_id=operation.agent_id,
                    workspace_path=operation.workspace_path, prompt=operation.content,
                ))
                status, error = "delivered", None
            except AcpAgentError:
                message_id, status = "", "delivery_unknown"
                error = "Additional input delivery could not be confirmed. Do not resend; inspect the conversation before continuing."
            with self._prompt_lock:
                if message_id is None:
                    falling_back = True
                    operation.state = "queued"
                    self._publish_prompt_event(operation, {
                        "type": "operation.accepted", "operationType": "chat.prompt",
                        "chatId": operation.chat_id, "operationId": operation.operation_id,
                        "state": "queued", "content": operation.content, "source": operation.source, "duplicate": True,
                    })
                    continue
                self._prompt_queues[operation.chat_id].remove(operation)
                operation.state = status
                self._publish_prompt_event(operation, {
                    "type": "operation.delivered", "operationType": "chat.prompt",
                    "chatId": operation.chat_id, "operationId": operation.operation_id,
                    "parentOperationId": parent.operation_id, "content": operation.content,
                    "status": status, **({"messageId": message_id} if message_id else {}),
                    **({"error": error} if error else {}),
                })
                self._publish_prompt_event(operation, self._chat_status_event(
                    operation.chat_id, self._chat_status.get(operation.chat_id, "busy"),
                    parent.operation_id, queued_count=len(self._prompt_queues[operation.chat_id]),
                ))
                self._finish_prompt_transport(operation)
                operation.completed.set()
                operation.emit = None
                operation.content = ""
                operation.waiters = []
                self._evict_prompt_operation_history()

    def _run_prompt_queue(self, chat_id: str) -> None:
        while True:
            with self._prompt_lock:
                operation = self._active_prompts.get(chat_id)
                if operation is None:
                    return
                batch = operation.batch_members or [operation]
                for member in batch:
                    member.state = "running"
                    self._publish_prompt_event(
                        member,
                        {
                            "type": "operation.started",
                            "chatId": chat_id,
                            "operationId": member.operation_id,
                            "operationType": "chat.prompt",
                            "content": member.content,
                            "batchSize": len(batch),
                            "batchOperationId": operation.operation_id,
                            "source": member.source,
                            **({"image": member.image} if member.image is not None else {}),
                        },
                    )

            try:
                last_binding: AcpSessionBinding | None = None

                def emit_session(binding: AcpSessionBinding) -> None:
                    nonlocal last_binding
                    if binding == last_binding:
                        return
                    last_binding = binding
                    self._publish_prompt_event(operation, self._session_binding_event(chat_id, binding))

                def emit_update(update: dict[str, Any], operation: PromptOperation = operation) -> None:
                    if update.get("type") == "copilot.activity":
                        self._copilot_activity_update(chat_id, update, operation)
                        return
                    scoped = update.get("_sessionScoped", False)
                    update = {key: value for key, value in update.items() if key != "_sessionScoped"}
                    update = {**update, "chatId": chat_id}
                    if scoped:
                        update["sessionScoped"] = True
                    if not scoped:
                        update["operationId"] = operation.operation_id
                    with self._event_lock:
                        if operation.state in {"completed", "failed", "cancelled"}:
                            self._record_broadcast(chat_id, update)
                        else:
                            self._publish_prompt_event(operation, update)

                updates = self.agent_manager.prompt(
                    AcpPromptRequest(
                        chat_id=chat_id,
                        agent_id=operation.agent_id,
                        workspace_path=operation.workspace_path,
                        prompt="\n\n".join(member.content for member in batch),
                        session_id=operation.session_id,
                        session_resumable=operation.session_resumable,
                        image=self.attachments.get(chat_id, operation.image["id"]) if operation.image else None,
                    ),
                    permission_callback=lambda message, operation=operation: self._request_permission(
                        chat_id,
                        {**message, "_background": message.get("_sessionScoped") or operation.state not in {"starting", "running"},
                         "_operationId": None if message.get("_sessionScoped") else operation.operation_id},
                        (lambda event: self._record_broadcast(chat_id, event)) if message.get("_sessionScoped") else
                        (lambda event: self._publish_prompt_event(operation, event)),
                    ),
                    update_callback=emit_update,
                    session_callback=emit_session,
                )
                operation_status = "completed"
            except (AcpAgentError, ControlError) as exc:
                updates = [
                    {
                        "type": "session/update",
                        "chatId": chat_id,
                        "operationId": operation.operation_id,
                        "update": {
                            "sessionUpdate": "tool_call_update",
                            "toolCallId": "agent_start",
                            "title": "Agent runtime",
                            "kind": "execute",
                            "status": "failed",
                            "content": {"error": str(exc)},
                        },
                    }
                ]
                operation_status = "failed"

            # Close admission before waiting, outside the prompt lock: SDK events
            # and input delivery callbacks also need that lock to make progress.
            with self._prompt_lock:
                operation.accepts_input = False
                input_idle = operation.input_idle
            if input_idle is not None:
                input_idle.wait()
            if operation.input_failed:
                updates.append({"type": "bridge.error", "chatId": chat_id,
                                "error": "Immediate input delivery failed; completion could not be confirmed. Do not resend."})

            for update in updates:
                if update.get("type") == "copilot.foreground_idle":
                    operation_status = "background"
                    continue
                if update.get("update", {}).get("sessionUpdate") == "agentlink_prompt_cancelled":
                    operation_status = "cancelled"
                update.setdefault("chatId", chat_id)
                update.setdefault("operationId", operation.operation_id)
                self._publish_prompt_event(operation, update)

            if operation.input_failed:
                operation_status = "failed"
            with self._prompt_lock:
                if operation_status == "background" and operation.background_result is not None:
                    operation_status = operation.background_result
                queue_for_chat = self._prompt_queues.setdefault(chat_id, deque())
                next_batch: list[PromptOperation] = []
                while queue_for_chat:
                    candidate = queue_for_chat[0]
                    if next_batch and (next_batch[0].image is not None or candidate.image is not None):
                        break
                    next_batch.append(queue_for_chat.popleft())
                next_operation = next_batch[0] if next_batch else None
                if next_operation is None:
                    self._active_prompts.pop(chat_id, None)
                else:
                    self._active_prompts[chat_id] = next_operation
                    next_operation.batch_members = next_batch
                    for member in next_batch:
                        member.state = "starting"
                for index, member in enumerate(batch):
                    member.state = operation_status
                    queue_remaining = len(batch) - index - 1 + len(next_batch) + len(queue_for_chat)
                    self._publish_prompt_event(
                        member,
                        {
                            "type": "operation.background" if operation_status == "background" else "operation.done",
                            "chatId": chat_id,
                            "operationId": member.operation_id,
                            "operationType": "chat.prompt",
                            "status": operation_status,
                            "queueRemaining": queue_remaining,
                            "batchSize": len(batch),
                        },
                    )
                if next_operation is None:
                    self._publish_prompt_event(operation, self._chat_status_event(
                        chat_id, "failed" if operation_status == "failed" else "idle"))
                else:
                    self._publish_prompt_event(
                        next_operation,
                        self._chat_status_event(
                            chat_id,
                            "busy",
                            next_operation.operation_id,
                            queued_count=max(0, len(next_batch) - 1) + len(queue_for_chat),
                        ),
                    )
                for member in batch:
                    if operation_status == "background":
                        continue
                    self.attachments.release(chat_id, member.image)
                    self._finish_prompt_transport(member)
                    member.completed.set()
                    member.emit = None
                    member.content = ""
                    member.waiters = []
                    member.batch_members = None
                self._evict_prompt_operation_history()

            if next_operation is None:
                return

    def _has_background_work(self, chat_id: str) -> bool:
        activity = self._copilot_activity.get(chat_id, {})
        return bool(activity.get("backgroundWork") or activity.get("scheduledTasks"))

    def _copilot_activity_update(self, chat_id: str, update: dict[str, Any], operation: PromptOperation) -> None:
        with self._prompt_lock:
            activity = {"backgroundWork": bool(update["backgroundWork"]),
                        "scheduledTasks": int(update["scheduledTasks"])}
            self._copilot_activity[chat_id] = activity
            if activity["backgroundWork"]:
                operation.background_result = None
            if update.get("settled"):
                result = "failed" if update.get("failed") else "cancelled" if update.get("aborted") else "completed"
                operation.background_result = result
                for (owner, _), member in list(self._prompt_operations.items()):
                    if owner != chat_id or member.state != "background":
                        continue
                    member.state = result
                    self._publish_prompt_event(member, {
                        "type": "operation.done", "chatId": chat_id, "operationId": member.operation_id,
                        "operationType": "chat.prompt", "status": member.state,
                        "queueRemaining": len(self._prompt_queues.get(chat_id, ())),
                        "backgroundCompletion": True,
                    })
                    self.attachments.release(chat_id, member.image)
                    self._finish_prompt_transport(member)
                    member.completed.set()
                    member.emit = None
                    member.content = ""
                    member.waiters = []
                    member.batch_members = None
            self._record_broadcast(chat_id, {"type": "chat.activity", "chatId": chat_id, **activity})
            if update.get("failed") and chat_id not in self._active_prompts:
                self._record_broadcast(chat_id, self._chat_status_event(chat_id, "failed"))

    def _remove_queued_prompt(
        self,
        payload: dict[str, Any],
        emit: Callable[[dict[str, Any]], None] | None,
    ) -> list[dict[str, Any]]:
        chat_id = _string_or_default(payload.get("chatId"), "unknown-chat")
        operation_id = _string_or_default(payload.get("operationId"), "")
        responses: list[dict[str, Any]] = []
        removed: PromptOperation | None = None
        with self._prompt_lock:
            queue_for_chat = self._prompt_queues.setdefault(chat_id, deque())
            operation_key = (chat_id, operation_id)
            existing = self._prompt_operations.get(operation_key)
            pre_cancelled = operation_key in self._pre_cancelled_prompt_ids
            cancelled = operation_key in self._cancelled_prompt_ids
            for operation in queue_for_chat:
                if operation.operation_id == operation_id and operation.state == "queued":
                    removed = operation
                    break
            if removed is not None:
                queue_for_chat.remove(removed)
                removed.state = "cancelled"
                self._remember_cancelled_prompt_id(operation_key)
                cancelled = True
                queue_remaining = len(queue_for_chat)
            else:
                queue_remaining = len(queue_for_chat)
                if existing is None and not pre_cancelled and not cancelled:
                    self._pre_cancelled_prompt_ids.add(operation_key)
                    pre_cancelled = True
                elif existing is not None and existing.state == "cancelled":
                    self._remember_cancelled_prompt_id(operation_key)
                    cancelled = True

            with self._event_lock:
                result = self._append_event(
                    chat_id,
                    {
                        "type": "operation.done",
                        "chatId": chat_id,
                        "operationId": operation_id,
                        "operationType": "chat.prompt",
                        "status": (
                            "cancelled"
                            if (
                                removed is not None
                                or pre_cancelled
                                or cancelled
                            )
                            else "already_started"
                        ),
                        "queueRemaining": queue_remaining,
                    },
                )
                targets: list[Callable[[dict[str, Any]], None]] = []
                targets.extend(self._subscribers(chat_id))
                if removed is not None and removed.emit is not None and not _same_emitter(removed.emit, targets):
                    targets.append(removed.emit)
                if emit is not None and not _same_emitter(emit, targets):
                    targets.append(emit)
                if removed is not None:
                    for waiter in removed.waiters or []:
                        if not _same_emitter(waiter, targets):
                            targets.append(waiter)
                if emit is None:
                    responses.extend([result, {"type": "bridge.done", "chatId": chat_id}])
                for target in targets:
                    target(result)
                if removed is not None and removed.emit is not None:
                    removed.emit({"type": "bridge.done", "chatId": chat_id})
                elif removed is not None:
                    removed.responses.extend([result, {"type": "bridge.done", "chatId": chat_id}])
                if removed is not None:
                    for waiter in removed.waiters or []:
                        if removed.emit is None or not _same_emitter(waiter, [removed.emit]):
                            waiter({"type": "bridge.done", "chatId": chat_id})
                if emit is not None and (removed is None or not _same_emitter(emit, [removed.emit] if removed.emit is not None else [])):
                    emit({"type": "bridge.done", "chatId": chat_id})
                if removed is not None:
                    self.attachments.release(chat_id, removed.image)
                    removed.completed.set()
                    removed.emit = None
                    removed.content = ""
                    removed.waiters = []
                self._evict_prompt_operation_history()
        return responses

    def _publish_prompt_event(self, operation: PromptOperation, event: dict[str, Any]) -> None:
        with self._event_lock:
            if event.get("type") == "chat.status":
                self._chat_status[operation.chat_id] = _string_or_default(event.get("status"), "idle")
            enriched = self._append_event(operation.chat_id, event, log_operation_id=operation.operation_id)
            self._publish_prompt_transport(operation, enriched)

    def _publish_prompt_transport(self, operation: PromptOperation, event: dict[str, Any]) -> None:
        targets = self._subscribers(operation.chat_id)
        if operation.emit is not None and not _same_emitter(operation.emit, targets):
            targets.append(operation.emit)
        if event.get("type") in {"operation.done", "operation.delivered"}:
            for waiter in operation.waiters or []:
                if not _same_emitter(waiter, targets):
                    targets.append(waiter)
        if operation.emit is None:
            operation.responses.append(event)
        for target in targets:
            target(event)

    def _subscribers(self, chat_id: str) -> list[Callable[[dict[str, Any]], None]]:
        targets = list(self._chat_subscribers.get(chat_id, []))
        legacy = self._chat_emitters.get(chat_id)
        if legacy is not None and not _same_emitter(legacy, targets):
            targets.append(legacy)
        return targets

    def detach(self, emit: Callable[[dict[str, Any]], None]) -> None:
        with self._event_lock:
            for chat_id in list(self._chat_subscribers):
                self._chat_subscribers[chat_id] = [item for item in self._chat_subscribers[chat_id]
                                                  if not _same_emitter(item, [emit])]
                if not self._chat_subscribers[chat_id]:
                    del self._chat_subscribers[chat_id]
            for chat_id, item in list(self._chat_emitters.items()):
                if _same_emitter(item, [emit]):
                    self._chat_emitters.pop(chat_id, None)

    def _finish_prompt_transport(self, operation: PromptOperation) -> None:
        done = {"type": "bridge.done", "chatId": operation.chat_id}
        if operation.emit is None:
            operation.responses.append(done)
        else:
            operation.emit(done)
        for waiter in operation.waiters or []:
            if operation.emit is None or not _same_emitter(waiter, [operation.emit]):
                waiter(done)

    def _remember_cancelled_prompt_id(self, operation_key: tuple[str, str]) -> None:
        self._cancelled_prompt_ids.pop(operation_key, None)
        self._cancelled_prompt_ids[operation_key] = None
        while len(self._cancelled_prompt_ids) > PROMPT_OPERATION_HISTORY_LIMIT:
            self._cancelled_prompt_ids.pop(next(iter(self._cancelled_prompt_ids)))

    def _evict_prompt_operation_history(self) -> None:
        overflow = len(self._prompt_operations) - PROMPT_OPERATION_HISTORY_LIMIT
        if overflow <= 0:
            return
        for key, operation in list(self._prompt_operations.items()):
            if overflow <= 0:
                break
            if operation.state in {"completed", "failed", "cancelled"}:
                self._prompt_operations.pop(key, None)
                overflow -= 1

    def _approval_decision_updates(self, payload: dict[str, Any]) -> list[dict[str, Any]]:
        approval_id = _string_or_default(payload.get("approvalId"), "unknown-approval")
        decision = _string_or_default(payload.get("decision"), "unknown")
        result = self._resolve_approval(
            approval_id, decision if decision in {"approved", "denied"} else "invalid",
            _optional_string(payload.get("chatId")),
            option_id=_optional_string(payload.get("optionId")), answers=payload.get("answers"),
        )
        resolved = result is not None
        status = result["status"] if result else "unknown"
        return [
            {
                "type": "session/update",
                "update": {
                    "sessionUpdate": "tool_call_update",
                    "toolCallId": approval_id,
                    "title": "Approval decision",
                    "kind": "approval",
                    "status": "completed" if resolved else "failed",
                    "content": {"decision": status if resolved else decision, "resolved": resolved},
                },
                **({"chatId": result["chatId"]} if result else {}),
            },
            {
                "type": "approval.decide.result",
                "approvalId": approval_id,
                "status": status,
                "resolved": resolved,
                **({"optionId": result["optionId"]} if result and "optionId" in result else {}),
                **({"chatId": result["chatId"]} if result else {}),
            },
            {"type": "bridge.done"},
        ]

    def _session_list_response(self, payload: dict[str, Any]) -> list[dict[str, Any]]:
        agent_id = _string_or_default(payload.get("agentId"), "copilot-cli")
        workspace_path = _string_or_default(payload.get("workspacePath"), "")
        try:
            sessions = self.agent_manager.list_sessions(agent_id, workspace_path)
            sessions = [
                {**item, "title": alias} if (alias := self.shared.session_title(
                    agent_id, item.get("cwd") or workspace_path, item["sessionId"])) is not None else item
                for item in sessions
            ]
            return [{"type": "session.list.result", "sessions": sessions}, {"type": "bridge.done"}]
        except AcpAgentError as exc:
            return [{"type": "session.list.result", "sessions": [], "error": str(exc)}, {"type": "bridge.done"}]
        except sqlite3.Error:
            self.console.message("error", "shared_state.unavailable")
            return [{"type": "session.list.result", "sessions": [],
                     "error": "Saved session names are unavailable. Reconnect and retry."}, {"type": "bridge.done"}]

    def _session_resume_response(self, payload: dict[str, Any]) -> list[dict[str, Any]]:
        chat_id = _string_or_default(payload.get("chatId"), "")
        agent_id = _string_or_default(payload.get("agentId"), "")
        workspace = _string_or_default(payload.get("workspacePath"), "")
        session_id = _string_or_default(payload.get("sessionId"), "")
        result = {"type": "session.resume.result", "chatId": chat_id, "sessionId": session_id}
        claimed = False
        try:
            if not all((chat_id, agent_id, workspace, session_id)):
                raise AcpAgentError("Context resume requires chatId, agentId, workspacePath and sessionId.")
            with self._prompt_lock, self._event_lock:
                if (chat_id in self._active_prompts or chat_id in self._history_loading_chats
                        or chat_id in self._configuring_chats
                        or any(p.requested["chatId"] == chat_id for p in self._pending_approvals.values())):
                    raise AcpAgentError("Chat is busy. Finish its task, approval or session change before resuming context.")
                self._check_resume_revision(chat_id, payload)
                self._history_loading_chats.add(chat_id)
                claimed = True
            registered = self.shared.register(payload)
            if (registered is None or registered["agentId"] != agent_id
                    or Path(registered["workspacePath"]).resolve() != Path(workspace).expanduser().resolve()):
                raise AcpAgentError("Use a new chat to resume a session for a different agent or workspace.")
            changed = registered.get("sessionId") != session_id
            binding, updates = self.agent_manager.resume_session(chat_id, agent_id, workspace, session_id)
            if binding.session_id != session_id or not binding.resumable:
                raise AcpAgentError("Agent did not confirm the requested resumable session.")
            self.shared.bind_session(chat_id, session_id)
            self._record_broadcast(chat_id, self._session_binding_event(chat_id, binding))
            for update in updates:
                self._record_broadcast(chat_id, {**update, "chatId": chat_id})
            notice = ("Switched session. Earlier displayed messages belong to the previous context. " if changed else "")
            notice += "Session context resumed without transcript replay. Saved messages are retained."
            self._record_broadcast(chat_id, {"type": "session/update", "chatId": chat_id, "update": {
                "sessionUpdate": "tool_call_update", "toolCallId": "context_resume:" + session_id,
                "title": "Context-only session recovery", "kind": "other", "status": "completed",
                "rawOutput": notice,
            }})
            self._record_broadcast(chat_id, self._chat_status_event(chat_id, "idle"))
            result.update(resumable=binding.resumable, contextOnly=True,
                          historyReplaySupported=binding.history_replay_supported is not False)
        except (AcpAgentError, ControlError) as exc:
            result["error"] = str(exc)
        finally:
            if claimed:
                with self._prompt_lock:
                    self._history_loading_chats.discard(chat_id)
        return [result, {"type": "bridge.done", "chatId": chat_id}]

    def _session_load_response(self, payload: dict[str, Any]) -> list[dict[str, Any]]:
        chat_id = _string_or_default(payload.get("chatId"), "unknown-chat")
        agent_id = _string_or_default(payload.get("agentId"), "copilot-cli")
        workspace_path = _string_or_default(payload.get("workspacePath"), "")
        session_id = _string_or_default(payload.get("sessionId"), "")
        claimed = False
        try:
            with self._prompt_lock, self._event_lock:
                if (
                    chat_id in self._active_prompts
                    or chat_id in self._history_loading_chats
                    or chat_id in self._configuring_chats
                    or any(p.requested["chatId"] == chat_id for p in self._pending_approvals.values())
                ):
                    raise AcpAgentError("Chat is busy. Finish its task, approval or session change before loading history.")
                self._history_loading_chats.add(chat_id)
                claimed = True
            updates = self.agent_manager.load_session(chat_id, agent_id, workspace_path, session_id)
            updates.insert(0, self._session_binding_event(chat_id, AcpSessionBinding(session_id, resumable=True)))
            if payload.get("workspacePath"):
                self.shared.bind_session(chat_id, session_id)
        except AcpAgentError as exc:
            updates = [
                {
                    "type": "session/update",
                    "chatId": chat_id,
                    "update": {
                        "sessionUpdate": "tool_call_update",
                        "toolCallId": "session_load",
                        "title": "Resume session",
                        "kind": "other",
                        "status": "failed",
                        "content": {"error": str(exc)},
                    },
                }
            ]
        finally:
            if claimed:
                with self._prompt_lock:
                    self._history_loading_chats.discard(chat_id)
        for update in updates:
            update.setdefault("chatId", chat_id)
        return self._project_tool_history(chat_id, updates) + [{"type": "bridge.done", "chatId": chat_id}]

    def _project_tool_history(self, chat_id: str, updates: list[Any]) -> list[Any]:
        scope = "history:" + secrets.token_hex(16)
        projected = self.tool_details.capture_history(chat_id, [
            self.attachments.project_update(chat_id, update) if isinstance(update, dict) else update
            for update in updates
        ], scope)
        latest = {event["update"]["detailRef"]: event["update"] for event in projected
                  if isinstance(event, dict) and self.tool_details.is_tool(event) and event["update"].get("detailRef")}
        # Every historical occurrence points to the final retained tool snapshot.
        return [{**event, "update": {**latest[event["update"]["detailRef"]],
                                    "sessionUpdate": event["update"]["sessionUpdate"]}}
                if isinstance(event, dict) and self.tool_details.is_tool(event) and event["update"].get("detailRef") else event
                for event in projected]

    def _session_load_recent_response(self, payload: dict[str, Any]) -> list[dict[str, Any]]:
        chat_id = _string_or_default(payload.get("chatId"), "unknown-chat")
        agent_id = _string_or_default(payload.get("agentId"), "copilot-cli")
        workspace_path = _string_or_default(payload.get("workspacePath"), "")
        session_id = _string_or_default(payload.get("sessionId"), "")
        limit = max(1, min(_int_or_default(payload.get("limit"), 50), 200))
        claimed = False
        try:
            recovery_only = payload.get("recoveryOnly", False)
            if type(recovery_only) is not bool or (recovery_only and payload.get("publishHistory")):
                raise HistoryError("invalid_args", "recoveryOnly must be boolean and cannot publish history.")
            if type(payload.get("publishHistory", False)) is not bool:
                raise HistoryError("invalid_args", "publishHistory must be boolean.")
            if payload.get("publishHistory") is True and "expectedHumanRevision" not in payload:
                raise HistoryError("invalid_args", "Publishing restored history requires expectedHumanRevision.")
            with self._prompt_lock:
                with self._event_lock:
                    if (
                        chat_id in self._active_prompts
                        or self._has_background_work(chat_id)
                        or chat_id in self._history_loading_chats
                        or chat_id in self._configuring_chats
                        or any(pending.requested["chatId"] == chat_id for pending in self._pending_approvals.values())
                    ):
                        raise HistoryError("session_busy", "Finish foreground/background work, scheduled tasks, approvals or session changes before loading session history.")
                    self._check_resume_revision(chat_id, payload)
                    if recovery_only:
                        chat = self.shared.chat(chat_id)
                        if (not session_id or session_id != chat.get("sessionId")
                                or agent_id != chat["agentId"] or workspace_path != chat["workspacePath"]):
                            raise HistoryError("CONFLICT", "The chat binding changed during history recovery.")
                        generation = self._chat_event_generations.get(chat_id, self._event_generation)
                        checkpoint = self._next_event_ids.get(chat_id, 1) - 1
                    self._history_loading_chats.add(chat_id)
                    claimed = True
            retry_key = (generation, checkpoint, limit) if recovery_only and agent_id == "copilot-cli" else None
            page = self._history.retry_page(chat_id, session_id, retry_key) if retry_key else None
            if page is None and retry_key and checkpoint > CHAT_EVENT_LOG_LIMIT:
                events = self.shared.recovery_events(chat_id, checkpoint)
                if events is not None:
                    page = self._history.recover_journal(chat_id, session_id, events, limit)
            if page is None:
                result = self.agent_manager.load_recent_session(chat_id, agent_id, workspace_path, session_id, limit)
                if result.get("truncated"):
                    raise AcpAgentError("Session history replay was incomplete; no history snapshot was created.")
                updates = result.get("updates", [])
                page = self._history.create(
                    chat_id, session_id, self._project_tool_history(chat_id, updates) if isinstance(updates, list) else [],
                    _int_or_default(result.get("scannedEvents"), 0), limit, recovery_key=retry_key,
                )
            if recovery_only:
                return [
                    {"type": "session.loadRecent.result", **page, "eventGeneration": generation, "latestEventId": checkpoint},
                    {"type": "bridge.done", "chatId": chat_id},
                ]
            if payload.get("publishHistory") is True:
                with self._event_lock:
                    self.shared.bind_session(chat_id, session_id)
                    self._record_broadcast(chat_id, self._session_binding_event(chat_id, AcpSessionBinding(
                        session_id, resumable=True, history_replay_supported=True)))
                    self._record_broadcast(chat_id, {"type": "session/update", "update": {
                        "sessionUpdate": "tool_call_update", "toolCallId": "resume:" + page["historyId"],
                        "title": "Session restored", "kind": "other", "status": "completed",
                        "rawOutput": "Earlier messages are retained from the previous context. Recent saved messages follow.",
                    }})
                    for row in page["messages"]:
                        update = ({"sessionUpdate": "user_message_chunk" if row["role"] == "user" else "agent_message_chunk",
                                   "content": {"type": "text", "text": row["text"]},
                                   "messageId": row["historyItemId"],
                                   **({"image": row["image"]} if row.get("image") else {})}
                                  if row["kind"] == "text" else json.loads(row["details"]))
                        self._record_broadcast(chat_id, {"type": "session/update", "update": update})
                    self._record_broadcast(chat_id, self._chat_status_event(chat_id, "idle"))
                    page["latestEventId"] = self._next_event_ids[chat_id] - 1
                    page["eventGeneration"] = self.shared.chat(chat_id)["eventGeneration"]
                return [{"type": "session.loadRecent.result", **page}, {"type": "bridge.done", "chatId": chat_id}]
            with self._event_lock:
                self._event_logs.pop(chat_id, None)
                generation = self.shared.reset_events(chat_id)
                self._next_event_ids[chat_id] = 1
                self._chat_event_generations[chat_id] = generation
                self._chat_status[chat_id] = "idle"
                page["latestEventId"] = 0
                page["eventGeneration"] = self._chat_event_generations[chat_id]
                if payload.get("workspacePath"):
                    self.shared.bind_session(chat_id, session_id)
                binding_event = self._session_binding_event(chat_id, AcpSessionBinding(session_id, resumable=True))
                if payload.get("workspacePath"):
                    title = self.shared.title_snapshot(chat_id)
                    binding_event.update({key: title[key] for key in ("chatTitle", "titleRevision", "titleGeneration")})
                for subscriber in self._subscribers(chat_id):
                    subscriber({"type": "chat.attached", "chatId": chat_id, "latestEventId": 0,
                                "eventGeneration": generation, "checkpointReset": True, "replayed": 0})
                    subscriber(binding_event)
                    subscriber({"type": "chat.resyncRequired", "chatId": chat_id,
                                "latestEventId": 0, "eventGeneration": generation,
                                "reason": "Session history was explicitly replaced; refresh its history snapshot."})
            return [
                binding_event,
                {
                    "type": "session.loadRecent.result",
                    **page,
                },
                {"type": "bridge.done", "chatId": chat_id},
            ]
        except (AcpAgentError, HistoryError, ControlError) as exc:
            return [
                {
                    "type": "session.loadRecent.result",
                    "chatId": chat_id,
                    "sessionId": session_id,
                    "messages": [],
                    "scannedEvents": 0,
                    "truncated": False,
                    "error": str(exc),
                    "errorCode": getattr(exc, "code", "session_load_failed"),
                },
                {"type": "bridge.done", "chatId": chat_id},
            ]
        finally:
            if claimed:
                with self._prompt_lock:
                    self._history_loading_chats.discard(chat_id)

    def _check_resume_revision(self, chat_id: str, payload: dict[str, Any]) -> None:
        if "expectedHumanRevision" in payload:
            chat = self.shared.chat(chat_id)
            revision = payload["expectedHumanRevision"]
            if (type(revision) is not int or revision != chat["humanRevision"]
                    or payload.get("agentId") != chat["agentId"]
                    or payload.get("workspacePath") != chat["workspacePath"]
                    or ("expectedSessionId" in payload and payload["expectedSessionId"] != chat.get("sessionId"))):
                raise ControlError("CONFLICT", "Chat changed while selecting a session. Run /resume again.")

    def _session_history_response(self, payload: dict[str, Any]) -> list[dict[str, Any]]:
        chat_id = _string_or_default(payload.get("chatId"), "")
        session_id = _string_or_default(payload.get("sessionId"), "")
        history_id = _string_or_default(payload.get("historyId"), "")
        limit = max(1, min(_int_or_default(payload.get("limit"), 50), 200))
        try:
            page = self._history.page(chat_id, session_id, history_id, payload.get("before"), limit)
        except HistoryError as exc:
            page = {
                "chatId": chat_id, "sessionId": session_id, "historyId": history_id,
                "error": str(exc), "errorCode": exc.code,
            }
        return [{"type": "session.history.result", **page}, {"type": "bridge.done", "chatId": chat_id}]

    def _request_permission(self, chat_id: str, message: dict[str, Any], emit: Callable[[dict[str, Any]], None] | None) -> str | dict[str, Any]:
        params = message.get("params") if isinstance(message.get("params"), dict) else {}
        question = message.get("method") == "elicitation/create"
        schema = validate_form(params) if question else None
        options = params.get("options") if isinstance(params, dict) and isinstance(params.get("options"), list) else []
        tool_call = params.get("toolCall") if isinstance(params, dict) and isinstance(params.get("toolCall"), dict) else {}
        approval_id = "approval_" + secrets.token_urlsafe(12)
        created_at = int(time.time() * 1000)
        requested = {
            "type": "approval.requested",
            "approvalId": approval_id,
            "chatId": chat_id,
            "action": "question" if question else _string_or_default(tool_call.get("kind"), "tool_permission"),
            "summary": _string_or_default(params.get("message"), "Agent asks a question") if question else _string_or_default(tool_call.get("title"), "Agent requests permission"),
            "details": {"requestedSchema": schema} if question else tool_call,
            "interaction": "question" if question else "permission",
            **({"requestedSchema": schema} if question else {}),
            "options": options,
            "createdAt": created_at,
            "expiresAt": created_at + int(APPROVAL_TIMEOUT_SECONDS * 1000),
        }
        if message.get("_operationId"):
            requested["operationId"] = message["_operationId"]
        pending = PendingApproval(options, threading.Condition(), deepcopy(requested), emit)
        with self._approval_lock:
            self._pending_approvals[approval_id] = pending
            if emit is not None:
                emit(requested)
                if pending.decision is None and not message.get("_background"):
                    emit(self._chat_status_event(chat_id, "waitingApproval"))
            else:
                self._append_event(chat_id, requested)

        with pending.condition:
            cancellation = message.get("_cancelEvent")
            while pending.decision is None:
                remaining = max(0.0, (requested["expiresAt"] - time.time() * 1000) / 1000)
                if remaining == 0 or (isinstance(cancellation, threading.Event) and cancellation.is_set()):
                    break
                pending.condition.wait(timeout=min(remaining, 0.2))
        self._resolve_approval(approval_id, "expired", chat_id)
        decision = pending.decision or "denied"

        if emit is not None and not message.get("_background"):
            with self._prompt_lock:
                active = self._active_prompts.get(chat_id)
                queued_count = len(self._prompt_queues.get(chat_id, ()))
                # Native permission callbacks can resolve after an abort/idle.
                # Do not revive an operation that has already ended.
                status = "busy" if active is not None else (
                    "failed" if self._chat_status.get(chat_id) == "failed" else "idle")
                emit(self._chat_status_event(chat_id, status, active.operation_id if active is not None else None, queued_count))
        if question:
            return {"action": "accept", "content": pending.answers} if decision == "approved" else {"action": "cancel"}
        return pending.option_id or _select_permission_option(options, decision)

    def _chat_attach_response(
        self,
        payload: dict[str, Any],
        emit: Callable[[dict[str, Any]], None] | None = None,
    ) -> list[dict[str, Any]]:
        chat_id = _string_or_default(payload.get("chatId"), "unknown-chat")
        last_event_id = _int_or_default(payload.get("lastEventId"), 0)
        last_event_generation = _optional_string(payload.get("lastEventGeneration"))
        session_id = _optional_string(payload.get("sessionId"))
        binding_error: AcpAgentError | None = None
        if session_id is not None:
            try:
                self.agent_manager.restore_session(
                    chat_id,
                    _string_or_default(payload.get("agentId"), "copilot-cli"),
                    _string_or_default(payload.get("workspacePath"), ""),
                    session_id,
                    _bool_or_default(payload.get("sessionResumable"), False),
                    lambda binding: self._record_broadcast(chat_id, self._session_binding_event(chat_id, binding), exclude=emit),
                )
            except AcpAgentError as exc:
                binding_error = exc
        with self._prompt_lock:
            active_operation = self._active_prompts.get(chat_id)
            queued_count = len(self._prompt_queues.get(chat_id, ()))
            with self._event_lock:
                event_generation = self._chat_event_generations.get(chat_id, self._event_generation)
                event_log = self._event_logs.get(chat_id, [])
                latest_event_id = self._next_event_ids.get(chat_id, 1) - 1
                checkpoint_reset = (
                    (last_event_generation is not None and last_event_generation != event_generation)
                    or last_event_id > latest_event_id
                )
                effective_last_event_id = 0 if checkpoint_reset else last_event_id
                oldest_event_id = int(event_log[0].get("eventId", 0)) if event_log else latest_event_id + 1
                replay_truncated = effective_last_event_id < oldest_event_id - 1
                events = [event.copy() for event in event_log if int(event.get("eventId", 0)) > effective_last_event_id]
                session_events: list[dict[str, Any]] = []
                if binding_error is not None:
                    session_events.append(
                        self._append_event(
                            chat_id,
                            {
                                "type": "chat.session.error",
                                "chatId": chat_id,
                                "sessionId": session_id,
                                "error": str(binding_error),
                            },
                        )
                    )
                status = "failed" if binding_error is not None else self._chat_status.get(chat_id, "idle")
                self._chat_status[chat_id] = status
                status_payload: dict[str, Any] = {
                    "type": "chat.status",
                    "chatId": chat_id,
                    "status": status,
                    "queuedCount": queued_count,
                    **self._copilot_activity.get(chat_id, {"backgroundWork": False, "scheduledTasks": 0}),
                }
                if active_operation is not None:
                    status_payload["operationId"] = active_operation.operation_id
                status_event = self._append_event(chat_id, status_payload)
                for subscriber in self._subscribers(chat_id):
                    if not _same_emitter(subscriber, [emit] if emit else []):
                        for event in [*session_events, status_event]:
                            subscriber(event)
                status_snapshot = {**status_event, "snapshot": True}
                try:
                    title = self.shared.title_snapshot(chat_id)
                except ControlError as error:
                    # Legacy attach can precede registration and has no catalog title yet.
                    if error.code != "NOT_FOUND":
                        raise
                else:
                    status_snapshot.update({key: title[key] for key in ("chatTitle", "titleRevision", "titleGeneration")})
                resync_responses = (
                    [
                        {
                            "type": "chat.resyncRequired",
                            "chatId": chat_id,
                            "latestEventId": latest_event_id,
                            "reason": "event log no longer contains requested history",
                        }
                    ]
                    if replay_truncated
                    else []
                )
                responses = [
                    {
                        "type": "chat.attached",
                        "chatId": chat_id,
                        "latestEventId": latest_event_id,
                        "eventGeneration": event_generation,
                        "replayed": len(events),
                        "checkpointReset": checkpoint_reset,
                    },
                    *resync_responses,
                    *events,
                    *session_events,
                    {
                        "type": "approval.snapshot",
                        "chatId": chat_id,
                        "approvals": [
                            deepcopy(pending.requested) for pending in self._pending_approvals.values()
                            if pending.requested["chatId"] == chat_id
                        ],
                    },
                    status_snapshot,
                ]
                self.console.observe(responses[0])
                for response in resync_responses:
                    self.console.observe(response)
                if emit is not None:
                    subscribers = self._chat_subscribers.setdefault(chat_id, [])
                    if not _same_emitter(emit, subscribers):
                        subscribers.append(emit)
                    self._chat_emitters[chat_id] = emit
                    for response in responses:
                        emit(response)
                    return []
                return responses

    def _resolve_approval(
        self, approval_id: str, decision: str, chat_id: str | None = None,
        *, option_id: str | None = None, answers: Any = None,
    ) -> dict[str, Any] | None:
        with self._approval_lock:
            result = self._approval_results.get(approval_id)
            if result is not None:
                if decision == "approved" and approval_id in self._approval_answers and answers != self._approval_answers[approval_id]:
                    return None
                return result if chat_id is None or result["chatId"] == chat_id else None
            pending = self._pending_approvals.get(approval_id)
            if pending is None or (chat_id is not None and pending.requested["chatId"] != chat_id):
                return None
            now = int(time.time() * 1000)
            if now >= pending.requested["expiresAt"]:
                decision = "expired"
            if decision not in {"approved", "denied", "expired"}:
                return None
            question = pending.requested.get("interaction") == "question"
            if decision != "expired":
                if question:
                    if option_id is not None:
                        return None
                    if decision == "approved":
                        try:
                            pending.answers = validate_answers(pending.requested["requestedSchema"], answers)
                        except ValueError:
                            return None
                else:
                    if answers is not None:
                        return None
                    selected = option_id or _select_permission_option(pending.options, decision)
                    option = next((item for item in pending.options if item.get("optionId") == selected), None)
                    if option is None or not str(option.get("kind", "")).startswith("allow" if decision == "approved" else "reject"):
                        # A denial with no advertised reject option cancels the RPC.
                        if decision == "approved" or option_id is not None:
                            return None
                    pending.option_id = selected
            result = {
                "type": "approval.resolved",
                "approvalId": approval_id,
                "chatId": pending.requested["chatId"],
                "status": decision,
                "decidedAt": now,
                **({"optionId": pending.option_id} if pending.option_id else {}),
            }
            with pending.condition:
                pending.decision = decision
                self._pending_approvals.pop(approval_id)
                self._approval_results[approval_id] = result
                if pending.answers is not None:
                    self._approval_answers[approval_id] = deepcopy(pending.answers)
                while len(self._approval_results) > APPROVAL_RESULT_LIMIT:
                    oldest = next(iter(self._approval_results))
                    self._approval_results.pop(oldest)
                    self._approval_answers.pop(oldest, None)
                try:
                    if pending.emit is not None:
                        pending.emit(result)
                    else:
                        self._append_event(result["chatId"], result)
                finally:
                    pending.condition.notify_all()
            return result

    def _append_event(self, chat_id: str, event: dict[str, Any], log_operation_id: str | None = None) -> dict[str, Any]:
        with self._event_lock:
            if event.get("type") != "chat.deleted" and self.shared.is_deleted(chat_id):
                return {"type": "chat.deleted", "chatId": chat_id}
            event_id = self._next_event_ids.get(chat_id, 1)
            enriched = self.attachments.project_update(chat_id, event)
            enriched.setdefault("chatId", chat_id)
            enriched["eventId"] = event_id
            enriched.setdefault("timestamp", int(time.time() * 1000))
            if enriched.get("type") == "chat.session":
                try:
                    chat = self.shared.chat(chat_id)
                except ControlError as error:
                    if error.code != "NOT_FOUND":
                        raise
                else:
                    alias = self.shared.session_title(chat["agentId"], chat["workspacePath"], enriched["sessionId"])
                    enriched.update(chatTitle=alias if alias is not None else chat["chatTitle"],
                                    titleRevision=chat.get("titleRevision", 0) + int(alias is not None and alias != chat["chatTitle"]),
                                    titleGeneration=self.shared.generation)
            if enriched.get("type") == "chat.status":
                self._chat_status[chat_id] = _string_or_default(enriched.get("status"), "idle")
            full_event = enriched
            enriched = self.tool_details.capture(chat_id, enriched, self.tool_details.scope(chat_id))
            self.shared.append(chat_id, enriched)
            self._next_event_ids[chat_id] = event_id + 1
            log = self._event_logs.setdefault(chat_id, [])
            log.append(enriched)
            if len(log) > CHAT_EVENT_LOG_LIMIT:
                del log[: len(log) - CHAT_EVENT_LOG_LIMIT]
            self.console.observe(full_event, log_operation_id)
            if self.local_client is not None:
                self.local_client.observe_event(full_event)
            return enriched

    def _record_broadcast(self, chat_id: str, event: dict[str, Any], exclude=None) -> dict[str, Any]:
        with self._event_lock:
            enriched = self._append_event(chat_id, event)
            for subscriber in self._subscribers(chat_id):
                if not _same_emitter(subscriber, [exclude] if exclude else []):
                    subscriber(enriched)
            return enriched

    def local_approvals(self) -> list[dict[str, Any]]:
        with self._approval_lock:
            now = int(time.time() * 1000)
            return [
                deepcopy(pending.requested) for pending in self._pending_approvals.values()
                if pending.requested["expiresAt"] > now
            ]

    def local_approval_count(self) -> int:
        with self._approval_lock:
            now = int(time.time() * 1000)
            return sum(pending.requested["expiresAt"] > now for pending in self._pending_approvals.values())

    def _chat_status_event(
        self,
        chat_id: str,
        status: str,
        operation_id: str | None = None,
        queued_count: int = 0,
    ) -> dict[str, Any]:
        event: dict[str, Any] = {
            "type": "chat.status",
            "chatId": chat_id,
            "status": status,
            "queuedCount": queued_count,
            **self._copilot_activity.get(chat_id, {}),
        }
        if operation_id is not None:
            event["operationId"] = operation_id
        return event

    @staticmethod
    def _session_binding_event(chat_id: str, binding: AcpSessionBinding) -> dict[str, Any]:
        event: dict[str, Any] = {
            "type": "chat.session",
            "chatId": chat_id,
            "sessionId": binding.session_id,
            "resumable": binding.resumable,
        }
        if binding.replaced_session_id is not None:
            event["replacedSessionId"] = binding.replaced_session_id
        if binding.history_replay_supported is not None:
            event["historyReplaySupported"] = binding.history_replay_supported
        return event

    def _shared_config_response(self, payload: dict[str, Any]) -> list[dict[str, Any]]:
        chat_id = _string_or_default(payload.get("chatId"), "unknown-chat")
        with self._prompt_lock, self._event_lock:
            busy = (
                chat_id in self._active_prompts or self._has_background_work(chat_id) or chat_id in self._history_loading_chats
                or chat_id in self._configuring_chats
                or any(p.requested["chatId"] == chat_id for p in self._pending_approvals.values())
            )
            if busy:
                return [
                    {"type": "session/update", "chatId": chat_id, "update": {
                        "sessionUpdate": "tool_call_update", "toolCallId": "config_busy",
                        "title": "Configuration unavailable", "status": "failed",
                        "content": {"error": "Chat is busy. Finish its task, approval or session change first."},
                    }},
                    {"type": "bridge.done", "chatId": chat_id},
                ]
            self._configuring_chats.add(chat_id)
        try:
            responses = (
                self._session_set_config_option_response(payload)
                if payload["type"] == "session.setConfigOption"
                else self._session_refresh_config_options_response(payload)
            )
            published = []
            with self._event_lock:
                for response in responses:
                    if response["type"] == "bridge.done":
                        published.append(response)
                        continue
                    event = self._append_event(chat_id, response)
                    published.append(event)
                    for subscriber in self._subscribers(chat_id):
                        subscriber(event)
            return published
        finally:
            with self._prompt_lock:
                self._configuring_chats.discard(chat_id)

    def _session_set_config_option_response(self, payload: dict[str, Any]) -> list[dict[str, Any]]:
        chat_id = _string_or_default(payload.get("chatId"), "unknown-chat")
        agent_id = _string_or_default(payload.get("agentId"), "copilot-cli")
        workspace_path = _string_or_default(payload.get("workspacePath"), "")
        config_id = _string_or_default(payload.get("configId"), "")
        value = _string_or_default(payload.get("value"), "")
        session_id = _optional_string(payload.get("sessionId"))
        session_resumable = _bool_or_default(payload.get("sessionResumable"), False)
        bindings: list[AcpSessionBinding] = []
        try:
            updates = self.agent_manager.set_config_option(
                chat_id,
                agent_id,
                workspace_path,
                config_id,
                value,
                session_id,
                session_resumable,
                bindings.append,
            )
        except AcpAgentError as exc:
            updates = [
                {
                    "type": "session/update",
                    "chatId": chat_id,
                    "update": {
                        "sessionUpdate": "tool_call_update",
                        "toolCallId": "set_config_option",
                        "title": "Set config",
                        "kind": "other",
                        "status": "failed",
                        "content": {"error": str(exc)},
                    },
                }
            ]
        for update in updates:
            update.setdefault("chatId", chat_id)
        return [self._session_binding_event(chat_id, binding) for binding in bindings] + updates + [{"type": "bridge.done", "chatId": chat_id}]

    def _session_refresh_config_options_response(self, payload: dict[str, Any]) -> list[dict[str, Any]]:
        chat_id = _string_or_default(payload.get("chatId"), "unknown-chat")
        agent_id = _string_or_default(payload.get("agentId"), "copilot-cli")
        workspace_path = _string_or_default(payload.get("workspacePath"), "")
        session_id = _optional_string(payload.get("sessionId"))
        session_resumable = _bool_or_default(payload.get("sessionResumable"), False)
        bindings: list[AcpSessionBinding] = []
        try:
            updates = self.agent_manager.refresh_config_options(
                chat_id,
                agent_id,
                workspace_path,
                session_id,
                session_resumable,
                bindings.append,
            )
        except AcpAgentError as exc:
            updates = [
                {
                    "type": "session/update",
                    "chatId": chat_id,
                    "update": {
                        "sessionUpdate": "tool_call_update",
                        "toolCallId": "config_refresh",
                        "title": "Config options",
                        "kind": "other",
                        "status": "failed",
                        "content": {"error": str(exc)},
                    },
                }
            ]
        for update in updates:
            update.setdefault("chatId", chat_id)
        return [self._session_binding_event(chat_id, binding) for binding in bindings] + updates + [{"type": "bridge.done", "chatId": chat_id}]

    def _log_responses(self, responses: list[dict[str, Any]]) -> None:
        for response in responses:
            # Sequenced events were logged at creation, not once per transport/replay.
            if "eventId" not in response and response.get("type") != "approval.resolved":
                self.console.observe(response)
                if self.local_client is not None and response.get("type") in {"chat.session", "chat.session.error"}:
                    self.local_client.observe_event(response)
        if any(response.get("type") == "bridge.done" for response in responses):
            self.console.finish_responses({str(response.get("chatId", "-")) for response in responses})


def parse_device_info(value: Any) -> DeviceInfo | None:
    if not isinstance(value, dict):
        return None

    name = value.get("name")
    platform = value.get("platform")
    app_version = value.get("appVersion")
    if not isinstance(name, str) or not name.strip():
        return None
    if not isinstance(platform, str) or not platform.strip():
        return None
    if not isinstance(app_version, str) or not app_version.strip():
        return None

    return DeviceInfo(name=name.strip(), platform=platform.strip(), app_version=app_version.strip())


def _string_or_default(value: Any, default: str) -> str:
    return value if isinstance(value, str) else default


def _optional_string(value: Any) -> str | None:
    return value if isinstance(value, str) and value else None


def _bool_or_default(value: Any, default: bool) -> bool:
    return value if isinstance(value, bool) else default


def _int_or_default(value: Any, default: int) -> int:
    return value if isinstance(value, int) else default


def _same_emitter(
    emitter: Callable[[dict[str, Any]], None],
    others: list[Callable[[dict[str, Any]], None]],
) -> bool:
    emitter_id = getattr(emitter, "_connection_id", id(emitter))
    return any(getattr(other, "_connection_id", id(other)) == emitter_id for other in others)


def _latest_visible_messages(updates: list[Any], limit: int) -> list[dict[str, Any]]:
    messages: list[dict[str, Any]] = []
    for event in updates:
        if not isinstance(event, dict):
            continue
        update = event.get("update") if isinstance(event.get("update"), dict) else {}
        role = _visible_message_role(update)
        if role is None:
            continue
        text = _visible_message_text(update)
        if not text.strip():
            continue
        message_id = _string_or_default(update.get("messageId"), "")
        if messages and messages[-1].get("role") == role and (message_id == "" or messages[-1].get("messageId") == message_id):
            messages[-1]["text"] = str(messages[-1].get("text", "")) + text
            if message_id:
                messages[-1]["messageId"] = message_id
        else:
            message: dict[str, Any] = {"role": role, "text": text}
            if message_id:
                message["messageId"] = message_id
            messages.append(message)
    return messages[-limit:]


def _visible_message_role(update: dict[str, Any]) -> str | None:
    session_update = update.get("sessionUpdate")
    if session_update == "user_message_chunk":
        return "user"
    if session_update == "agent_message_chunk":
        return "agent"
    return None


def _visible_message_text(update: dict[str, Any]) -> str:
    text = _string_or_default(update.get("text"), "")
    if not text and isinstance(update.get("content"), dict):
        text = _string_or_default(update["content"].get("text"), "")
    return text


def _select_permission_option(options: list[dict[str, Any]], decision: str) -> str:
    kind = "allow_once" if decision == "approved" else "reject_once"
    matches = [item for item in options if isinstance(item, dict) and item.get("kind") == kind]
    return str(matches[0].get("optionId", "")) if len(matches) == 1 else ""


CHAT_EVENT_LOG_LIMIT = 500
PROMPT_OPERATION_HISTORY_LIMIT = 1000
APPROVAL_TIMEOUT_SECONDS = 300
APPROVAL_RESULT_LIMIT = 1000
