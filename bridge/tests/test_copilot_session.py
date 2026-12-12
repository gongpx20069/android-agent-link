from __future__ import annotations

import asyncio
import queue
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, create_autospec, patch

from copilot import CopilotClient, PermissionMode
from copilot.session import CopilotSession

from android_acp_bridge.acp_agent import AcpAgentError, AcpAgentManager
from android_acp_bridge.config import BridgeConfig
from android_acp_bridge.copilot_session import CopilotAgentSession, CopilotEventProjection
from android_acp_bridge.pairing import PairingStore
from android_acp_bridge.runtime import BridgeRuntime
from android_acp_bridge.attachments import ImageInput


def event(kind, **data):
    return {"type": kind, "id": kind + "-id", "data": data}


def wait_until(predicate):
    deadline = time.monotonic() + 3
    while not predicate():
        if time.monotonic() >= deadline:
            raise AssertionError("Expected event was not delivered")
        time.sleep(0.005)


class FakeNative:
    def __init__(self):
        self.session_id = "native-session"
        self.receive = None
        self.sent = threading.Event()
        self.send = create_autospec(CopilotSession, instance=True).send
        self.send.side_effect = self._send
        self.abort = AsyncMock(side_effect=lambda: self.emit("session.idle", aborted=True))
        self.set_model = AsyncMock()
        self.get_events = AsyncMock(return_value=[])
        self.rpc = SimpleNamespace(
            name=SimpleNamespace(
                set=AsyncMock(side_effect=self._set_name),
                get=AsyncMock(return_value=SimpleNamespace(name=None)),
            ),
            model=SimpleNamespace(get_current=AsyncMock(return_value=SimpleNamespace(model_id="preserved-model"))),
            permissions=SimpleNamespace(
                get_mode=AsyncMock(return_value=SimpleNamespace(mode=SimpleNamespace(value="manual"))),
                set_mode=AsyncMock(side_effect=self._set_permission_mode),
            ),
        )

    async def _set_name(self, request):
        self.rpc.name.get.return_value = SimpleNamespace(name=request.name)

    async def _set_permission_mode(self, request):
        self.rpc.permissions.get_mode.return_value = SimpleNamespace(mode=request.mode)
        return SimpleNamespace(success=True, mode=request.mode)

    async def _send(self, prompt, attachments=None, mode=None):
        self.emit("user.message", content=prompt)
        self.emit("assistant.turn_start", turnId="1")
        self.sent.set()
        return "accepted-message"

    def emit(self, kind, **data):
        value = event(kind, **data)
        self.receive(SimpleNamespace(to_dict=lambda: value))


