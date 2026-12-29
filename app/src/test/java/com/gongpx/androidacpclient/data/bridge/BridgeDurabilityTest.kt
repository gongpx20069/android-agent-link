package com.gongpx.androidacpclient.data.bridge

import com.gongpx.androidacpclient.data.model.Machine
import java.util.concurrent.CountDownLatch
import java.util.concurrent.LinkedBlockingQueue
import java.util.concurrent.TimeUnit
import okhttp3.Response
import okhttp3.WebSocket
import okhttp3.WebSocketListener
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config
import android.os.Looper
import org.robolectric.Shadows.shadowOf

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [28], manifest = Config.NONE)
class BridgeDurabilityTest {
    @Test fun missingSnapshotTimesOutButConfirmedChatStaysConnected() {
        MockWebServer().use { server ->
            val statuses = mutableListOf<String>()
            val failures = mutableListOf<String>()
            val sockets = listOf("waiting", "confirmed")
            repeat(sockets.size) {
                server.enqueue(MockResponse().withWebSocketUpgrade(object : WebSocketListener() {
                    override fun onMessage(webSocket: WebSocket, text: String) {
                        val id = JSONObject(text).getString("chatId")
                        webSocket.send("""{"type":"chat.attached","chatId":"$id","latestEventId":1}""")
                        webSocket.send("""{"type":"chat.status","chatId":"$id","eventId":1,"status":"idle","snapshot":${id == "confirmed"}}""")
                        webSocket.send("""{"type":"bridge.heartbeat"}""")
                    }
                }))
            }
            server.start()
            val bridge = BridgeClient()
            val connections = sockets.map { id ->
                bridge.openChatConnection(
                    Machine("m", "M", server.url("/").toString(), "token", "f"), id, "agent", "workspace", 0,
                    onStatus = { _, _, _, _, _ -> statuses.add(id) },
                    onFailure = { failures.add(id) },
                )
            }
            try {
                val clock = shadowOf(Looper.getMainLooper())
                val deadline = System.nanoTime() + TimeUnit.SECONDS.toNanos(4)
                while (statuses.size < 2 && System.nanoTime() < deadline) {
                    clock.idleFor(java.time.Duration.ofMillis(40))
                    Thread.sleep(10)
                }
                assertEquals(sockets.toSet(), statuses.toSet())
                assertTrue(failures.isEmpty())
                clock.idleFor(java.time.Duration.ofMinutes(5))
                assertEquals(listOf("waiting"), failures)
            } finally { connections.forEach { it.close() } }
        }
    }

    @Test fun immediateDeliveryIsAReceiptNotACompletionOrNewActiveOperation() {
        val server = MockWebServer()
        val received = mutableListOf<String>()
        var messages = 0
        server.enqueue(MockResponse().withWebSocketUpgrade(object : WebSocketListener() {
            override fun onMessage(webSocket: WebSocket, text: String) {
                listOf(
                    """{"type":"operation.started","operationId":"original","content":"work"}""",
                    """{"type":"operation.accepted","operationType":"chat.prompt","operationId":"extra","state":"sending","content":"extra"}""",
                    """{"type":"operation.delivered","operationId":"extra","status":"delivered","content":"extra","parentOperationId":"original","messageId":"native"}""",
                    """{"type":"chat.status","status":"busy","operationId":"original","queuedCount":0}""",
                    """{"type":"operation.delivered","operationId":"uncertain","status":"delivery_unknown","content":"uncertain"}""",
                    """{"type":"operation.done","operationType":"chat.prompt","operationId":"original","status":"completed"}""",
                ).forEachIndexed { index, json ->
                    webSocket.send(JSONObject(json).put("chatId", "chat").put("eventId", index + 1).toString())
                }
            }
        }))
        server.start()
        val connection = BridgeClient().openChatConnection(
            machine = Machine("m", "M", server.url("/").toString(), "token", "f"),
            chatId = "chat", agentId = "copilot-cli", workspacePath = "workspace", lastEventId = 0,
            onPromptStarted = { id, _, _ -> received.add("start:$id") },
            onPromptAccepted = { id, status, _, _ -> received.add("$id:$status") },
            onStatus = { status, _, _, id, _ -> received.add("$id:$status") },
            onOperationDone = { _, status, id, _, _ -> received.add("done:$id:$status") },
            onMessage = { _, _ -> messages++ },
        )
        try {
            val deadline = System.nanoTime() + TimeUnit.SECONDS.toNanos(4)
            while (received.size < 6 && System.nanoTime() < deadline) {
                shadowOf(Looper.getMainLooper()).idleFor(java.time.Duration.ofMillis(40))
                Thread.sleep(10)
            }
            assertEquals(listOf("start:original", "extra:sending", "extra:delivered", "original:busy",
                "uncertain:delivery_unknown", "done:original:completed"), received)
            assertEquals(0, messages)
        } finally {
            connection.close()
            server.shutdown()
        }
    }

