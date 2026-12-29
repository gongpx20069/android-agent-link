package com.gongpx.androidacpclient.ui

import android.content.Context
import android.content.SharedPreferences
import android.content.res.Configuration
import android.security.keystore.KeyGenParameterSpec
import androidx.security.crypto.EncryptedSharedPreferences
import androidx.security.crypto.MasterKey
import androidx.security.crypto.MasterKeys
import androidx.compose.ui.test.junit4.createEmptyComposeRule
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.hasSetTextAction
import androidx.compose.ui.test.performTextInput
import androidx.compose.ui.test.assertTextEquals
import androidx.test.core.app.ApplicationProvider
import com.gongpx.androidacpclient.MainActivity
import com.gongpx.androidacpclient.data.model.Chat
import com.gongpx.androidacpclient.data.model.Machine
import com.gongpx.androidacpclient.data.store.MachineStore
import com.gongpx.androidacpclient.data.store.ChatDatabase
import com.gongpx.androidacpclient.data.store.ChatStore
import com.gongpx.androidacpclient.data.store.RecordCipher
import javax.crypto.KeyGenerator
import java.util.concurrent.atomic.AtomicInteger
import okhttp3.WebSocket
import okhttp3.WebSocketListener
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Rule
import org.junit.Test
import org.junit.rules.ExternalResource
import org.junit.rules.RuleChain
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.Robolectric
import org.robolectric.android.controller.ActivityController
import org.robolectric.annotation.Config
import org.robolectric.annotation.Implementation
import org.robolectric.annotation.Implements

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [28, 35], shadows = [ActivityRotationTest.TestMasterKeys::class, ActivityRotationTest.TestPreferences::class])
class ActivityRotationTest {
    // JVM recreation exercises the real Activity/UI, not the hardware Keystore.
    @Implements(MasterKeys::class, isInAndroidSdk = false)
    class TestMasterKeys {
        companion object {
            @JvmStatic @Implementation
            fun getOrCreate(spec: KeyGenParameterSpec): String = spec.keystoreAlias
        }
    }

    @Implements(EncryptedSharedPreferences::class, isInAndroidSdk = false)
    class TestPreferences {
        companion object {
            @JvmStatic @Implementation
            fun create(context: Context, name: String, key: MasterKey,
                keyScheme: EncryptedSharedPreferences.PrefKeyEncryptionScheme,
                valueScheme: EncryptedSharedPreferences.PrefValueEncryptionScheme): SharedPreferences =
                context.getSharedPreferences("rotation-test-$name", Context.MODE_PRIVATE)
        }
    }

    val compose = createEmptyComposeRule()
    private lateinit var store: ChatStore
    private val storage = object : ExternalResource() {
        override fun before() {
            val context = ApplicationProvider.getApplicationContext<Context>()
            val key = KeyGenerator.getInstance("AES").apply { init(256) }.generateKey()
            store = ChatStore(ChatDatabase(context, RecordCipher(key)))
            store.load()
            store.upsert(Chat("rotation-chat", "Rotation fixture", "missing-machine", "Computer",
                "workspace", "Project", "C:\\repo", "copilot-cli", "Copilot", 1))
            store.awaitDurable()
            val shared = ChatStore::class.java.getDeclaredField("shared").apply { isAccessible = true }.get(store)
            ChatStore::class.java.getDeclaredField("instance").apply { isAccessible = true }.set(null, shared)
        }

        override fun after() {
            store.closeForTest()
            ChatStore::class.java.getDeclaredField("instance").apply { isAccessible = true }.set(null, null)
        }
    }
    @get:Rule val rules: RuleChain = RuleChain.outerRule(storage).around(compose)

    private fun withActivity(block: (ActivityController<MainActivity>) -> Unit) {
        val controller = Robolectric.buildActivity(MainActivity::class.java).setup()
        try {
            compose.waitForIdle()
            block(controller)
        } finally {
            controller.pause().stop().destroy()
        }
    }

