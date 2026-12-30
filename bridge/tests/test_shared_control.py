from __future__ import annotations

import io
import json
import tempfile
import time
import socket
import struct
import threading
import sqlite3
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from android_acp_bridge.acp_agent import AcpAgentError, AcpAgentSession
from android_acp_bridge.config import BridgeConfig
from android_acp_bridge.pairing import PairingStore
from android_acp_bridge.runtime import BridgeRuntime
from android_acp_bridge.shared_state import SharedState
from android_acp_bridge.stdlib_server import BridgeHTTPServer, _read_websocket_frame
from test_runtime import BlockingAgentManager, FakeAgentManager


class SharedControlTests(unittest.TestCase):
    def test_immediate_delivery_receipts_survive_restart_without_reexecution(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "input.sqlite3"
            state = SharedState(path)
            state.register({"chatId": "chat", "workspacePath": str(Path.cwd())})
            for index, (identity, delivered) in enumerate((("sent", True), ("uncertain", False))):
                state.append("chat", {"type": "operation.accepted", "eventId": index * 2 + 1, "timestamp": 1,
                    "operationId": identity, "content": identity, "state": "sending", "source": "human"})
                if delivered:
                    state.append("chat", {"type": "operation.delivered", "eventId": index * 2 + 2, "timestamp": 2,
                        "operationId": identity, "status": "delivered", "parentOperationId": "original", "messageId": "native"})
            state.close()
            runtime = BridgeRuntime(BridgeConfig(shared_state_store=path), PairingStore(), agent_manager=FakeAgentManager())
            try:
                self.assertEqual(runtime.shared.task("chat", "sent")["state"], "delivered")
                self.assertEqual(runtime.shared.task("chat", "uncertain")["state"], "interrupted")
                for identity in ("sent", "uncertain"):
                    result = runtime.websocket_responses({"type": "chat.prompt", "chatId": "chat",
                        "operationId": identity, "content": identity, "workspacePath": str(Path.cwd())})
                    self.assertTrue(result[0]["duplicate"])
                    self.assertFalse(runtime._active_prompts)
            finally:
                runtime.shared.close()

    def test_rename_persists_broadcasts_and_overlays_scoped_session_names_after_restart(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "names.sqlite3"
            runtime = self.runtime(shared_state_store=path)
            self.register(runtime)
            runtime._record_broadcast("chat", {"type": "chat.session", "sessionId": "saved", "resumable": True})
            self.request(runtime, "chat.register", chatId="same-session", workspacePath=str(Path.cwd()),
                         agentId="copilot-cli", sessionId="saved")
            phone = []
            runtime.websocket_responses({"type": "chat.attach", "chatId": "chat"}, phone.append)
            result = self.request(runtime, "chat.rename", chatId="chat", title="  Latest name  ", expectedSessionId="saved")
            self.assertEqual(result["status"], "ok")
            self.assertFalse(result["data"]["providerRenamed"])
            self.assertEqual(result["data"]["chat"]["chatTitle"], "Latest name")
            self.assertEqual(runtime.shared.chat("same-session")["chatTitle"], "Latest name")
            self.assertEqual(next(e["chatTitle"] for e in reversed(phone) if e["type"] == "chat.title"), "Latest name")
            self.request(runtime, "chat.register", chatId="chat", workspacePath=str(Path.cwd()),
                         agentId="copilot-cli", chatTitle="Stale")
            attached = runtime.websocket_responses({"type": "chat.attach", "chatId": "chat", "chatTitle": "Stale"})
            self.assertEqual(attached[-1]["chatTitle"], "Latest name")
            self.assertEqual(runtime.shared.chat("chat")["titleRevision"], 1)
            runtime.shared.close()
            restored = self.runtime(shared_state_store=path)
            self.assertEqual(restored.shared.chat("chat")["chatTitle"], "Latest name")
            with patch.object(restored.agent_manager, "list_sessions", return_value=[
                {"sessionId": "saved", "title": "Provider old name", "cwd": str(Path.cwd())},
                {"sessionId": "saved", "title": "Different workspace", "cwd": directory},
            ]):
                rows = restored.websocket_responses({"type": "session.list", "agentId": "copilot-cli",
                                                     "workspacePath": str(Path.cwd())})[0]["sessions"]
            self.assertEqual([row["title"] for row in rows], ["Latest name", "Different workspace"])
            self.request(restored, "chat.delete", chatId="chat")
            imported = self.request(restored, "chat.register", chatId="imported", workspacePath=str(Path.cwd()),
                                    agentId="copilot-cli", sessionId="saved")["data"]["chat"]
            self.assertEqual(imported["chatTitle"], "Latest name")
            self.assertIsNone(restored.shared.session_title("qwen-code", str(Path.cwd()), "saved"))
            restored.shared.close()

    def test_rename_validation_conflicts_provider_failure_and_storage_failure_are_explicit(self):
        runtime = self.runtime()
        original = self.register(runtime)["chatTitle"]
        for title in ("", " \t", "x" * 257, "a\nb", "a\x1bb", 7, None):
            self.assertEqual(self.request(runtime, "chat.rename", chatId="chat", title=title)["code"], "INVALID_ARGS")
        self.assertEqual(self.request(runtime, "chat.rename", chatId="chat", title="x",
                                      expectedSessionId="stale")["code"], "CONFLICT")
        for busy in (runtime._configuring_chats, runtime._history_loading_chats):
            busy.add("chat")
            self.assertEqual(self.request(runtime, "chat.rename", chatId="chat", title="x")["code"], "CONFLICT")
            busy.remove("chat")
        with patch.object(runtime.agent_manager, "rename_session", side_effect=AcpAgentError("denied")):
            self.assertEqual(self.request(runtime, "chat.rename", chatId="chat", title="x")["code"], "PROVIDER_ERROR")
        self.assertEqual(runtime.shared.chat("chat")["chatTitle"], original)
        self.assertFalse(runtime._configuring_chats)
        runtime.shared.db.execute("CREATE TRIGGER rename_failure BEFORE INSERT ON events BEGIN SELECT RAISE(ABORT, 'test'); END")
        self.assertEqual(self.request(runtime, "chat.rename", chatId="chat", title="x")["status"], "error")
        self.assertEqual(runtime.shared.chat("chat")["chatTitle"], original)
        runtime.shared.db.execute("DROP TRIGGER rename_failure")
        with patch.object(runtime.shared, "session_title", side_effect=sqlite3.OperationalError("read failed")), \
                patch.object(runtime.agent_manager, "list_sessions", return_value=[{"sessionId": "saved"}]):
            result = runtime.websocket_responses({"type": "session.list", "agentId": "copilot-cli",
                                                  "workspacePath": str(Path.cwd())})[0]
            self.assertIn("error", result)
            self.assertEqual(result["sessions"], [])

    def test_unbound_rename_attaches_alias_on_first_session_without_prompting(self):
        runtime = self.runtime()
        self.register(runtime)
        self.request(runtime, "chat.rename", chatId="chat", title="Before first turn")
        runtime._record_broadcast("chat", {"type": "chat.session", "sessionId": "first", "resumable": True})
        self.assertEqual(runtime.shared.session_title("copilot-cli", str(Path.cwd()), "first"), "Before first turn")
        runtime._record_broadcast("chat", {"type": "chat.session", "sessionId": "second", "resumable": True})
        self.assertIsNone(runtime.shared.session_title("copilot-cli", str(Path.cwd()), "second"))
        runtime._record_broadcast("chat", {"type": "chat.title", "chatTitle": "Second name",
                                         "titleRevision": 2, "titleGeneration": runtime.shared.generation})
        returned = runtime._record_broadcast("chat", {"type": "chat.session", "sessionId": "first", "resumable": True})
        self.assertEqual(returned["chatTitle"], "Before first turn")
        self.assertEqual(runtime.shared.chat("chat")["chatTitle"], "Before first turn")
        self.assertGreater(returned["titleRevision"], 2)

    def test_rename_reserves_chat_against_concurrent_prompt_delete_and_rename(self):
        runtime = self.runtime()
        self.register(runtime)
        entered, release = threading.Event(), threading.Event()
        def rename(*args):
            entered.set()
            self.assertTrue(release.wait(5))
            return True
        with patch.object(runtime.agent_manager, "rename_session", side_effect=rename):
            results = []
            worker = threading.Thread(target=lambda: results.append(self.request(
                runtime, "chat.rename", chatId="chat", title="First name")))
            worker.start()
            try:
                self.assertTrue(entered.wait(3))
                self.assertEqual(self.request(runtime, "chat.rename", chatId="chat", title="Second")["code"], "CONFLICT")
                self.assertEqual(self.request(runtime, "chat.delete", chatId="chat")["code"], "CONFLICT")
                prompt = runtime.websocket_responses({"type": "chat.prompt", "chatId": "chat",
                                                      "operationId": "busy", "content": "Must not start"})
                self.assertTrue(any(e.get("error") for e in prompt))
            finally:
                release.set()
                worker.join(5)
            self.assertEqual(results[0]["status"], "ok")
            self.assertTrue(results[0]["data"]["providerRenamed"])
            self.assertEqual(runtime.shared.chat("chat")["chatTitle"], "First name")

    def test_delete_retries_failed_idle_process_release_without_reviving_chat(self):
        runtime = self.runtime()
        self.register(runtime)
        with patch.object(runtime.agent_manager, "release_chat", side_effect=[AcpAgentError("close failed"), None]) as release:
            self.assertEqual(self.request(runtime, "chat.delete", chatId="chat")["status"], "error")
            self.assertTrue(runtime.shared.is_deleted("chat"))
            self.assertEqual(self.request(runtime, "chat.delete", chatId="chat")["status"], "ok")
            self.assertEqual(release.call_count, 2)

    def test_unpublished_resume_is_hidden_and_tombstoned_after_restart(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "shared.sqlite3"
            shared = SharedState(path)
            shared.register({"chatId": "pending", "workspacePath": str(Path.cwd())}, pending=True)
            self.assertEqual(shared.chats(include_deleted=True), [])
            shared.close()
            restored = SharedState(path)
            try:
                self.assertTrue(restored.is_deleted("pending"))
                self.assertEqual(restored.chats(), [])
            finally:
                restored.close()

    def test_shared_delete_is_durable_idempotent_and_blocks_late_registration(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "shared.sqlite3"
            runtime = self.runtime(shared_state_store=path)
            self.register(runtime)
            self.register(runtime, "other")
            phone = []
            runtime.websocket_responses({"type": "chat.attach", "chatId": "chat"}, phone.append)
            runtime._append_event("chat", {"type": "operation.accepted", "operationId": "old", "content": "private"})
            runtime.agent_manager.release_chat = Mock()
            result = self.request(runtime, "chat.delete", chatId="chat")
            self.assertEqual(result["data"], {"chatId": "chat", "deleted": True})
            runtime.agent_manager.release_chat.assert_called_once_with("chat")
            self.assertTrue(any(e["type"] == "chat.deleted" for e in phone))
            self.assertNotIn("chat", runtime._event_logs)
            self.assertEqual(self.request(runtime, "chat.delete", chatId="chat")["status"], "ok")
            self.assertEqual([c["chatId"] for c in runtime.shared.chats()], ["other"])
            tombstones = self.request(runtime, "chat.list", includeDeleted=True)["data"]["chats"]
            self.assertTrue(next(c for c in tombstones if c["chatId"] == "chat")["deleted"])
            for table in ("events", "tasks", "images"):
                self.assertEqual(runtime.shared.db.execute(f"SELECT count(*) FROM {table} WHERE chat='chat'").fetchone()[0], 0)
            runtime._append_event("chat", {"type": "chat.status", "status": "busy"})
            self.assertNotIn("chat", runtime._event_logs)
            runtime.shared.close()
            restored = self.runtime(shared_state_store=path)
            for action in ("chat.register", "chat.read", "chat.send", "chat.configure"):
                self.assertEqual(self.request(restored, action, chatId="chat", agentId="copilot-cli",
                                              workspacePath=str(Path.cwd()))["code"], "DELETED")
            for kind in ("chat.attach", "chat.prompt", "session.loadRecent", "session.resume"):
                response = restored.websocket_responses({"type": kind, "chatId": "chat",
                                                         "workspacePath": str(Path.cwd()), "content": "late"})
                self.assertEqual(response[0]["code"], "DELETED")
            self.assertEqual(restored._active_prompts, {})
            restored.shared.close()

    def test_delete_during_session_attach_is_rejected_without_cancelling_it(self):
        runtime = self.runtime()
        self.register(runtime)
        entered, release = threading.Event(), threading.Event()
        def restore(*args):
            entered.set()
            self.assertTrue(release.wait(5))
        with patch.object(runtime.agent_manager, "restore_session", side_effect=restore):
            thread = threading.Thread(target=lambda: runtime.websocket_responses({
                "type": "chat.attach", "chatId": "chat", "sessionId": "saved"}, emit=lambda _: None))
            thread.start()
            try:
                self.assertTrue(entered.wait(5))
                self.assertEqual(self.request(runtime, "chat.delete", chatId="chat")["code"], "CONFLICT")
                self.assertFalse(runtime.shared.is_deleted("chat"))
            finally:
                release.set()
                thread.join(5)
        self.assertEqual(self.request(runtime, "chat.delete", chatId="chat")["status"], "ok")

    def test_delete_storage_failure_rolls_back_and_missing_ids_get_tombstones(self):
        runtime = self.runtime()
        self.register(runtime)
        runtime.shared.db.execute("CREATE TRIGGER deletion_failure BEFORE DELETE ON events BEGIN SELECT RAISE(ABORT, 'test'); END")
        runtime._append_event("chat", {"type": "chat.status", "status": "idle"})
        self.assertEqual(self.request(runtime, "chat.delete", chatId="chat")["status"], "error")
        self.assertFalse(runtime.shared.is_deleted("chat"))
        self.assertTrue(runtime.shared.events("chat")["events"])
        runtime.shared.db.execute("DROP TRIGGER deletion_failure")
        self.assertEqual(self.request(runtime, "chat.delete", chatId="offline-local")["status"], "ok")
        self.assertTrue(runtime.shared.is_deleted("offline-local"))

    def test_busy_and_queued_tasks_cannot_be_deleted(self):
        manager = BlockingAgentManager()
        runtime = self.runtime(manager=manager)
        self.register(runtime)
        self.request(runtime, "chat.send", chatId="chat", operationId="one", content="one")
        self.request(runtime, "chat.send", chatId="chat", operationId="two", content="two")
        try:
            self.assertEqual(self.request(runtime, "chat.delete", chatId="chat")["code"], "CONFLICT")
            self.assertEqual(len(runtime.shared.tasks("chat")), 2)
        finally:
            manager.release.set()
            self.wait_done(runtime, "chat", "two")

    def test_background_receipt_is_interrupted_not_completed_after_restart(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "shared.sqlite3"
            runtime = self.runtime(shared_state_store=path)
            try:
                self.register(runtime)
                runtime._append_event("chat", {"type": "operation.accepted", "operationId": "background",
                                              "state": "starting", "content": "work"})
                runtime._append_event("chat", {"type": "operation.background", "operationId": "background",
                                              "status": "background"})
                runtime._append_event("chat", {"type": "chat.activity", "backgroundWork": True, "scheduledTasks": 2})
                self.assertEqual(runtime.shared.task_receipt("chat", "background")["state"], "background")
                self.assertTrue(runtime.shared.chat("chat")["backgroundWork"])
            finally:
                runtime.shared.close()
            restored = self.runtime(shared_state_store=path)
            try:
                self.assertEqual(restored.shared.task_receipt("chat", "background")["state"], "interrupted")
                self.assertEqual(restored.shared.chat("chat")["status"], "interrupted")
                self.assertFalse(restored.shared.chat("chat")["backgroundWork"])
                self.assertEqual(restored.shared.chat("chat")["scheduledTasks"], 0)
            finally:
                restored.shared.close()

    def test_durable_receipt_is_exact_bounded_and_survives_journal_reset(self):
        with tempfile.TemporaryDirectory() as directory:
            runtime = self.runtime(shared_state_store=Path(directory) / "shared.sqlite3")
            self.register(runtime)
            runtime._append_event("chat", {"type": "operation.accepted", "operationId": "mochi",
                                         "state": "starting", "content": "private prompt", "source": "mochi"})
            runtime._append_event("chat", {"type": "operation.accepted", "operationId": "queued",
                                         "state": "queued", "content": "later", "source": "mochi"})
            runtime._append_event("chat", {"type": "session/update", "update": {
                "sessionUpdate": "agent_thought_chunk", "content": {"type": "text", "text": "private thought"}}})
            runtime._append_event("chat", {"type": "session/update", "update": {
                "sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "result " * 1000}}})
            runtime._append_event("chat", {"type": "chat.status", "status": "waitingApproval"})
            waiting = self.request(runtime, "task.read", chatId="chat", taskId="mochi")["data"]["task"]
            self.assertEqual(waiting["state"], "waitingApproval")
            self.assertEqual(len(waiting["resultText"]), 2000)
            self.assertTrue(waiting["resultTruncated"])
            self.assertNotIn("contentDigest", waiting)
            self.assertNotIn("private", waiting["resultText"])
            self.assertEqual(self.request(runtime, "task.read", chatId="chat", taskId="queued")["data"]["task"]["resultText"], "")
            runtime._append_event("chat", {"type": "chat.status", "status": "busy"})
            runtime._append_event("chat", {"type": "operation.done", "operationId": "mochi", "status": "completed"})
            receipt = self.request(runtime, "task.read", chatId="chat", taskId="mochi")["data"]["task"]
            self.assertGreater(receipt["revision"], waiting["revision"])
            runtime.shared.reset_events("chat")
            self.assertEqual(self.request(runtime, "task.read", chatId="chat", taskId="mochi")["data"]["task"], receipt)
            self.assertNotIn("resultText", runtime.shared.tasks("chat")[0])
            runtime.shared.close()
            restored = self.runtime(shared_state_store=Path(directory) / "shared.sqlite3")
            try:
                self.assertEqual(self.request(restored, "task.read", chatId="chat", taskId="mochi")["data"]["task"], receipt)
                interrupted = self.request(restored, "task.read", chatId="chat", taskId="queued")["data"]["task"]
                self.assertEqual(interrupted["state"], "interrupted")
                self.assertGreater(interrupted["revision"], 1)
            finally:
                restored.shared.close()

    def test_receipt_lookup_never_creates_or_resends_work(self):
        runtime = self.runtime()
        self.register(runtime)
        self.assertEqual(self.request(runtime, "task.read", chatId="chat", taskId="absent")["code"], "NOT_FOUND")
        self.assertEqual(self.request(runtime, "task.read", chatId="chat", taskId="")["code"], "INVALID_ARGS")
        self.assertEqual(runtime.shared.tasks("chat"), [])
        self.assertEqual(runtime._active_prompts, {})

    def runtime(self, **config) -> BridgeRuntime:
        manager = config.pop("manager", FakeAgentManager())
        instance = BridgeRuntime(BridgeConfig(machine_name="test", **config), PairingStore(), False, manager)
        self.addCleanup(instance.shared.close)
        return instance

    def request(self, runtime, action, **args):
        response = runtime.websocket_responses({"type": "control.request", "requestId": "request", "action": action, **args})
        self.assertEqual(response[0]["requestId"], "request")
        self.assertEqual(response[-1]["type"], "bridge.done")
        return response[0]

    def register(self, runtime, identity="chat"):
        result = self.request(runtime, "chat.register", chatId=identity, workspacePath=str(Path.cwd()), agentId="copilot-cli")
        self.assertEqual(result["status"], "ok")
        return result["data"]["chat"]

    def wait_done(self, runtime, identity, task):
        operation = runtime._prompt_operations[(identity, task)]
        self.assertTrue(operation.completed.wait(5))

    def test_catalog_register_keeps_identity_and_binding(self):
        runtime = self.runtime()
        chat = self.register(runtime)
        response = self.request(runtime, "chat.register", chatId="chat", workspacePath="X:\\wrong", agentId="claude-code")
        self.assertEqual(response["data"]["chat"], chat)
        self.assertEqual(self.request(runtime, "chat.list")["data"]["chats"][0]["chatId"], "chat")
        self.assertEqual(len(runtime.workspaces_response()["workspaces"]), 1)
        self.assertEqual(runtime.public_workspaces_response(), {"workspaces": []})

    def test_native_agents_can_register_and_create_shared_chats(self):
        runtime = self.runtime()
        for agent in ("kimi-cli", "qwen-code", "opencode"):
            registered = self.request(runtime, "chat.register", chatId=agent, workspacePath=str(Path.cwd()), agentId=agent)
            self.assertEqual(registered["status"], "ok")
            created = self.request(runtime, "chat.create", workspaceId=registered["data"]["chat"]["workspaceId"], agentId=agent)
            self.assertEqual(created["status"], "ok")
            self.assertEqual(created["data"]["chat"]["agentId"], agent)
        self.assertEqual(self.request(runtime, "chat.register", chatId="invalid", workspacePath=str(Path.cwd()), agentId="unknown")["code"], "INVALID_ARGS")

    def test_send_is_async_idempotent_and_detects_human_takeover(self):
        manager = BlockingAgentManager()
        runtime = self.runtime(manager=manager)
        self.register(runtime)
        sent = self.request(runtime, "chat.send", chatId="chat", operationId="mochi_1", content="work",
                            source="mochi", expectedHumanRevision=0)
        self.assertEqual(sent["status"], "ok")
        self.assertFalse(manager.release.is_set())
        self.assertTrue(manager.started.wait(2))
        duplicate = self.request(runtime, "chat.send", chatId="chat", operationId="mochi_1", content="work",
                                 source="mochi", expectedHumanRevision=0)
        self.assertTrue(duplicate["data"]["duplicate"])
        conflict = self.request(runtime, "chat.send", chatId="chat", operationId="mochi_1", content="different",
                                source="mochi", expectedHumanRevision=0)
        self.assertEqual(conflict["code"], "CONFLICT")
        queued = self.request(runtime, "chat.send", chatId="chat", operationId="mochi_2", content="followup",
                             source="mochi", expectedHumanRevision=0)
        self.assertEqual(queued["data"]["state"], "queued")
        human = self.request(runtime, "chat.send", chatId="chat", operationId="human_1", content="takeover")
        self.assertEqual(human["status"], "ok")
        self.assertEqual(runtime.shared.task("chat", "mochi_2")["state"], "cancelled")
        stale = self.request(runtime, "chat.send", chatId="chat", operationId="mochi_3", content="stale",
                            source="mochi", expectedHumanRevision=0)
        self.assertEqual(stale["code"], "CONFLICT")
        manager.release.set()
        self.wait_done(runtime, "chat", "human_1")
        self.assertEqual(manager.prompts, ["work", "takeover"])

    def test_shared_snapshot_and_multicast_disconnect(self):
        runtime = self.runtime()
        self.register(runtime)
        first, second = [], []
        a, b = first.append, second.append
        attach = {"type": "chat.attach", "chatId": "chat", "workspacePath": str(Path.cwd()), "agentId": "copilot-cli"}
        runtime.websocket_responses(attach, emit=a)
        runtime.websocket_responses(attach, emit=b)
        self.request(runtime, "chat.send", chatId="chat", operationId="one", content="hello")
        self.wait_done(runtime, "chat", "one")
        self.assertTrue(any(e["type"] == "operation.done" for e in first))
        self.assertEqual([e["eventId"] for e in first if "eventId" in e],
                         [e["eventId"] for e in second if "eventId" in e])
        runtime.detach(a)
        before = len(first)
        self.request(runtime, "chat.send", chatId="chat", operationId="two", content="hello again")
        self.wait_done(runtime, "chat", "two")
        self.assertEqual(len(first), before)
        page = self.request(runtime, "chat.read", chatId="chat", limit=2)["data"]
        self.assertEqual(len(page["events"]), 2)
        self.assertTrue(page["hasMore"])
        self.assertEqual(page["chat"]["status"], "idle")
        self.assertEqual(page["chat"]["humanRevision"], 2)
        self.assertEqual(len(page["tasks"]), 2)
        self.assertTrue(page["online"])
        following = self.request(runtime, "chat.read", chatId="chat", afterEventId=page["nextEventId"])["data"]
        self.assertTrue(all(e["eventId"] > page["nextEventId"] for e in following["events"]))

    def test_restart_preserves_catalog_idempotency_and_interrupted_state(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "private" / "shared.sqlite3"
            runtime = self.runtime(shared_state_store=path)
            self.register(runtime)
            runtime._append_event("chat", {"type": "operation.accepted", "operationId": "unknown",
                                         "state": "running", "content": "do not rerun", "source": "mochi"})
            runtime._append_event("chat", {"type": "chat.status", "status": "busy"})
            generation = runtime.shared.generation
            runtime.shared.close()
            restored = self.runtime(shared_state_store=path)
            try:
                self.assertEqual(restored.shared.generation, generation)
                self.assertEqual(restored.shared.chat("chat")["status"], "interrupted")
                duplicate = self.request(restored, "chat.send", chatId="chat", operationId="unknown",
                                         content="do not rerun", source="mochi", expectedHumanRevision=0)
                self.assertEqual(duplicate["data"]["state"], "interrupted")
                self.assertEqual(restored._active_prompts, {})
                self.assertEqual(restored._next_event_ids["chat"], 3)
            finally:
                restored.shared.close()

    def test_workspace_roots_and_non_destructive_creation(self):
        with tempfile.TemporaryDirectory() as directory:
            runtime = self.runtime(workspace_roots=(directory,))
            path = str(Path(directory) / "project")
            result = self.request(runtime, "workspace.create", mode="directory", path=path)
            self.assertEqual(result["status"], "ok")
            self.assertTrue(Path(path).is_dir())
            conflict = self.request(runtime, "workspace.create", mode="directory", path=path)
            self.assertEqual(conflict["code"], "CONFLICT")
            registered = self.request(runtime, "workspace.create", mode="register_existing", path=path)
            self.assertEqual(registered["data"], result["data"])
            forbidden = self.request(runtime, "workspace.create", mode="directory", path=str(Path(directory).parent / "outside"))
            self.assertEqual(forbidden["code"], "PERMISSION_DENIED")
            created = self.request(runtime, "chat.create", workspaceId=result["data"]["workspace"]["id"],
                                   agentId="copilot-cli", title="Shared title", chatId="new")
            self.assertEqual(created["data"]["chat"]["chatTitle"], "Shared title")

    def test_git_arguments_and_disabled_workspace_creation(self):
        runtime = self.runtime()
        self.assertEqual(self.request(runtime, "workspace.create", path=str(Path.cwd() / "anything"))["code"], "PERMISSION_DENIED")
        with tempfile.TemporaryDirectory() as directory:
            enabled = self.runtime(workspace_roots=(directory,))
            args = {"mode": "clone", "path": str(Path(directory) / "clone")}
            for url in ("file:///secret", "https://user:secret@example.com/repo", "-option"):
                self.assertEqual(self.request(enabled, "workspace.create", repositoryUrl=url, **args)["code"], "INVALID_ARGS")
            with patch("android_acp_bridge.control.subprocess.run", return_value=Mock(returncode=1)) as run:
                result = self.request(enabled, "workspace.create", repositoryUrl="https://example.com/repo", **args)
                self.assertEqual(result["code"], "PROVIDER_ERROR")
                self.assertEqual(run.call_args.args[0][-3:], ["--", "https://example.com/repo", str(Path(args["path"]).resolve())])
                self.assertNotIn("shell", run.call_args.kwargs)

    def test_invalid_reads_and_missing_resources_fail_explicitly(self):
        runtime = self.runtime()
        self.register(runtime)
        self.assertEqual(self.request(runtime, "chat.read", chatId="chat", limit=True)["code"], "INVALID_ARGS")
        self.assertEqual(self.request(runtime, "chat.read", chatId="missing")["code"], "NOT_FOUND")
        self.assertEqual(self.request(runtime, "chat.send", chatId="chat", operationId="x", content="go", source="mochi")["code"], "CONFLICT")

    def test_journal_retention_truncation_and_history_generation(self):
        state = SharedState()
        self.addCleanup(state.close)
        state.register({"chatId": "chat", "workspacePath": str(Path.cwd())})
        state.EVENT_LIMIT = 2
        for index in range(1, 4):
            state.append("chat", {"type": "session/update", "eventId": index, "timestamp": index,
                                 "update": {"text": "x" * (state.EVENT_BYTES + 1)}})
        page = state.events("chat")
        self.assertEqual([e["eventId"] for e in page["events"]], [2, 3])
        self.assertTrue(page["truncated"])
        self.assertTrue(page["events"][0]["truncated"])
        self.assertNotEqual(state.reset_events("chat"), page["eventGeneration"])
        self.assertEqual(state.chat("chat")["humanRevision"], 1)

    def test_cancel_notification_never_consumes_prompt_response(self):
        process = Mock(stdin=io.StringIO())
        session = AcpAgentSession(process, Mock(), "session")
        session.cancel_prompt()
        message = json.loads(process.stdin.getvalue())
        self.assertEqual(message, {"jsonrpc": "2.0", "method": "session/cancel", "params": {"sessionId": "session"}})
        session._output_queue.get.assert_not_called()

    def test_completed_cancel_does_not_relabel_task_as_running(self):
        runtime = self.runtime()
        self.register(runtime)
        self.request(runtime, "chat.send", chatId="chat", operationId="one", content="hello")
        self.wait_done(runtime, "chat", "one")
        self.request(runtime, "task.cancel", chatId="chat", operationId="one")
        self.assertEqual(runtime.shared.task("chat", "one")["state"], "completed")

    def test_configuration_is_confirmed_shared_state_and_busy_rejected(self):
        runtime = self.runtime()
        self.register(runtime)
        refreshed = self.request(runtime, "chat.configure", chatId="chat")
        self.assertEqual(refreshed["status"], "ok")
        self.assertEqual(refreshed["data"]["chat"]["configOptions"][0]["currentValue"], "gpt-5.4")
        configured = self.request(runtime, "chat.configure", chatId="chat", configId="model", value="model-b")
        self.assertEqual(configured["data"]["chat"]["configOptions"][0]["currentValue"], "model-b")
        manager = BlockingAgentManager()
        runtime.agent_manager = manager
        self.request(runtime, "chat.send", chatId="chat", operationId="one", content="wait")
        try:
            rejected = self.request(runtime, "chat.configure", chatId="chat")
            self.assertEqual(rejected["code"], "CONFLICT")
        finally:
            manager.release.set()
            self.wait_done(runtime, "chat", "one")

    def test_cross_chat_workspace_write_conflicts(self):
        manager = BlockingAgentManager()
        runtime = self.runtime(manager=manager)
        self.register(runtime, "one")
        self.register(runtime, "two")
        self.request(runtime, "chat.send", chatId="one", operationId="first", content="wait")
        try:
            rejected = self.request(runtime, "chat.send", chatId="two", operationId="second", content="edit",
                                    source="mochi", expectedHumanRevision=0)
            self.assertEqual(rejected["code"], "CONFLICT")
            self.assertIsNone(runtime.shared.task("two", "second"))
        finally:
            manager.release.set()
            self.wait_done(runtime, "one", "first")

    def test_active_cancellation_is_only_a_request_until_agent_confirms(self):
        manager = BlockingAgentManager()
        manager.cancel_prompt = Mock()
        runtime = self.runtime(manager=manager)
        self.register(runtime)
        self.request(runtime, "chat.send", chatId="chat", operationId="one", content="wait")
        self.assertTrue(manager.started.wait(2))
        try:
            result = self.request(runtime, "task.cancel", chatId="chat", operationId="one")
            self.assertEqual(result["data"]["state"], "cancellation_requested")
            manager.cancel_prompt.assert_called_once_with("chat")
            self.assertEqual(runtime.shared.task("chat", "one")["state"], "running")
        finally:
            manager.release.set()
            self.wait_done(runtime, "chat", "one")

    def test_authenticated_websocket_control_and_two_live_subscribers(self):
        manager = BlockingAgentManager()
        runtime = self.runtime(manager=manager)
        server = BridgeHTTPServer(("127.0.0.1", 0), runtime)
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        token = runtime.issue_device_token()
        connections = []

        def connect():
            connection = socket.create_connection(server.server_address, timeout=5)
            stream = connection.makefile("rb")
            connections.append((connection, stream))
            connection.sendall((
                f"GET /ws?token={token} HTTP/1.1\r\nHost: localhost\r\nUpgrade: websocket\r\n"
                "Connection: Upgrade\r\nSec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\n"
                "Sec-WebSocket-Version: 13\r\n\r\n"
            ).encode())
            self.assertIn(b"101", stream.readline())
            while stream.readline() != b"\r\n":
                pass
            return connection, stream

        def send(connection, payload):
            raw = json.dumps(payload).encode()
            mask = b"\x01\x02\x03\x04"
            size = len(raw)
            header = bytes((0x81, 0x80 | size)) if size < 126 else bytes((0x81, 0xfe)) + struct.pack("!H", size)
            connection.sendall(header + mask + bytes(byte ^ mask[index % 4] for index, byte in enumerate(raw)))

        def until(stream, kind):
            for _ in range(100):
                frame = _read_websocket_frame(stream)
                self.assertIsNotNone(frame)
                event = json.loads(frame[1])
                if event.get("type") == kind:
                    return event
            self.fail(f"Missing {kind}")

        try:
            controller, control_stream = connect()
            send(controller, {"type": "control.request", "requestId": "register", "action": "chat.register",
                              "chatId": "chat", "agentId": "copilot-cli", "workspacePath": str(Path.cwd())})
            self.assertEqual(until(control_stream, "control.result")["status"], "ok")
            first, first_stream = connect()
            second, second_stream = connect()
            for connection, stream in ((first, first_stream), (second, second_stream)):
                send(connection, {"type": "chat.attach", "chatId": "chat", "workspacePath": str(Path.cwd())})
                until(stream, "chat.attached")
            send(controller, {"type": "control.request", "requestId": "send", "action": "chat.send", "chatId": "chat",
                              "operationId": "task", "content": "work", "source": "mochi", "expectedHumanRevision": 0})
            accepted = until(control_stream, "control.result")
            self.assertEqual(accepted["requestId"], "send")
            self.assertEqual(accepted["data"]["taskId"], "task")
            self.assertFalse(manager.release.is_set())
            self.assertTrue(manager.started.wait(2))
            manager.release.set()
            first_done = until(first_stream, "operation.done")
            second_done = until(second_stream, "operation.done")
            self.assertEqual(first_done, second_done)
            self.wait_done(runtime, "chat", "task")
        finally:
            manager.release.set()
            for connection, stream in connections:
                connection.shutdown(socket.SHUT_RDWR)
                stream.close()
                connection.close()
            server.shutdown()
            server.server_close()
            worker.join(5)

    def test_failed_durable_acceptance_never_starts_or_wedges_task(self):
        manager = BlockingAgentManager()
        runtime = self.runtime(manager=manager)
        self.register(runtime)
        with patch.object(runtime.shared, "append", side_effect=sqlite3.OperationalError("disk full")):
            result = self.request(runtime, "chat.send", chatId="chat", operationId="one", content="edit")
        self.assertEqual(result["code"], "PROVIDER_ERROR")
        self.assertEqual(manager.prompts, [])
        self.assertFalse(runtime._active_prompts)
        self.assertFalse(runtime._prompt_operations)

    def test_recovery_of_long_stream_uses_journal_without_reloading_busy_provider(self):
        runtime = self.runtime()
        chat = self.register(runtime)
        runtime._append_event("chat", {"type": "chat.session", "sessionId": "saved", "resumable": True})
        runtime._append_event("chat", {"type": "operation.started", "operationType": "chat.prompt",
                                       "operationId": "op", "content": "question"})
        runtime._append_event("chat", {"type": "operation.delivered", "operationType": "chat.prompt",
                                       "operationId": "extra", "status": "delivered", "content": "also"})
        for _ in range(600):
            runtime._append_event("chat", {"type": "session/update", "update": {
                "sessionUpdate": "agent_message_chunk", "messageId": "answer",
                "content": {"type": "text", "text": "a "}}})
        runtime._append_event("chat", {"type": "operation.done", "operationId": "op",
                                       "operationType": "chat.prompt", "status": "completed"})
        request = {"type": "session.loadRecent", **chat, "sessionId": "saved", "limit": 2, "recoveryOnly": True}
        with patch.object(runtime.agent_manager, "load_recent_session", wraps=runtime.agent_manager.load_recent_session) as load:
            runtime._copilot_activity["chat"] = {"backgroundWork": True}
            self.assertEqual(runtime.websocket_responses(request)[0]["errorCode"], "session_busy")
            runtime._copilot_activity.clear()
            page = runtime.websocket_responses(request)[0]
            self.assertEqual(page["latestEventId"], 604)
            self.assertEqual([m["text"] for m in page["messages"]], ["also", "a " * 600])
            self.assertEqual(page["messages"][-1]["activityId"], "answer")
            older = runtime._history.page("chat", "saved", page["historyId"], page["nextBefore"], 2)
            self.assertEqual(older["messages"][0]["text"], "question")
            load.assert_not_called()
            with runtime.shared.db:
                runtime.shared.db.execute("DELETE FROM events WHERE chat='chat' AND seq=300")
            runtime.websocket_responses(request)
            load.assert_called_once()

    def test_short_journal_retries_reuse_provider_snapshot_until_next_event(self):
        runtime = self.runtime()
        chat = self.register(runtime)
        runtime._append_event("chat", {"type": "chat.session", "sessionId": "saved", "resumable": True})
        for _ in range(3):
            runtime._append_event("chat", {"type": "chat.status", "status": "idle"})
        request = {"type": "session.loadRecent", **chat, "sessionId": "saved", "limit": 1, "recoveryOnly": True}
        updates = [{"type": "session/update", "update": {"sessionUpdate": "tool_call", "toolCallId": str(i),
                    "title": "powershell", "status": "completed"}} for i in range(2000)]
        for text in ("first", "last"):
            updates.append({"type": "session/update", "update": {"sessionUpdate": "agent_message_chunk",
                            "messageId": text, "content": {"type": "text", "text": text}}})
        with patch.object(runtime.agent_manager, "load_recent_session", return_value={"updates": updates}) as load, \
                patch.object(runtime, "_project_tool_history", wraps=runtime._project_tool_history) as project:
            page = runtime.websocket_responses(request)[0]
            self.assertEqual(page["latestEventId"], 4)
            for _ in range(3):
                self.assertEqual(runtime.websocket_responses(request)[0], page)
            load.assert_called_once()
            project.assert_called_once()
            older = runtime._history.page("chat", "saved", page["historyId"], page["nextBefore"], 1)
            self.assertEqual(older["messages"][-1]["text"], "first")
            runtime._append_event("chat", {"type": "chat.status", "status": "idle"})
            load.return_value = {"updates": updates[-1:]}
            self.assertNotEqual(runtime.websocket_responses(request)[0]["historyId"], page["historyId"])
            self.assertEqual(load.call_count, 2)

    def test_automatic_history_recovery_preserves_other_subscribers_and_cursor(self):
        runtime = self.runtime()
        chat = self.register(runtime)
        runtime.shared.bind_session("chat", "saved")
        events = []
        runtime.websocket_responses({"type": "chat.attach", **chat}, emit=events.append)
        attached = events.copy()
        events.clear()
        before = runtime.shared.events("chat")
        request = {"type": "session.loadRecent", **chat, "sessionId": "saved", "recoveryOnly": True}
        for _ in range(2):
            result = runtime.websocket_responses(request)[0]
            self.assertTrue(result["messages"])
            self.assertEqual(result["eventGeneration"], attached[0]["eventGeneration"])
            self.assertEqual(result["latestEventId"], attached[-1]["eventId"])
        stale = runtime.websocket_responses({**request, "sessionId": "old"})[0]
        self.assertEqual(stale["errorCode"], "CONFLICT")
        self.assertEqual(runtime.shared.chat("chat")["sessionId"], "saved")
        self.assertEqual(runtime.shared.events("chat"), before)
        self.assertEqual(events, [])

    def test_history_replacement_resets_shared_cursor_for_all_subscribers(self):
        runtime = self.runtime()
        chat = self.register(runtime)
        events = []
        runtime.websocket_responses({"type": "chat.attach", **chat}, emit=events.append)
        old_generation = runtime.shared.events("chat")["eventGeneration"]
        responses = runtime.websocket_responses({"type": "session.loadRecent", **chat, "sessionId": "replacement"})
        result = next(event for event in responses if event["type"] == "session.loadRecent.result")
        self.assertNotEqual(result["eventGeneration"], old_generation)
        self.assertEqual(runtime.shared.chat("chat")["sessionId"], "replacement")
        self.assertEqual(runtime.shared.events("chat")["eventGeneration"], result["eventGeneration"])
        reset = next(event for event in events if event["type"] == "chat.attached" and event.get("checkpointReset"))
        self.assertEqual(reset["eventGeneration"], result["eventGeneration"])
        self.assertTrue(any(event["type"] == "chat.resyncRequired" for event in events))


if __name__ == "__main__":
    unittest.main()