    @Test fun foregroundYieldKeepsBackgroundEventsAndLaterCompletionOrdered() {
        val server = MockWebServer()
        val received = mutableListOf<String>()
        server.enqueue(MockResponse().withWebSocketUpgrade(object : WebSocketListener() {
            override fun onMessage(webSocket: WebSocket, text: String) {
                listOf(
                    """{"type":"operation.background","operationType":"chat.prompt","operationId":"old","status":"background"}""",
                    """{"type":"chat.status","status":"idle","snapshot":true,"backgroundWork":true,"scheduledTasks":1}""",
                    """{"type":"operation.started","operationId":"new","content":"next"}""",
                    """{"type":"operation.done","operationType":"chat.prompt","operationId":"old","status":"completed","backgroundCompletion":true}""",
                    """{"type":"chat.activity","backgroundWork":false,"scheduledTasks":0}""",
                ).forEachIndexed { index, json ->
                    webSocket.send(JSONObject(json).put("chatId", "chat").put("eventId", index + 1).toString())
                }
            }
        }))
        server.start()
        val connection = BridgeClient().openChatConnection(
            machine = Machine("m", "M", server.url("/").toString(), "token", "f"),
            chatId = "chat", agentId = "copilot-cli", workspacePath = "workspace", lastEventId = 0,
            onOperationDone = { _, status, id, _, _ -> received.add("$id:$status") },
            onActivity = { work, schedules -> received.add("activity:$work:$schedules") },
            onStatus = { status, _, _, _, _ -> received.add(status) },
            onPromptStarted = { id, _, _ -> received.add("$id:started") },
        )
        try {
            val deadline = System.nanoTime() + TimeUnit.SECONDS.toNanos(4)
            while (received.size < 6 && System.nanoTime() < deadline) {
                shadowOf(Looper.getMainLooper()).idleFor(java.time.Duration.ofMillis(40))
                Thread.sleep(10)
            }
            assertEquals(listOf("old:background", "activity:true:1", "idle", "new:started",
                "old:completed", "activity:false:0"), received)
        } finally {
            connection.close()
            server.shutdown()
        }
    }

    @Test fun renameEventsAndAttachSnapshotsAreAppliedInOrder() {
        val server = MockWebServer()
        val names = mutableListOf<String>()
        server.enqueue(MockResponse().withWebSocketUpgrade(object : WebSocketListener() {
            override fun onMessage(webSocket: WebSocket, text: String) {
                for ((index, kind) in listOf("chat.title", "chat.session", "chat.status").withIndex()) {
                    webSocket.send(JSONObject().put("type", kind).put("chatId", "chat")
                        .put("eventId", index + 1).put("sessionId", "saved").put("status", "idle")
                        .put("snapshot", kind == "chat.status").put("chatTitle", "Name $index")
                        .put("titleRevision", index + 1).put("titleGeneration", "server").toString())
                }
                webSocket.send("""{"type":"chat.title","chatId":"other","chatTitle":"Wrong","eventId":4}""")
            }
        }))
        server.start()
        val connection = BridgeClient().openChatConnection(
            machine = Machine("m", "M", server.url("/").toString(), "token", "f"),
            chatId = "chat", agentId = "agent", workspacePath = "workspace", lastEventId = 0,
            onTitle = { names.add(it.getString("chatTitle")) },
        )
        try {
            val deadline = System.nanoTime() + TimeUnit.SECONDS.toNanos(3)
            while (names.size < 3 && System.nanoTime() < deadline) {
                shadowOf(Looper.getMainLooper()).idleFor(java.time.Duration.ofMillis(40))
                Thread.sleep(10)
            }
            assertEquals(listOf("Name 0", "Name 1", "Name 2"), names)
        } finally {
            connection.close()
            server.shutdown()
        }
    }