class NativeSessionTests(unittest.TestCase):
    def setUp(self):
        self.native = FakeNative()
        self.client = create_autospec(CopilotClient, instance=True)
        self.client.list_models.return_value = [SimpleNamespace(id="preserved-model", name="Saved model")]
        self.client.list_sessions.return_value = [SimpleNamespace(session_id="native-session")]
        async def open_session(*args, **kwargs):
            self.native.receive = kwargs["events"]["on_event"]
            self.permission = kwargs["permissions"]["on_request"]
            return self.native
        self.client.create_session.side_effect = open_session
        self.client.resume_session.side_effect = open_session
        self.patch_client = patch("copilot.CopilotClient", autospec=True, return_value=self.client)
        self.patch_cli = patch("android_acp_bridge.copilot_session.shutil.which", return_value="copilot")
        self.patch_client.start()
        self.patch_cli.start()
        self.session = CopilotAgentSession.start("copilot-cli", str(Path.cwd()))
        self.session.take_pending_updates()
        self.threads = []

    def tearDown(self):
        self.session.stop()
        for thread in self.threads:
            thread.join(3)
            self.assertFalse(thread.is_alive())
        self.patch_cli.stop()
        self.patch_client.stop()

    def start_prompt(self, callback=None):
        result = {}
        def run():
            try:
                result["updates"] = self.session.prompt("work", callback)
            except AcpAgentError as exc:
                result["error"] = str(exc)
        thread = threading.Thread(target=run)
        self.threads.append(thread)
        thread.start()
        self.assertTrue(self.native.sent.wait(3))
        return thread, result

    def test_native_rename_confirms_provider_name_without_prompt_or_session_replacement(self):
        manager = AcpAgentManager(copilot_transport="sdk")
        manager._set_session("chat", self.session)
        self.assertTrue(manager.rename_session("chat", "copilot-cli", str(Path.cwd()), "native-session", "Phone name"))
        self.assertEqual(self.native.rpc.name.set.await_args.args[0].to_dict(), {"name": "Phone name"})
        self.native.rpc.name.get.assert_awaited_once()
        self.native.send.assert_not_awaited()
        self.client.resume_session.assert_not_awaited()
        with self.assertRaisesRegex(AcpAgentError, "Session changed"):
            manager.rename_session("chat", "copilot-cli", str(Path.cwd()), "different", "Wrong session")
        self.assertEqual(self.native.rpc.name.set.await_count, 1)

    def test_closed_native_session_rename_resumes_without_pending_work_and_closes_client(self):
        manager = AcpAgentManager(copilot_transport="sdk")
        self.assertTrue(manager.rename_session("chat", "copilot-cli", str(Path.cwd()), "native-session", "Restored name"))
        self.assertFalse(self.client.resume_session.await_args.kwargs["continue_pending_work"])
        self.native.send.assert_not_awaited()
        self.native.get_events.assert_not_awaited()
        self.client.stop.assert_awaited_once()
        self.assertEqual(self.native.rpc.name.get.return_value.name, "Restored name")

    def test_native_rename_failures_do_not_publish_alias_success(self):
        manager = AcpAgentManager(copilot_transport="sdk")
        manager._set_session("chat", self.session)
        runtime = BridgeRuntime(BridgeConfig(), PairingStore(), agent_manager=manager)
        self.addCleanup(runtime.shared.close)
        runtime.shared.register({"chatId": "chat", "agentId": "copilot-cli", "workspacePath": str(Path.cwd()),
                                 "sessionId": "native-session", "chatTitle": "Original"})
        def rename(title):
            return runtime.websocket_responses({"type": "control.request", "requestId": "rename",
                                               "action": "chat.rename", "chatId": "chat", "title": title})[0]
        for error in (RuntimeError("Method not found"), RuntimeError("denied")):
            self.native.rpc.name.set.side_effect = error
            result = rename("New name")
            self.assertEqual(result["code"], "PROVIDER_ERROR")
            self.assertEqual(runtime.shared.chat("chat")["chatTitle"], "Original")
        self.native.rpc.name.set.side_effect = None
        self.native.rpc.name.get.return_value = SimpleNamespace(name="Not applied")
        self.assertEqual(rename("Requested")["code"], "PROVIDER_ERROR")
        self.assertEqual(runtime.shared.chat("chat")["chatTitle"], "Original")
        with self.assertRaisesRegex(AcpAgentError, "1-100"):
            manager.rename_session("chat", "copilot-cli", str(Path.cwd()), "native-session", "x" * 101)
        self.native.rpc.name.set.side_effect = self.native._set_name
        confirmed = rename("Confirmed native name")
        self.assertEqual(confirmed["status"], "ok")
        self.assertTrue(confirmed["data"]["providerRenamed"])
        self.assertEqual(confirmed["data"]["chat"]["chatTitle"], "Confirmed native name")
        self.assertEqual(self.native.rpc.name.get.return_value.name, "Confirmed native name")
        self.native.send.assert_not_awaited()

    def test_native_rename_is_blocked_during_foreground_background_and_scheduled_work(self):
        for field, value in (("_active", True), ("_work_pending", True), ("_schedules", {1: True})):
            previous = getattr(self.session, field)
            try:
                setattr(self.session, field, value)
                with self.assertRaises(AcpAgentError):
                    self.session.rename("Busy name")
            finally:
                setattr(self.session, field, previous)
        self.native.rpc.name.set.assert_not_awaited()

    def immediate_runtime(self):
        manager = AcpAgentManager(copilot_transport="sdk")
        manager._set_session("chat", self.session)
        runtime = BridgeRuntime(BridgeConfig(), PairingStore(), agent_manager=manager)
        self.addCleanup(runtime.shared.close)
        emitted = []
        def send(identity, content=None, **extra):
            return runtime.websocket_responses({
                "type": "chat.prompt", "chatId": "chat", "operationId": identity,
                "agentId": "copilot-cli", "workspacePath": str(Path.cwd()),
                "content": content or identity, **extra,
            }, emitted.append)
        send("original")
        wait_until(lambda: self.session._accepting_inputs and self.session._started)
        return runtime, emitted, send

    def test_busy_runtime_delivers_supplements_once_without_completing_or_reowning_task(self):
        runtime, emitted, send = self.immediate_runtime()
        original = runtime._active_prompts["chat"]
        for identity in ("extra-one", "extra-two"):
            send(identity)
            self.assertTrue(runtime._prompt_operations[("chat", identity)].completed.wait(3))
            self.assertEqual(runtime.shared.task("chat", identity)["state"], "delivered")
            self.assertEqual(runtime.shared.task("chat", identity)["parentOperationId"], "original")
        self.assertEqual([call.args[0] for call in self.native.send.await_args_list],
                         ["original", "extra-one", "extra-two"])
        self.assertTrue(all(call.kwargs == {"mode": "immediate"} for call in self.native.send.await_args_list[1:]))
        self.assertIs(runtime._active_prompts["chat"], original)
        self.assertFalse(original.completed.is_set())
        self.assertFalse(any(e["type"] == "operation.done" for e in emitted))
        send("extra-one")
        self.assertEqual(self.native.send.await_count, 3)
        conflict = send("extra-one", "different content")
        self.assertTrue(any(e.get("status") == "failed" for e in conflict))
        self.assertEqual(self.native.send.await_count, 3)
        self.native.emit("assistant.message", messageId="answer", content="Combined response")
        wait_until(lambda: any(e.get("update", {}).get("content", {}).get("text") == "Combined response" for e in emitted))
        answer = next(e for e in emitted if e.get("update", {}).get("content", {}).get("text") == "Combined response")
        self.assertEqual(answer["operationId"], "original")
        self.assertEqual(runtime.shared.task_receipt("chat", "extra-one")["resultText"], "")
        self.native.emit("session.idle")
        self.assertTrue(original.completed.wait(3))
        self.assertEqual(runtime.shared.task("chat", "extra-one")["state"], "delivered")
        self.assertEqual(runtime.shared.chat("chat")["humanRevision"], 3)

    def test_old_idle_cannot_finish_task_before_supplement_echo_and_new_turn(self):
        runtime, emitted, send = self.immediate_runtime()
        attempted, release = threading.Event(), threading.Event()
        async def delayed(prompt, **kwargs):
            self.native.emit("session.idle")
            attempted.set()
            while not release.is_set():
                await asyncio.sleep(0.005)
            return "supplement-id"
        self.native.send.side_effect = delayed
        send("extra")
        self.assertTrue(attempted.wait(3))
        original = runtime._active_prompts["chat"]
        self.native.emit("user.message", content="extra")
        self.native.emit("assistant.idle")
        wait_until(lambda: self.session._user_messages == 2)
        release.set()
        self.assertTrue(runtime._prompt_operations[("chat", "extra")].completed.wait(3))
        self.assertFalse(original.completed.is_set())
        self.assertFalse(any(e["type"] == "operation.background" for e in emitted))
        self.native.emit("assistant.turn_start", turnId="supplement-turn")
        self.native.emit("assistant.idle")
        wait_until(lambda: original.state == "background")
        self.native.emit("session.idle")
        self.assertTrue(original.completed.wait(3))

    def test_immediate_input_preserves_pending_approval_and_original_owner(self):
        runtime, emitted, send = self.immediate_runtime()
        original = runtime._active_prompts["chat"]
        self.native.emit("tool.execution_start", toolCallId="protected", toolName="shell")
        wait_until(lambda: "protected" in self.session._tool_owners)
        requested = SimpleNamespace(to_dict=lambda: {"kind": "shell", "toolCallId": "protected"})
        future = asyncio.run_coroutine_threadsafe(self.permission(requested, {}), self.session._loop)
        wait_until(lambda: runtime.local_approval_count() == 1)
        send("extra")
        self.assertTrue(runtime._prompt_operations[("chat", "extra")].completed.wait(3))
        self.assertEqual(runtime.local_approval_count(), 1)
        self.assertEqual(runtime._chat_status["chat"], "waitingApproval")
        self.assertIs(runtime._active_prompts["chat"], original)
        self.native.abort.assert_not_awaited()
        approval = runtime.local_approvals()[0]
        runtime._resolve_approval(approval["approvalId"], "denied", "chat")
        future.result(3)
        self.native.emit("session.idle")
        self.assertTrue(original.completed.wait(3))

    def test_failed_send_is_unknown_and_never_requeued_or_retried(self):
        runtime, emitted, send = self.immediate_runtime()
        original = runtime._active_prompts["chat"]
        self.native.send.side_effect = RuntimeError("connection lost after write")
        send("extra")
        self.assertTrue(runtime._prompt_operations[("chat", "extra")].completed.wait(3))
        self.assertTrue(original.completed.wait(3))
        self.assertEqual(runtime.shared.task("chat", "extra")["state"], "delivery_unknown")
        self.assertEqual(original.state, "failed")
        self.assertFalse(runtime._prompt_queues["chat"])
        send("extra")
        self.assertEqual(self.native.send.await_count, 2)
        self.assertTrue(any(e["type"] == "operation.delivered" and "Do not resend" in e.get("error", "") for e in emitted))

    def test_fallback_preserves_reserved_input_order_before_later_queued_followup(self):
        runtime, emitted, send = self.immediate_runtime()
        original = runtime._active_prompts["chat"]
        attempted, release = threading.Event(), threading.Event()
        def not_ready(prompt):
            attempted.set()
            self.assertTrue(release.wait(3))
            return None
        with patch.object(self.session, "send_immediate", side_effect=not_ready) as immediate:
            send("extra-one")
            self.assertTrue(attempted.wait(3))
            send("extra-two")
            send("followup", source="mochi")
            removal = runtime._remove_queued_prompt({"chatId": "chat", "operationId": "extra-one"}, None)
            self.assertEqual(removal[0]["status"], "already_started")
            release.set()
            self.assertTrue(original.input_idle.wait(3))
            self.assertEqual(immediate.call_count, 1)
            self.assertEqual([op.content for op in runtime._prompt_queues["chat"]], ["extra-one", "extra-two", "followup"])
        self.native.emit("session.idle")
        self.assertTrue(original.completed.wait(3))
        wait_until(lambda: self.native.send.await_count == 2 and self.session._started)
        self.assertEqual(self.native.send.await_args.args[0], "extra-one\n\nextra-two\n\nfollowup")
        self.native.emit("session.idle")
        self.assertTrue(runtime._prompt_operations[("chat", "followup")].completed.wait(3))

    def test_cancel_during_unacknowledged_input_cannot_leave_foreground_stuck(self):
        runtime, emitted, send = self.immediate_runtime()
        attempted, release = threading.Event(), threading.Event()
        async def delayed(prompt, **kwargs):
            attempted.set()
            while not release.is_set():
                await asyncio.sleep(0.005)
            return "cancelled-input"
        self.native.send.side_effect = delayed
        original = runtime._active_prompts["chat"]
        send("extra")
        self.assertTrue(attempted.wait(3))
        self.session.cancel_prompt()
        release.set()
        self.assertTrue(original.completed.wait(3))
        self.assertEqual(original.state, "cancelled")

    def test_new_prompt_resets_cancelled_unconsumed_input_boundaries(self):
        runtime, emitted, send = self.immediate_runtime()
        original = runtime._active_prompts["chat"]
        self.native.send.side_effect = None
        self.native.send.return_value = "received-not-consumed"
        for identity in ("extra-one", "extra-two"):
            send(identity)
            self.assertTrue(runtime._prompt_operations[("chat", identity)].completed.wait(3))
        self.session.cancel_prompt()
        self.assertTrue(original.completed.wait(3))
        self.native.send.side_effect = self.native._send
        send("next")
        wait_until(lambda: self.native.send.await_count == 4 and self.session._started)
        self.native.emit("session.idle")
        self.assertTrue(runtime._prompt_operations[("chat", "next")].completed.wait(3))

    def test_delivery_callback_failure_cannot_become_successful_foreground_yield(self):
        runtime, emitted, send = self.immediate_runtime()
        original = runtime._active_prompts["chat"]
        publish = runtime._publish_prompt_event
        def fail_delivery(operation, value):
            if value["type"] == "operation.delivered":
                raise RuntimeError("receipt publication failed")
            publish(operation, value)
        with patch.object(runtime, "_publish_prompt_event", side_effect=fail_delivery):
            send("extra")
            self.assertTrue(original.input_idle.wait(3))
            self.assertTrue(runtime._prompt_operations[("chat", "extra")].completed.is_set())
            self.native.emit("assistant.idle")
            self.assertTrue(original.completed.wait(3))
        self.assertEqual(original.state, "failed")
        self.assertFalse(runtime._prompt_queues["chat"])
        send("extra")
        self.assertEqual(self.native.send.await_count, 2)

    def test_vision_model_receives_native_blob_attachment(self):
        self.client.list_models.return_value[0].capabilities = SimpleNamespace(
            supports=SimpleNamespace(vision=True),
            limits=SimpleNamespace(vision=SimpleNamespace(
                max_prompt_image_size=1024, supported_media_types=["image/png"], max_prompt_images=1)),
        )
        image = ImageInput(b"synthetic-image", "image/png")
        result = {}
        def run():
            result["updates"] = self.session.prompt("describe", image=image)
        thread = threading.Thread(target=run)
        self.threads.append(thread)
        thread.start()
        self.assertTrue(self.native.sent.wait(3))
        self.native.emit("session.idle")
        thread.join(3)
        self.assertIn("updates", result)
        self.native.send.assert_awaited_once_with("describe", attachments=[image.copilot_blob()])

    def test_unknown_model_and_model_image_limits_reject_before_native_send(self):
        image = ImageInput(b"synthetic-image", "image/png")
        with self.assertRaisesRegex(AcpAgentError, "vision"):
            self.session.prompt("describe", image=image)
        for vision in [
            SimpleNamespace(max_prompt_image_size=1, supported_media_types=["image/png"], max_prompt_images=1),
            SimpleNamespace(max_prompt_image_size=1024, supported_media_types=["image/jpeg"], max_prompt_images=1),
            SimpleNamespace(max_prompt_image_size=1024, supported_media_types=["image/png"], max_prompt_images=0),
        ]:
            self.client.list_models.return_value[0].capabilities = SimpleNamespace(
                supports=SimpleNamespace(vision=True), limits=SimpleNamespace(vision=vision))
            with self.assertRaises(AcpAgentError):
                self.session.prompt("describe", image=image)
        self.native.send.assert_not_awaited()

    def test_reply_and_tool_launch_completion_do_not_end_background_work(self):
        delivered = []
        thread, result = self.start_prompt(delivered.append)
        self.native.emit("subagent.started", toolCallId="launch", agentDisplayName="Worker")
        self.native.emit("tool.execution_complete", toolCallId="launch", success=True, result={"content": "Started"})
        self.native.emit("assistant.message", messageId="main", content="Waiting for workers.", phase="final_answer")
        self.native.emit("assistant.turn_end", turnId="1")
        self.native.emit("tool.execution_start", toolCallId="late", toolName="read", arguments={"path": "file"})
        self.native.emit("tool.execution_partial_result", toolCallId="late", partialOutput="late output")
        wait_until(lambda: any(u.get("update", {}).get("rawOutput") == "late output" for u in delivered))
        self.assertTrue(thread.is_alive())
        self.assertNotIn("updates", result)
        self.native.emit("tool.execution_complete", toolCallId="late", success=True, result={"content": "done"})
        self.native.emit("subagent.completed", toolCallId="launch", agentDisplayName="Worker")
        self.native.emit("assistant.message", messageId="final", content="Finished.")
        self.native.emit("session.idle")
        thread.join(3)
        self.assertFalse(thread.is_alive())
        self.assertEqual(result["updates"], [])
        self.assertEqual([u for u in delivered if u["type"] == "session/update"][-1]["update"]["content"]["text"], "Finished.")

    def test_multiple_workers_and_autopilot_idle_do_not_end_prompt(self):
        delivered = []
        thread, result = self.start_prompt(delivered.append)
        for identity in ("a", "b"):
            self.native.emit("subagent.started", toolCallId=identity, agentDisplayName=identity)
        self.native.emit("subagent.completed", toolCallId="a", agentDisplayName="a")
        self.native.emit("session.idle", mode="autopilot")
        self.native.emit("assistant.message", messageId="still", content="Worker b is running")
        wait_until(lambda: any(u.get("update", {}).get("messageId") == "still" for u in delivered))
        self.assertTrue(thread.is_alive())
        self.native.emit("subagent.completed", toolCallId="b", agentDisplayName="b")
        self.native.emit("session.idle", mode="interactive")
        thread.join(3)
        self.assertIn("updates", result)

    def test_child_idle_and_error_cannot_finish_parent(self):
        delivered = []
        thread, result = self.start_prompt(delivered.append)
        for kind in ("session.idle", "session.error", "session.shutdown"):
            self.session._receive(SimpleNamespace(
                to_dict=lambda kind=kind: {**event(kind, message="child failed"), "agentId": "child"}))
        self.native.emit("assistant.message", messageId="parent", content="Parent still running")
        wait_until(lambda: bool(delivered))
        self.assertTrue(thread.is_alive())
        self.assertNotIn("error", result)
        self.native.emit("session.idle")

    def test_subscription_survives_prompt_completion(self):
        delivered = []
        thread, _ = self.start_prompt(delivered.append)
        self.native.emit("session.idle")
        thread.join(3)
        self.native.emit("tool.execution_complete", toolCallId="post-idle", success=True, result={"content": "late"})
        wait_until(lambda: any(u.get("update", {}).get("toolCallId") == "post-idle" for u in delivered))

    def test_previous_idle_is_not_completion_of_next_prompt(self):
        self.native.emit("session.idle")
        delivered = []
        thread, result = self.start_prompt(delivered.append)
        self.native.emit("assistant.message", messageId="new", content="new turn")
        wait_until(lambda: bool(delivered))
        self.assertTrue(thread.is_alive())
        self.assertNotIn("updates", result)
        self.native.emit("session.idle")

    def test_output_delivery_finishes_before_prompt_waiter(self):
        entered, release = threading.Event(), threading.Event()
        def deliver(update):
            entered.set()
            release.wait(3)
        thread, result = self.start_prompt(deliver)
        self.native.emit("assistant.message", messageId="slow", content="persist me")
        self.assertTrue(entered.wait(3))
        self.native.emit("session.idle")
        self.assertTrue(thread.is_alive())
        self.assertNotIn("updates", result)
        release.set()
        thread.join(3)
        self.assertIn("updates", result)

    def test_background_permission_does_not_block_reader(self):
        requested, approve = threading.Event(), threading.Event()
        delivered = []
        def permission(message):
            requested.set()
            approve.wait(3)
            return "allow-once"
        self.session.permission_callback = permission
        thread, result = self.start_prompt(delivered.append)
        request = SimpleNamespace(to_dict=lambda: {"kind": "shell", "toolCallId": "permission", "fullCommandText": "tests"})
        decision = asyncio.run_coroutine_threadsafe(self.permission(request, {}), self.session._loop)
        self.assertTrue(requested.wait(3))
        self.native.emit("assistant.message", messageId="while-pending", content="Other worker progress")
        wait_until(lambda: any(u.get("update", {}).get("messageId") == "while-pending" for u in delivered))
        self.assertTrue(thread.is_alive())
        approve.set()
        self.assertEqual(decision.result(3).kind, "approve-once")
        self.native.emit("session.idle")
        thread.join(3)
        self.assertIn("updates", result)

    def test_pending_human_approval_does_not_own_a_non_daemon_executor(self):
        requested, release = threading.Event(), threading.Event()
        workers = []
        def permission(message):
            workers.append(threading.current_thread())
            requested.set()
            release.wait(3)
            return "reject-once"
        self.session.permission_callback = permission
        decision = asyncio.run_coroutine_threadsafe(
            self.permission(SimpleNamespace(to_dict=lambda: {"kind": "shell"}), {}),
            self.session._loop)
        try:
            self.assertTrue(requested.wait(3))
            self.assertTrue(workers[0].daemon)
            decision.cancel()
            self.session._run(asyncio.sleep(0))
            self.session.stop()
            self.assertFalse(self.session._loop_thread.is_alive())
        finally:
            release.set()
            for worker in workers:
                worker.join(3)

    def test_cancel_is_not_success(self):
        thread, result = self.start_prompt()
        self.session.cancel_prompt()
        thread.join(3)
        self.assertEqual(result["updates"][-1]["update"]["sessionUpdate"], "agentlink_prompt_cancelled")
        self.native.abort.assert_awaited_once()

    def test_rejected_cancellation_is_not_reported_as_cancelled(self):
        thread, result = self.start_prompt()
        self.native.abort.side_effect = RuntimeError("abort rejected")
        with self.assertRaisesRegex(AcpAgentError, "abort rejected"):
            self.session.cancel_prompt()
        self.native.emit("session.idle")
        thread.join(3)
        self.assertEqual(result["updates"], [])

    def test_unsolicited_abort_is_not_success(self):
        thread, result = self.start_prompt()
        self.native.emit("session.idle", aborted=True)
        thread.join(3)
        self.assertEqual(result["updates"][-1]["update"]["sessionUpdate"], "agentlink_prompt_cancelled")

    def test_unexpected_shutdown_fails_waiter(self):
        thread, result = self.start_prompt()
        self.native.emit("session.shutdown")
        thread.join(3)
        self.assertIn("shut down", result["error"])

    def test_session_error_is_not_success_and_prevents_resend(self):
        thread, result = self.start_prompt()
        self.native.emit("session.error", errorType="fatal", message="failed")
        thread.join(3)
        self.assertIn("failed", result["error"])
        with self.assertRaises(AcpAgentError):
            self.session.prompt("must not run")
        self.assertEqual(self.native.send.await_count, 1)

    def test_transport_loss_fails_without_idle(self):
        self.session.HEARTBEAT_SECONDS = 0.01
        self.client.ping.side_effect = OSError("process exited")
        thread, result = self.start_prompt()
        thread.join(3)
        self.assertIn("process exited", result["error"])

    def test_delivery_error_is_visible(self):
        def failed(update):
            raise OSError("persistence unavailable")
        thread, result = self.start_prompt(failed)
        self.native.emit("assistant.message", messageId="failed", content="text")
        thread.join(3)
        self.assertIn("delivery failed", result["error"])

    def test_queue_overflow_fails_instead_of_silently_losing_events(self):
        thread, result = self.start_prompt()
        with patch.object(self.session._events, "put_nowait", side_effect=queue.Full):
            self.native.emit("assistant.message", messageId="lost", content="text")
        thread.join(3)
        self.assertIn("queue overflow", result["error"])
        with self.assertRaises(AcpAgentError):
            self.session.prompt("must not run")

    def test_queued_failure_is_checked_before_sending(self):
        self.native.emit("session.error", message="failed before send")
        with self.assertRaisesRegex(AcpAgentError, "failed before send"):
            self.session.prompt("must not run")
        self.native.send.assert_not_awaited()

    def test_resume_keeps_model_and_does_not_restart_pending_work(self):
        self.session.stop()
        self.session = CopilotAgentSession.load_for_continue("copilot-cli", str(Path.cwd()), "native-session", True)
        kwargs = self.client.resume_session.call_args.kwargs
        self.assertNotIn("model", kwargs)
        self.assertFalse(kwargs["continue_pending_work"])
        self.assertEqual(self.session.config_option_updates()[0]["update"]["configOptions"][0]["currentValue"], "preserved-model")

    def test_create_and_resume_keep_v2_events_and_approval_callback(self):
        created = self.client.create_session.call_args.kwargs
        self.assertEqual(created["working_directory"], str(Path.cwd()))
        self.assertEqual(created["events"], {
            "streaming": True, "include_sub_agent_streaming_events": True, "on_event": self.session._receive})
        self.assertEqual(created["permissions"], {"on_request": self.session._permission})
        self.session.stop()
        self.session = CopilotAgentSession.load_for_continue("copilot-cli", str(Path.cwd()), "native-session", True)
        resumed = self.client.resume_session.call_args.kwargs
        self.assertEqual(resumed["events"]["on_event"], self.session._receive)
        self.assertEqual(resumed["permissions"], {"on_request": self.session._permission})
        self.assertNotIn("model", resumed)
        self.assertFalse(resumed["continue_pending_work"])

    def test_missing_approval_channel_rejects_with_public_sdk_type(self):
        from copilot.rpc import PermissionDecisionReject

        request = SimpleNamespace(to_dict=lambda: {"kind": "shell"})
        decision = self.session._run(self.permission(request, {}))
        self.assertIsInstance(decision, PermissionDecisionReject)
        self.assertEqual(decision.to_dict()["kind"], "reject")

    def test_same_live_history_does_not_replace_process(self):
        manager = AcpAgentManager(copilot_transport="sdk")
        manager._set_session("chat", self.session)
        self.native.get_events.return_value = [
            SimpleNamespace(to_dict=lambda: event("assistant.message", messageId="history", content="saved"))]
        page = manager.load_recent_session("chat", "copilot-cli", str(Path.cwd()), "native-session", 5)
        self.assertEqual(page["updates"][0]["update"]["content"]["text"], "saved")
        self.assertEqual(self.client.resume_session.await_count, 0)
        self.client.stop.assert_not_awaited()

    def test_second_chat_cannot_resume_an_owned_session(self):
        manager = AcpAgentManager(copilot_transport="sdk")
        manager._set_session("owner", self.session)
        with self.assertRaisesRegex(AcpAgentError, "another chat"):
            manager.load_recent_session("other", "copilot-cli", str(Path.cwd()), "native-session", 5)
        with self.assertRaisesRegex(AcpAgentError, "another chat"):
            manager.restore_session("other", "copilot-cli", str(Path.cwd()), "native-session", True, lambda binding: None)
        self.client.resume_session.assert_not_awaited()
        self.client.stop.assert_not_awaited()

    def test_inflight_resume_reserves_session_across_chats(self):
        manager = AcpAgentManager(copilot_transport="sdk")
        with manager._claim_session("owner", "copilot-cli", "native-session"):
            with self.assertRaisesRegex(AcpAgentError, "another chat"):
                manager.restore_session("other", "copilot-cli", str(Path.cwd()), "native-session", True, lambda binding: None)
        self.assertEqual(manager._session_claims, {})
        self.client.resume_session.assert_not_awaited()

    def test_native_listing_preserves_workspace_filter(self):
        self.client.list_sessions.return_value = []
        self.assertEqual(self.session.list_sessions(str(Path.cwd())), [])
        self.assertEqual(self.client.list_sessions.call_args.args[0].working_directory, str(Path.cwd()))
        self.session.list_sessions("")
        self.client.list_sessions.assert_awaited_with(None)

    def test_native_listing_projects_actual_sdk_metadata_through_runtime(self):
        from copilot.client import SessionMetadata

        timestamp = "2026-09-20T06:00:00+00:00"
        self.client.list_sessions.return_value = [
            SessionMetadata.from_dict({
                "sessionId": "local", "summary": "Existing work",
                "startTime": timestamp, "modifiedTime": timestamp, "isRemote": False,
                "context": {"cwd": str(Path.cwd()), "branch": "main"},
            }),
            SessionMetadata.from_dict({
                "sessionId": "without-context",
                "startTime": timestamp, "modifiedTime": timestamp, "isRemote": False,
            }),
            SessionMetadata.from_dict({
                "sessionId": "remote",
                "startTime": timestamp, "modifiedTime": timestamp, "isRemote": True,
                "context": {"cwd": "/remote/workspace"},
            }),
        ]
        runtime = BridgeRuntime(BridgeConfig(), PairingStore(), agent_manager=AcpAgentManager(copilot_transport="sdk"))
        self.addCleanup(runtime.shared.close)
        with patch.object(CopilotAgentSession, "start_without_session", return_value=self.session):
            responses = runtime.websocket_responses({
                "type": "session.list", "agentId": "copilot-cli", "workspacePath": str(Path.cwd()),
            })
        self.assertEqual(responses, [
            {"type": "session.list.result", "sessions": [
                {"sessionId": "local", "title": "Existing work", "cwd": str(Path.cwd()), "updatedAt": timestamp,
                 "historyReplaySupported": True},
                {"sessionId": "without-context", "title": None, "cwd": None, "updatedAt": timestamp,
                 "historyReplaySupported": True},
            ]},
            {"type": "bridge.done"},
        ])
        self.client.stop.assert_awaited_once()

    def test_permission_change_rejection_is_not_success(self):
        self.native.rpc.permissions.set_mode.side_effect = None
        self.native.rpc.permissions.set_mode.return_value = SimpleNamespace(success=False, mode=PermissionMode.MANUAL)
        with self.assertRaisesRegex(AcpAgentError, "did not accept"):
            self.session.set_config_option("allow_all", "true")

    def test_permission_change_mode_mismatch_is_not_success(self):
        self.native.rpc.permissions.set_mode.side_effect = None
        self.native.rpc.permissions.set_mode.return_value = SimpleNamespace(success=True, mode=PermissionMode.MANUAL)
        with self.assertRaisesRegex(AcpAgentError, "did not accept"):
            self.session.set_config_option("allow_all", "true")

    def test_permission_change_sets_authoritative_mode_and_refreshes_selection(self):
        from copilot.rpc import PermissionsSetModeRequest

        for value, mode in [("true", "allow-all"), ("false", "manual")]:
            with self.subTest(value=value):
                updates = self.session.set_config_option("allow_all", value)
                request = self.native.rpc.permissions.set_mode.call_args.args[0]
                self.assertIsInstance(request, PermissionsSetModeRequest)
                self.assertEqual(request.to_dict(), {"mode": mode})
                option = next(option for option in updates[0]["update"]["configOptions"] if option["id"] == "allow_all")
                self.assertEqual(option["currentValue"], value)

    def test_config_refresh_reads_current_native_selection(self):
        self.native.rpc.model.get_current.return_value = SimpleNamespace(model_id="changed")
        updates = self.session.refresh_config_options()
        self.assertEqual(updates[0]["update"]["configOptions"][0]["currentValue"], "changed")

    def test_runtime_keeps_queue_and_history_guard_until_native_idle(self):
        manager = AcpAgentManager(copilot_transport="sdk")
        manager._set_session("chat", self.session)
        runtime = BridgeRuntime(BridgeConfig(), PairingStore(), agent_manager=manager)
        emitted = []
        def send(identity):
            runtime.websocket_responses(
                {"type": "chat.prompt", "chatId": "chat", "operationId": identity, "agentId": "copilot-cli",
                 "workspacePath": str(Path.cwd()), "content": identity, "source": "mochi"}, emit=emitted.append)
        send("first")
        self.assertTrue(self.native.sent.wait(3))
        self.native.emit("assistant.message", messageId="waiting", content="Waiting.", phase="final_answer")
        self.native.emit("assistant.turn_end", turnId="1")
        send("second")
        self.native.emit("tool.execution_complete", toolCallId="late", success=True, result={"content": "background"})
        wait_until(lambda: any(e.get("update", {}).get("toolCallId") == "late" for e in emitted))
        self.assertEqual(runtime._chat_status["chat"], "busy")
        self.assertEqual(self.native.send.await_count, 1)
        self.assertFalse(any(e["type"] == "operation.done" for e in emitted))
        history = runtime.websocket_responses(
            {"type": "session.loadRecent", "chatId": "chat", "agentId": "copilot-cli",
             "workspacePath": str(Path.cwd()), "sessionId": "native-session"})
        self.assertEqual(history[0]["errorCode"], "session_busy")
        self.native.emit("session.idle")
        wait_until(lambda: self.native.send.await_count == 2)
        self.assertEqual(runtime._chat_status["chat"], "busy")
        self.native.emit("session.idle")
        wait_until(lambda: runtime._chat_status["chat"] == "idle")
        completed = [e for e in emitted if e["type"] == "operation.done"]
        self.assertEqual([e["operationId"] for e in completed], ["first", "second"])
        late = next(e for e in emitted if e.get("update", {}).get("toolCallId") == "late")
        self.assertEqual(late["operationId"], "first")
        runtime.shared.close()

    def test_runtime_failure_stays_failed_not_successful_idle(self):
        manager = AcpAgentManager(copilot_transport="sdk")
        manager._set_session("chat", self.session)
        runtime = BridgeRuntime(BridgeConfig(), PairingStore(), agent_manager=manager)
        emitted = []
        runtime.websocket_responses(
            {"type": "chat.prompt", "chatId": "chat", "operationId": "failure",
             "agentId": "copilot-cli", "workspacePath": str(Path.cwd()), "content": "work"},
            emit=emitted.append)
        self.assertTrue(self.native.sent.wait(3))
        self.native.emit("session.error", errorType="fatal", message="connection lost")
        wait_until(lambda: runtime._chat_status["chat"] == "failed")
        self.assertEqual(next(e["status"] for e in emitted if e["type"] == "operation.done"), "failed")
        runtime.shared.close()

    def background_runtime(self):
        manager = AcpAgentManager(copilot_transport="sdk")
        manager._set_session("chat", self.session)
        runtime = BridgeRuntime(BridgeConfig(), PairingStore(), agent_manager=manager)
        self.addCleanup(runtime.shared.close)
        emitted = []
        def send(identity):
            runtime.websocket_responses({
                "type": "chat.prompt", "chatId": "chat", "operationId": identity,
                "agentId": "copilot-cli", "workspacePath": str(Path.cwd()), "content": identity,
            }, emit=emitted.append)
        return runtime, emitted, send

    def test_foreground_yield_sends_next_prompt_without_completing_background(self):
        runtime, emitted, send = self.background_runtime()
        send("first")
        self.assertTrue(self.native.sent.wait(3))
        self.native.emit("tool.execution_start", toolCallId="old-tool", toolName="shell")
        self.native.emit("assistant.message", messageId="answer-1", content="First answer")
        self.native.emit("assistant.idle")
        first = runtime._prompt_operations[("chat", "first")]
        wait_until(lambda: first.state == "background")
        send("second")
        wait_until(lambda: self.native.send.await_count == 2 and self.session._started)
        self.assertEqual(first.state, "background")
        self.assertFalse(first.completed.is_set())
        self.assertFalse(any(e["type"] == "operation.done" for e in emitted))
        self.native.emit("tool.execution_partial_result", toolCallId="old-tool", partialOutput="late")
        self.native.emit("assistant.message", messageId="answer-2", content="Second answer")
        wait_until(lambda: any(e.get("update", {}).get("toolCallId") == "old-tool"
                              and e["update"].get("detailVersion", 0) >= 2 for e in emitted))
        late = next(e for e in emitted if e.get("update", {}).get("toolCallId") == "old-tool"
                    and e["update"].get("detailVersion", 0) >= 2)
        self.assertNotIn("rawOutput", late["update"])
        self.assertIn('"rawOutput": "late"', runtime.tool_details.page("chat", late["update"]["detailRef"])["text"])
        self.assertEqual(late["operationId"], "first")
        self.native.emit("assistant.idle")
        wait_until(lambda: runtime._chat_status["chat"] == "idle")
        second = runtime._prompt_operations[("chat", "second")]
        self.assertEqual(second.state, "background")
        self.assertEqual(runtime.shared.task_receipt("chat", "first")["resultText"], "First answer")
        self.assertEqual(runtime.shared.task_receipt("chat", "second")["resultText"], "Second answer")
        replay = runtime.websocket_responses({"type": "chat.attach", "chatId": "chat"})
        snapshot = next(e for e in reversed(replay) if e["type"] == "chat.status")
        self.assertEqual(snapshot["status"], "idle")
        self.assertTrue(snapshot["backgroundWork"])
        with self.assertRaisesRegex(AcpAgentError, "background"):
            self.session.ensure_replaceable()
        self.native.emit("session.idle")
        self.assertTrue(first.completed.wait(3))
        self.assertTrue(second.completed.wait(3))
        self.assertEqual([e["operationId"] for e in emitted if e["type"] == "operation.done"], ["first", "second"])

    def test_history_recovery_waits_for_background_and_schedules_without_resetting_journal(self):
        runtime, emitted, send = self.background_runtime()
        send("first")
        self.assertTrue(self.native.sent.wait(3))
        self.native.emit("session.schedule_created", id=7, at="later")
        self.native.emit("assistant.idle")
        wait_until(lambda: runtime._chat_status.get("chat") == "idle")
        request = {"type": "session.loadRecent", "chatId": "chat", "agentId": "copilot-cli",
                   "workspacePath": str(Path.cwd()), "sessionId": "native-session"}
        generation = runtime.shared.chat("chat")["eventGeneration"]
        response = runtime.websocket_responses(request)[0]
        self.assertEqual(response["errorCode"], "session_busy")
        self.assertEqual(runtime.shared.chat("chat")["eventGeneration"], generation)
        self.native.get_events.assert_not_awaited()

        self.native.emit("session.idle")
        wait_until(lambda: not runtime._copilot_activity["chat"]["backgroundWork"])
        self.assertEqual(runtime._copilot_activity["chat"]["scheduledTasks"], 1)
        response = runtime.websocket_responses(request)[0]
        self.assertEqual(response["errorCode"], "session_busy")
        self.assertEqual(runtime.shared.chat("chat")["eventGeneration"], generation)
        self.native.get_events.assert_not_awaited()

        self.native.emit("session.schedule_cancelled", id=7)
        wait_until(lambda: runtime._copilot_activity["chat"]["scheduledTasks"] == 0)
        response = runtime.websocket_responses(request)[0]
        self.assertNotIn("error", response)
        self.native.get_events.assert_awaited_once()

    def test_scheduled_wakeup_is_session_scoped_and_cannot_finish_queued_user(self):
        runtime, emitted, send = self.background_runtime()
        send("schedule")
        self.assertTrue(self.native.sent.wait(3))
        self.native.emit("session.schedule_created", id=7, at="later")
        self.native.emit("assistant.idle")
        wait_until(lambda: runtime._chat_status["chat"] == "idle")
        self.native.emit("user.message", content="scheduled", source="schedule-7")
        self.native.emit("assistant.turn_start", turnId="scheduled")
        self.native.emit("assistant.message", messageId="scheduled-answer", content="Automatic output")
        wait_until(lambda: any(e.get("sessionScoped") for e in emitted))
        scheduled = next(e for e in emitted if e.get("update", {}).get("messageId") == "scheduled-answer")
        self.assertNotIn("operationId", scheduled)
        self.assertEqual(runtime.shared.task_receipt("chat", "schedule")["resultText"], "")
        self.assertEqual(runtime._copilot_activity["chat"]["scheduledTasks"], 0)
        accepted = threading.Event()
        async def enqueue(prompt, attachments=None):
            accepted.set()
            return "queued-user"
        self.native.send.side_effect = enqueue
        send("next")
        self.assertTrue(accepted.wait(3))
        self.native.emit("user.message", content="next", source="user", messageId="queued-user", interactionId="human")
        self.native.emit("assistant.message", messageId="scheduled-late", content="Still automatic")
        self.native.emit("assistant.idle")
        self.native.emit("session.idle")
        wait_until(lambda: runtime._prompt_operations[("chat", "schedule")].completed.is_set())
        self.assertEqual(runtime._prompt_operations[("chat", "next")].state, "running")
        late = next(e for e in emitted if e.get("update", {}).get("messageId") == "scheduled-late")
        self.assertNotIn("operationId", late)
        self.native.emit("assistant.turn_start", turnId="next", interactionId="human")
        self.native.emit("assistant.idle")
        wait_until(lambda: runtime._prompt_operations[("chat", "next")].state == "background")
        self.native.emit("session.idle")
        self.assertTrue(runtime._prompt_operations[("chat", "next")].completed.wait(3))

    def test_background_failure_is_not_reported_as_completion(self):
        runtime, emitted, send = self.background_runtime()
        send("first")
        self.assertTrue(self.native.sent.wait(3))
        self.native.emit("assistant.idle")
        wait_until(lambda: runtime._chat_status["chat"] == "idle")
        self.native.emit("session.error", message="background connection lost")
        operation = runtime._prompt_operations[("chat", "first")]
        self.assertTrue(operation.completed.wait(3))
        self.assertEqual(operation.state, "failed")
        wait_until(lambda: runtime._chat_status["chat"] == "failed")
        self.assertFalse(any(e.get("status") == "completed" for e in emitted))

    def test_failure_between_foreground_return_and_queue_release_stays_failed(self):
        runtime, emitted, send = self.background_runtime()
        returned, release = threading.Event(), threading.Event()
        prompt = self.session.prompt
        def delayed_return(*args, **kwargs):
            updates = prompt(*args, **kwargs)
            returned.set()
            self.assertTrue(release.wait(3))
            return updates
        with patch.object(self.session, "prompt", side_effect=delayed_return):
            try:
                send("first")
                self.assertTrue(self.native.sent.wait(3))
                self.native.emit("assistant.idle")
                self.assertTrue(returned.wait(3))
                self.native.emit("session.error", message="connection lost during handoff")
                operation = runtime._prompt_operations[("chat", "first")]
                wait_until(lambda: operation.background_result == "failed")
            finally:
                release.set()
            self.assertTrue(operation.completed.wait(3))
        self.assertEqual(operation.state, "failed")
        self.assertFalse(any(e.get("status") == "completed" for e in emitted))

    def test_background_delivery_failure_cannot_later_become_successful_idle(self):
        runtime, emitted, send = self.background_runtime()
        send("first")
        self.assertTrue(self.native.sent.wait(3))
        self.native.emit("assistant.idle")
        wait_until(lambda: runtime._chat_status["chat"] == "idle")
        self.native.emit("tool.execution_complete", toolCallId="malformed")
        operation = runtime._prompt_operations[("chat", "first")]
        self.assertTrue(operation.completed.wait(3))
        self.native.emit("session.idle")
        wait_until(lambda: self.session._events.empty())
        self.assertEqual(operation.state, "failed")
        self.assertEqual([e["status"] for e in emitted if e["type"] == "operation.done"], ["failed"])

    def test_autopilot_and_child_assistant_idle_do_not_yield(self):
        thread, result = self.start_prompt()
        self.native.emit("session.mode_changed", newMode="autopilot")
        self.native.emit("assistant.idle")
        self.native.emit("session.mode_changed", newMode="interactive")
        self.native.emit("assistant.idle", parentToolCallId="child")
        self.native.emit("assistant.message", messageId="barrier", content="working")
        wait_until(lambda: not self.session._events.qsize())
        self.assertTrue(thread.is_alive())
        self.native.emit("assistant.idle")
        thread.join(3)
        self.assertTrue(any(e["type"] == "copilot.foreground_idle" for e in result["updates"]))

    def test_background_approval_does_not_change_foreground_status(self):
        runtime, emitted, send = self.background_runtime()
        send("first")
        self.assertTrue(self.native.sent.wait(3))
        self.native.emit("tool.execution_start", toolCallId="old-tool", toolName="shell")
        self.native.emit("assistant.idle")
        wait_until(lambda: runtime._chat_status["chat"] == "idle")
        requested = SimpleNamespace(to_dict=lambda: {"kind": "shell", "toolCallId": "old-tool"})
        future = asyncio.run_coroutine_threadsafe(self.permission(requested, {}), self.session._loop)
        wait_until(lambda: runtime.local_approval_count() == 1)
        self.assertEqual(runtime._chat_status["chat"], "idle")
        send("second")
        wait_until(lambda: self.native.send.await_count == 2)
        approval = runtime.local_approvals()[0]
        runtime._resolve_approval(approval["approvalId"], "denied", "chat")
        future.result(3)
        self.assertEqual(runtime._chat_status["chat"], "busy")
        self.native.emit("session.idle")
        self.assertTrue(runtime._prompt_operations[("chat", "second")].completed.wait(3))

    def test_runtime_persists_post_completion_updates_for_reconnect(self):
        manager = AcpAgentManager(copilot_transport="sdk")
        manager._set_session("chat", self.session)
        runtime = BridgeRuntime(BridgeConfig(), PairingStore(), agent_manager=manager)
        self.addCleanup(runtime.shared.close)
        emitted = []
        runtime.websocket_responses(
            {"type": "chat.prompt", "chatId": "chat", "operationId": "finished",
             "agentId": "copilot-cli", "workspacePath": str(Path.cwd()), "content": "work"},
            emit=emitted.append)
        self.assertTrue(self.native.sent.wait(3))
        self.native.emit("session.idle")
        operation = runtime._prompt_operations[("chat", "finished")]
        self.assertTrue(operation.completed.wait(3))
        response_count = len(operation.responses)
        self.native.emit("tool.execution_complete", toolCallId="after-done", success=True)
        wait_until(lambda: any(
            e.get("update", {}).get("toolCallId") == "after-done" for e in runtime._event_logs["chat"]))
        replay = runtime.websocket_responses({"type": "chat.attach", "chatId": "chat", "lastEventId": 0})
        late = next(e for e in replay if e.get("update", {}).get("toolCallId") == "after-done")
        self.assertEqual(late["operationId"], "finished")
        self.assertEqual(len(operation.responses), response_count)

    def test_late_approval_resolution_does_not_revive_finished_operation(self):
        runtime = BridgeRuntime(BridgeConfig(), PairingStore(), agent_manager=SimpleNamespace())
        runtime._chat_status["chat"] = "idle"
        emitted = []
        def emit(value):
            emitted.append(value)
            if value["type"] == "approval.requested":
                runtime._resolve_approval(value["approvalId"], "denied", "chat")
        runtime._request_permission("chat", {
            "params": {"toolCall": {"title": "Late permission", "kind": "execute"},
                       "options": [{"optionId": "deny", "kind": "reject_once"}]}}, emit)
        self.assertEqual(emitted[-1]["status"], "idle")
        runtime.shared.close()