    @Test fun idleSnapshotDoesNotTriggerAnotherAttachOnEachCatalogPoll() {
        MockWebServer().use { server ->
            val attaches = AtomicInteger()
            val polls = AtomicInteger()
            val revision = AtomicInteger()
            repeat(24) {
                server.enqueue(MockResponse().withWebSocketUpgrade(object : WebSocketListener() {
                    override fun onClosing(webSocket: WebSocket, code: Int, reason: String) { webSocket.close(code, null) }
                    override fun onMessage(webSocket: WebSocket, text: String) {
                        val request = JSONObject(text)
                        if (request.optString("type") == "chat.attach") {
                            attaches.incrementAndGet()
                            val cursor = revision.incrementAndGet()
                            webSocket.send("""{"type":"chat.attached","chatId":"rotation-chat","eventGeneration":"g","latestEventId":${cursor - 1}}""")
                            webSocket.send("""{"type":"chat.status","chatId":"rotation-chat","eventId":$cursor,"status":"idle","snapshot":true}""")
                            return
                        }
                        val data = if (request.optString("action") == "chat.list") {
                            polls.incrementAndGet()
                            JSONObject("""{"chats":[{"chatId":"rotation-chat","workspaceId":"workspace","workspacePath":"C:\\repo","agentId":"copilot-cli","eventGeneration":"g","revision":${revision.get()},"status":"idle"}]}""")
                        } else JSONObject("""{"workspaces":[]}""")
                        webSocket.send(JSONObject().put("type", "control.result").put("requestId", request.getString("requestId"))
                            .put("status", "ok").put("data", data).toString())
                        webSocket.send("""{"type":"bridge.done"}""")
                    }
                }))
            }
            server.start()
            MachineStore(ApplicationProvider.getApplicationContext()).upsert(
                Machine("missing-machine", "Computer", server.url("/").toString(), "token", "f"),
            )
            withActivity {
                fun awaitBridge(condition: () -> Boolean) {
                    compose.waitUntil(15_000) {
                        compose.mainClock.advanceTimeBy(500, ignoreFrameDuration = true)
                        org.robolectric.Shadows.shadowOf(android.os.Looper.getMainLooper())
                            .idleFor(java.time.Duration.ofMillis(100))
                        condition()
                    }
                }
                awaitBridge { store.snapshot().single().lastBridgeEventId > 0 }
                assertEquals(1, store.snapshot().single().lastBridgeEventId)
                val initialPolls = polls.get()
                awaitBridge { polls.get() >= initialPolls + 3 }
                assertEquals(1, attaches.get())
                revision.incrementAndGet()
                awaitBridge { store.snapshot().single().lastBridgeEventId >= 3 }
                assertEquals(2, attaches.get())
            }
        }
    }

    @Test fun recreationPreservesNavigationAndDashboardOrientationControls() = withActivity { controller ->
        controller.recreate()
        compose.onNodeWithText("Dashboard").performClick()
        compose.onNodeWithText("Landscape").performClick()
        controller.recreate()
        compose.onNodeWithText("Auto rotate").performClick()
        controller.recreate()
        compose.onNodeWithText("Chats").performClick()
    }

    @Test fun recreationPreservesSelectedChatAndUnsentDraft() = withActivity { controller ->
        compose.onNodeWithText("Rotation fixture").performClick()
        compose.onNode(hasSetTextAction()).performTextInput("Keep this draft")
        repeat(2) {
            controller.recreate()
            compose.onNode(hasSetTextAction()).assertTextEquals("Keep this draft")
        }
    }

    @Test fun orientationChangesKeepTheConnectionOwningActivityAndChatDraft() = withActivity { controller ->
        compose.onNodeWithText("Rotation fixture").performClick()
        compose.onNode(hasSetTextAction()).performTextInput("Keep this draft")
        val original = controller.get()
        for (landscape in listOf(true, false, true, false)) {
            val configuration = Configuration(controller.get().resources.configuration).apply {
                orientation = if (landscape) Configuration.ORIENTATION_LANDSCAPE else Configuration.ORIENTATION_PORTRAIT
                screenWidthDp = if (landscape) 800 else 400
                screenHeightDp = if (landscape) 400 else 800
            }
            controller.configurationChange(configuration)
            compose.waitForIdle()
            org.junit.Assert.assertSame("Rotation must not tear down the connection owner", original, controller.get())
            compose.onNode(hasSetTextAction()).assertTextEquals("Keep this draft")
        }
    }
}