    @Test fun explicitDeletionAndDeletedAttachErrorsNotifyTheExactChat() {
        for (kind in listOf("chat.deleted", "bridge.error")) {
            val server = MockWebServer()
            val sent = CountDownLatch(1)
            var deleted = 0
            server.enqueue(MockResponse().withWebSocketUpgrade(object : WebSocketListener() {
                override fun onMessage(webSocket: WebSocket, text: String) {
                    webSocket.send(JSONObject().put("type", kind).put("chatId", "other").put("code", "DELETED").toString())
                    webSocket.send(JSONObject().put("type", kind).put("chatId", "chat").put("code", "DELETED").toString())
                    sent.countDown()
                }
            }))
            server.start()
            val connection = BridgeClient().openChatConnection(
                machine = Machine("m", "M", server.url("/").toString(), "token", "f"),
                chatId = "chat", agentId = "agent", workspacePath = "workspace", lastEventId = 0,
                onDeleted = { deleted++ },
            )
            try {
                assertTrue(sent.await(3, TimeUnit.SECONDS))
                val deadline = System.nanoTime() + TimeUnit.SECONDS.toNanos(3)
                while (deleted == 0 && System.nanoTime() < deadline) {
                    shadowOf(Looper.getMainLooper()).idle()
                    Thread.sleep(10)
                }
                assertEquals(1, deleted)
            } finally {
                connection.close()
                server.shutdown()
            }
        }
    }

    @Test fun neitherAttachNorPromptCanPassTheDurabilityBarrier() {
        val server = MockWebServer()
        val frames = LinkedBlockingQueue<String>()
        server.enqueue(MockResponse().withWebSocketUpgrade(object : WebSocketListener() {
            override fun onMessage(webSocket: WebSocket, text: String) { frames.add(text) }
        }))
        server.start()
        val entered = CountDownLatch(1)
        val durable = CountDownLatch(1)
        val client = BridgeClient(beforeSend = {
            entered.countDown()
            check(durable.await(5, TimeUnit.SECONDS)) { "Persistence timed out" }
        })
        val connection = client.openChatConnection(
            machine = Machine("m", "Machine", server.url("/").toString(), "test-token", "fingerprint"),
            chatId = "chat", agentId = "agent", workspacePath = "workspace", lastEventId = 12,
        )
        try {
            assertTrue(entered.await(3, TimeUnit.SECONDS))
            assertTrue(connection.sendPrompt("operation", "agent", "workspace", "hello", null, false))
            assertNull(frames.poll(100, TimeUnit.MILLISECONDS))
            durable.countDown()
            val attach = JSONObject(requireNotNull(frames.poll(3, TimeUnit.SECONDS)))
            val prompt = JSONObject(requireNotNull(frames.poll(3, TimeUnit.SECONDS)))
            assertEquals("chat.attach", attach.getString("type"))
            assertEquals(12, attach.getInt("lastEventId"))
            assertEquals("chat.prompt", prompt.getString("type"))
            assertEquals("operation", prompt.getString("operationId"))
            assertEquals("hello", prompt.getString("content"))
        } finally {
            durable.countDown()
            connection.close()
            server.shutdown()
        }
    }

    @Test fun failedPersistenceSendsNoPromptOrAttach() {
        val server = MockWebServer()
        val opened = CountDownLatch(1)
        val frames = LinkedBlockingQueue<String>()
        server.enqueue(MockResponse().withWebSocketUpgrade(object : WebSocketListener() {
            override fun onOpen(webSocket: WebSocket, response: Response) { opened.countDown() }
            override fun onMessage(webSocket: WebSocket, text: String) { frames.add(text) }
        }))
        server.start()
        val client = BridgeClient(beforeSend = { error("Storage failed") })
        val connection = client.openChatConnection(
            machine = Machine("m", "Machine", server.url("/").toString(), "test-token", "fingerprint"),
            chatId = "chat", agentId = "agent", workspacePath = "workspace", lastEventId = 12,
        )
        try {
            assertTrue(opened.await(3, TimeUnit.SECONDS))
            connection.sendPrompt("operation", "agent", "workspace", "must not send", null, false)
            assertNull(frames.poll(200, TimeUnit.MILLISECONDS))
        } finally {
            connection.close()
            server.shutdown()
        }
    }
}