class ProjectionTests(unittest.TestCase):
    def test_final_message_does_not_duplicate_deltas(self):
        projection = CopilotEventProjection()
        results = []
        for e in [event("assistant.message_delta", messageId="m", deltaContent="hel"),
                  event("assistant.message_delta", messageId="m", deltaContent="lo"),
                  event("assistant.message", messageId="m", content="hello!")]:
            results.extend(projection.updates(e))
        self.assertEqual("".join(r["update"]["content"]["text"] for r in results), "hello!")

    def test_child_reply_cannot_be_parent_completion_preview(self):
        result = CopilotEventProjection().updates(event(
            "assistant.message", messageId="child", content="Child done", parentToolCallId="launch"))
        self.assertEqual(result[0]["update"]["sessionUpdate"], "agent_thought_chunk")

    def test_top_level_agent_id_also_marks_child_reply(self):
        result = CopilotEventProjection().updates({
            **event("assistant.message", messageId="child", content="Child done"), "agentId": "worker"})
        self.assertEqual(result[0]["update"]["sessionUpdate"], "agent_thought_chunk")

    def test_history_ignores_deltas_and_replays_final_once(self):
        projection = CopilotEventProjection()
        self.assertEqual(projection.updates(
            event("assistant.message_delta", messageId="m", deltaContent="text"), history=True), [])
        result = projection.updates(event("assistant.message", messageId="m", content="text"), history=True)
        self.assertEqual(result[0]["update"]["content"]["text"], "text")

    def test_partial_output_preserves_earlier_chunks(self):
        projection = CopilotEventProjection()
        projection.updates(event("tool.execution_partial_result", toolCallId="t", partialOutput="one"))
        last = projection.updates(event("tool.execution_partial_result", toolCallId="t", partialOutput="two"))
        self.assertEqual(last[0]["update"]["rawOutput"], "onetwo")

    def test_background_lifecycle_is_separate_from_launch_tool(self):
        projection = CopilotEventProjection()
        launch = projection.updates(event("tool.execution_complete", toolCallId="t", success=True))
        worker = projection.updates(event("subagent.started", toolCallId="t", agentDisplayName="worker"))
        self.assertNotEqual(launch[0]["update"]["toolCallId"], worker[0]["update"]["toolCallId"])
        self.assertEqual(worker[0]["update"]["status"], "in_progress")

    def test_cancelled_worker_is_not_rendered_successful(self):
        result = CopilotEventProjection().updates(event(
            "subagent.completed", toolCallId="t", agentDisplayName="worker", cancelled=True))
        self.assertEqual(result[0]["update"]["status"], "failed")


class TransportSelectionTests(unittest.TestCase):
    def test_v2_client_keeps_installed_cli_in_its_own_stdio_process(self):
        clients = []
        def capture(**kwargs):
            client = CopilotClient(**kwargs)
            clients.append(kwargs)
            client.start = AsyncMock()
            client.stop = AsyncMock()
            return client

        with patch("copilot.CopilotClient", side_effect=capture), \
                patch("android_acp_bridge.copilot_session.shutil.which", return_value="copilot"):
            session = CopilotAgentSession(str(Path.cwd()))
            try:
                options = clients[0]
                self.assertEqual(options["mode"], "coding-agent")
                self.assertEqual(options["observability"], {"log_level": "error"})
                runtime = options["runtime"]
                self.assertEqual(runtime.path, "copilot")
                self.assertEqual(runtime.args, ("--no-auto-update",))
                self.assertEqual(runtime.working_directory, str(Path.cwd()))
                session._client.start.assert_awaited_once()
            finally:
                session.stop()

    def test_production_defaults_to_sdk_and_claude_stays_acp(self):
        from android_acp_bridge.acp_agent import AcpAgentSession
        manager = AcpAgentManager(copilot_transport=BridgeConfig().copilot_transport)
        self.assertIs(manager._session_type("copilot-cli"), CopilotAgentSession)
        self.assertIs(manager._session_type("claude-code"), AcpAgentSession)

    def test_explicit_compatibility_path(self):
        from android_acp_bridge.acp_agent import AcpAgentSession
        self.assertIs(AcpAgentManager(copilot_transport="acp")._session_type("copilot-cli"), AcpAgentSession)
