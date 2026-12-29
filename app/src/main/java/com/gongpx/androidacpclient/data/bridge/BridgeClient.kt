package com.gongpx.androidacpclient.data.bridge

import android.os.Handler
import android.os.Looper
import com.gongpx.androidacpclient.data.model.Agent
import com.gongpx.androidacpclient.data.model.ToolDetailPage
import com.gongpx.androidacpclient.data.model.ImageAttachment
import com.gongpx.androidacpclient.data.store.ImageStore
import com.gongpx.androidacpclient.data.model.AgentSessionInfo
import com.gongpx.androidacpclient.data.model.ContextResumeResult
import com.gongpx.androidacpclient.data.model.toContextResumeResult
import com.gongpx.androidacpclient.data.model.ApprovalDecisionResult
import com.gongpx.androidacpclient.data.model.BridgeApprovalRequest
import com.gongpx.androidacpclient.data.model.ChatMessage
import com.gongpx.androidacpclient.data.model.ChatMessageKind
import com.gongpx.androidacpclient.data.model.ConnectionState
import com.gongpx.androidacpclient.data.model.HistoryPage
import com.gongpx.androidacpclient.data.model.Machine
import com.gongpx.androidacpclient.data.model.MessageRole
import com.gongpx.androidacpclient.data.model.QueuedPrompt
import com.gongpx.androidacpclient.data.model.PairingPayload
import com.gongpx.androidacpclient.data.model.Workspace
import com.gongpx.androidacpclient.data.model.toAgentPlanMessage
import com.gongpx.androidacpclient.data.model.bridgeConnectionFailure
import com.gongpx.androidacpclient.data.model.mergeToolActivity
import com.gongpx.androidacpclient.data.model.requireBridgeResult
import com.gongpx.androidacpclient.data.model.toApprovalDecisionResult
import com.gongpx.androidacpclient.data.model.toApprovalSnapshot
import com.gongpx.androidacpclient.data.model.toBridgeApprovalRequest
import com.gongpx.androidacpclient.data.model.toHistoryPage
import com.gongpx.androidacpclient.data.model.toToolActivity
import com.gongpx.androidacpclient.data.model.BridgeConnectionException
import com.gongpx.androidacpclient.data.model.BridgeConnectionFailureCategory
import com.gongpx.androidacpclient.data.tunnel.TunnelLoginRequired
import java.io.IOException
import java.net.HttpURLConnection
import java.net.URL
import java.net.URLEncoder
import java.util.UUID
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.TimeUnit
import kotlin.coroutines.resume
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlinx.coroutines.withContext
import kotlinx.coroutines.withTimeoutOrNull
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.Response
import okhttp3.WebSocket
import okhttp3.WebSocketListener
import okhttp3.HttpUrl.Companion.toHttpUrl
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.RequestBody.Companion.toRequestBody
import org.json.JSONArray
import org.json.JSONObject

internal class ImageUnavailableException : IOException("Image is unavailable or was automatically cleared.")

class BridgeClient(
    private val accountHeaders: ((String, Map<String, String>) -> Map<String, String>)? = null,
    private val beforeSend: () -> Unit = {},
    private val applyEvent: (() -> Unit) -> Unit = { it() },
    private val readyForEvent: () -> Boolean = { true },
) {
    private val sendExecutor = java.util.concurrent.ThreadPoolExecutor(
        1, 1, 30, TimeUnit.SECONDS, java.util.concurrent.ArrayBlockingQueue(128),
        java.util.concurrent.ThreadFactory { runnable -> Thread(runnable, "chat-send").apply { isDaemon = true } },
    ).apply { allowCoreThreadTimeOut(true) }
    private val webSocketClient = OkHttpClient.Builder()
        .followRedirects(false)
        .followSslRedirects(false)
        .addInterceptor { chain ->
            val request = chain.request()
            val url = request.url
            val endpoint = "${url.scheme}://${url.host}" + if (url.port == 443 || url.port == 80) "" else ":${url.port}"
            val headers = request.headers.names().associateWith { request.header(it).orEmpty() }
            val updated = resolveAccountHeaders(endpoint, headers)
            chain.proceed(request.newBuilder().apply {
                removeHeader("X-Tunnel-Authorization")
                updated.forEach { (key, value) -> header(key, value) }
            }.build())
        }
        .readTimeout(0, TimeUnit.MILLISECONDS)
        .writeTimeout(0, TimeUnit.MILLISECONDS)
        .pingInterval(5, TimeUnit.SECONDS)
        .build()
    private val mainHandler = Handler(Looper.getMainLooper())
    private val imageHttpClient by lazy {
        webSocketClient.newBuilder().callTimeout(30, TimeUnit.SECONDS)
            .readTimeout(20, TimeUnit.SECONDS).writeTimeout(20, TimeUnit.SECONDS).build()
    }

    private fun imageRequest(machine: Machine, chatId: String, capabilities: Boolean = false, id: String? = null): Request.Builder {
        val url = (toHttpBase(machine.endpoint) + "/attachments" + if (capabilities) "/capabilities" else "")
            .toHttpUrl().newBuilder().addQueryParameter("chatId", chatId).apply {
                if (id != null) addQueryParameter("id", id)
            }.build()
        return Request.Builder().url(url).apply {
            machine.connectionHeaders.forEach { (name, value) -> header(name, value) }
            header("Authorization", "Bearer ${machine.deviceToken}")
        }
    }

    private fun Response.requireImageSuccess() {
        if (!isSuccessful) {
            if (code == 404 && request.url.encodedPath.endsWith("/capabilities")) {
                throw IOException("Image service unavailable. Update the computer Bridge and reconnect the chat.")
            }
            if (code == 404) throw ImageUnavailableException()
            if (code == 401 || code == 403) throw IOException("Image access denied. Check the machine connection and sign-in.")
            val detail = body?.byteStream()?.use { ImageStore.readBounded(it, 4096).toString(Charsets.UTF_8) }
            val message = if (header("Content-Type")?.startsWith("application/json") == true) {
                detail?.let { JSONObject(it).let { data -> data.optString("message").ifBlank { data.optString("detail") } }.ifBlank { null } }
            } else null
            throw IOException(message ?: "Image request failed (HTTP $code).")
        }
    }

    private suspend fun imageResponse(request: Request): Response = suspendCancellableCoroutine { continuation ->
        val call = imageHttpClient.newCall(request)
        continuation.invokeOnCancellation { call.cancel() }
        call.enqueue(object : okhttp3.Callback {
            override fun onFailure(call: okhttp3.Call, error: IOException) {
                if (continuation.isActive) continuation.resumeWith(Result.failure(error))
            }
            override fun onResponse(call: okhttp3.Call, response: Response) {
                continuation.resume(response, onCancellation = { _, value, _ -> value.close() })
            }
        })
    }

    suspend fun toolDetails(machine: Machine, chatId: String, ref: String, snapshot: String? = null, cursor: Int = 0): ToolDetailPage =
        withContext(Dispatchers.IO) {
            val url = (toHttpBase(machine.endpoint) + "/tool-details").toHttpUrl().newBuilder()
                .addQueryParameter("chatId", chatId).addQueryParameter("ref", ref)
                .addQueryParameter("cursor", cursor.toString()).apply {
                    if (snapshot != null) addQueryParameter("snapshot", snapshot)
                }.build()
            val request = Request.Builder().url(url).apply {
                machine.connectionHeaders.forEach { (key, value) -> header(key, value) }
                header("Authorization", "Bearer ${machine.deviceToken}")
            }.build()
            suspendCancellableCoroutine { continuation ->
                val call = imageHttpClient.newCall(request)
                continuation.invokeOnCancellation { call.cancel() }
                call.enqueue(object : okhttp3.Callback {
                    override fun onFailure(call: okhttp3.Call, error: IOException) {
                        if (continuation.isActive) continuation.resumeWith(Result.failure(error))
                    }
                    override fun onResponse(call: okhttp3.Call, response: Response) {
                        try {
                            val page = response.use {
                                if (!it.isSuccessful) throw IOException(when (it.code) {
                                    404 -> "Tool details expired or are unavailable. Refresh or check the computer."
                                    401, 403 -> "Tool detail access denied. Check the machine connection and sign-in."
                                    else -> "Tool detail request failed (HTTP ${it.code})."
                                })
                                val body = it.body ?: throw IOException("Empty tool detail response.")
                                val raw = body.byteStream().use { input -> ImageStore.readBounded(input, 32768) }
                                ToolDetailPage.parse(JSONObject(raw.toString(Charsets.UTF_8))).also { page ->
                                    if (page.ref != ref || page.offset != cursor || (snapshot != null && page.snapshot != snapshot))
                                        throw IOException("Tool detail response does not match the requested snapshot.")
                                }
                            }
                            if (continuation.isActive) continuation.resume(page)
                        } catch (error: IOException) {
                            onFailure(call, error)
                        } catch (error: org.json.JSONException) {
                            onFailure(call, IOException("Invalid tool detail response.", error))
                        } catch (error: IllegalArgumentException) {
                            onFailure(call, IOException("Tool detail response exceeds the page limit.", error))
                        }
                    }
                })
            }
        }

    suspend fun uploadImage(machine: Machine, chatId: String, image: ImageAttachment, bytes: ByteArray): ImageAttachment =
        withContext(Dispatchers.IO) {
            ImageStore.verify(image, bytes)
            imageResponse(imageRequest(machine, chatId, capabilities = true).build()).use { response ->
                response.requireImageSuccess()
                val data = JSONObject(requireNotNull(response.body).byteStream().use {
                    ImageStore.readBounded(it, 4096).toString(Charsets.UTF_8)
                })
                check(data.optInt("version") == 1) { "Update the Bridge to use image attachments." }
                check(data.optBoolean("imageSupported")) { "This session does not declare image support. Connect the chat and select a vision model." }
            }
            imageResponse(imageRequest(machine, chatId).post(bytes.toRequestBody(image.mimeType.toMediaType())).build()).use { response ->
                response.requireImageSuccess()
                val uploaded = ImageAttachment.fromJson(JSONObject(requireNotNull(response.body).byteStream().use {
                    ImageStore.readBounded(it, 4096).toString(Charsets.UTF_8)
                }))
                check(uploaded == image) { "Bridge did not confirm the uploaded image." }
                uploaded
            }
        }

    suspend fun downloadImage(machine: Machine, chatId: String, image: ImageAttachment): ByteArray = withContext(Dispatchers.IO) {
        imageResponse(imageRequest(machine, chatId, id = image.id).build()).use { response ->
            response.requireImageSuccess()
            check(response.header("Content-Type")?.substringBefore(';') == image.mimeType) { "Unexpected image format" }
            requireNotNull(response.body).byteStream().use { ImageStore.readBounded(it, ImageAttachment.MAX_BYTES) }
                .also { ImageStore.verify(image, it) }
        }
    }

    /** Control replies acknowledge submission, not completion of the remote agent turn. */
    suspend fun controlRequest(machine: Machine, action: String, arguments: JSONObject = JSONObject()): JSONObject =
        kotlinx.coroutines.withTimeout(25_000) {
            val requestId = UUID.randomUUID().toString()
            val payload = JSONObject(arguments.toString())
                .put("type", "control.request").put("requestId", requestId).put("action", action)
            val events = sendRawBridgeMessage(machine, payload, maxResponseBytes = 256 * 1024)
                .result.getOrThrow()
            events.firstOrNull { it.optString("type") == "control.result" && it.optString("requestId") == requestId }
                ?: throw IOException("Bridge did not return a control result.")
        }

    suspend fun cancelTask(machine: Machine, chatId: String, operationId: String): String {
        val response = controlRequest(machine, "task.cancel", JSONObject().put("chatId", chatId).put("operationId", operationId))
        if (response.optString("status") != "ok") throw IOException(response.optString("message", "Task cancellation was rejected."))
        val data = response.optJSONObject("data")
        val state = data?.optString("state")
        if (data?.optString("taskId") != operationId || state !in setOf("cancellation_requested", "cancelled", "already_started")) {
            throw IOException("Bridge did not confirm cancellation for this task. Check its status before retrying.")
        }
        return requireNotNull(state)
    }

    suspend fun redeemPairing(payload: PairingPayload): Result<Machine> = withContext(Dispatchers.IO) {
        runCatching {
            val response = postJson(
                endpoint = payload.endpoint,
                path = "/pairing/redeem",
                headers = payload.headers,
                body = JSONObject()
                    .put("pairingId", payload.pairingId)
                    .put("pairingToken", payload.pairingToken)
                    .put(
                        "device",
                        JSONObject()
                            .put("name", android.os.Build.MODEL ?: "Android")
                            .put("platform", "android")
                            .put("appVersion", "0.1.0"),
                    ),
            )

            Machine(
                id = response.getString("machineId"),
                displayName = payload.machineName,
                endpoint = payload.endpoint,
                deviceToken = response.getString("deviceToken"),
                bridgeFingerprint = response.getString("bridgeFingerprint"),
                connectionHeaders = payload.headers,
            )
        }
    }

    suspend fun fetchMachineDetails(machine: Machine): Result<Machine> = withContext(Dispatchers.IO) {
        runCatching {
            val health = getJson(machine.endpoint, "/health", machine.connectionHeaders)
            val agents = getJson(machine.endpoint, "/agents", machine.connectionHeaders).getJSONArray("agents").toAgents()
            val workspaces = getJson(machine.endpoint, "/workspaces", machine.connectionHeaders).getJSONArray("workspaces").toWorkspaces()

            machine.copy(
                bridgeVersion = health.optString("bridgeVersion").ifBlank { null },
                connectionState = ConnectionState.Online,
                agents = agents,
                workspaces = workspaces,
            )
        }
    }

    suspend fun sendChatPrompt(
        machine: Machine,
        chatId: String,
        agentId: String,
        workspacePath: String,
        text: String,
        operationId: String = "op_" + UUID.randomUUID(),
        sessionId: String? = null,
        sessionResumable: Boolean = false,
        onMessage: (ChatMessage) -> Unit = {},
        onApproval: (BridgeApprovalRequest) -> Unit = {},
        onPromptAccepted: (String, String, String) -> Unit = { _, _, _ -> },
        onPromptStarted: (String, String) -> Unit = { _, _ -> },
        onOperationDone: (String, String, String, Int) -> Unit = { _, _, _, _ -> },
        onStatus: (String, Int?, Int, String, Boolean) -> Unit = { _, _, _, _, _ -> },
        onSession: (String, Boolean) -> Unit = { _, _ -> },
        image: ImageAttachment? = null,
        onPromptImage: (String, String, ImageAttachment) -> Unit = { _, _, _ -> },
    ): BridgeSendResult<List<ChatMessage>> {
        return sendBridgeMessage(
            machine,
            JSONObject()
                .put("type", "chat.prompt")
                .put("operationId", operationId)
                .put("chatId", chatId)
                .put("agentId", agentId)
                .put("workspacePath", workspacePath)
                .put("content", text)
                .put("image", image?.toJson())
                .putSessionBinding(sessionId, sessionResumable),
            onMessage = onMessage,
            onApproval = onApproval,
            onEvent = { event ->
                when (event.optString("type")) {
                    "operation.accepted" -> if (event.optString("operationType") == "chat.prompt") {
                        val attachment = event.optJSONObject("image")?.let(ImageAttachment::fromJson)
                        mainHandler.post {
                            if (attachment != null) onPromptImage(event.optString("operationId"), event.optString("content"), attachment)
                            onPromptAccepted(
                                event.optString("operationId"),
                                event.optString("state"),
                                event.optString("content"),
                            )
                        }
                    }
                    "operation.started" -> {
                        val attachment = event.optJSONObject("image")?.let(ImageAttachment::fromJson)
                        mainHandler.post {
                            if (attachment != null) onPromptImage(event.optString("operationId"), event.optString("content"), attachment)
                            onPromptStarted(event.optString("operationId"), event.optString("content"))
                        }
                    }
                    "operation.delivered" -> mainHandler.post {
                        onPromptAccepted(event.optString("operationId"), event.optString("status"), event.optString("content"))
                    }
                    "operation.done" -> mainHandler.post {
                        onOperationDone(
                            event.optString("operationType"),
                            event.optString("status"),
                            event.optString("operationId"),
                            event.optInt("queueRemaining", 0),
                        )
                    }
                    "chat.status" -> mainHandler.post {
                        val eventId = event.optInt("eventId", -1)
                        onStatus(
                            event.optString("status"),
                            eventId.takeIf { it >= 0 },
                            event.optInt("queuedCount", 0),
                            event.optString("operationId"),
                            event.optBoolean("snapshot", false),
                        )
                    }
                    "chat.session" -> mainHandler.post {
                        onSession(event.optString("sessionId"), event.optBoolean("resumable"))
                    }
                }
            },
            allowPartialOnFailure = true,
        )
    }

    suspend fun sendApprovalDecision(machine: Machine, approvalId: String, decision: String): BridgeSendResult<List<ChatMessage>> {
        return sendBridgeMessage(
            machine,
            JSONObject()
                .put("type", "approval.decide")
                .put("approvalId", approvalId)
                .put("decision", decision),
        )
    }

    suspend fun sendApprovalDecisionValidated(
        machine: Machine,
        approvalId: String,
        decision: String,
        optionId: String? = null,
        answers: String? = null,
    ): Result<ApprovalDecisionResult> {
        if (decision !in setOf("approved", "denied")) {
            return Result.failure(IllegalArgumentException("Decision must be approved or denied."))
        }
        return sendRawBridgeMessage(
            machine,
            JSONObject()
                .put("type", "approval.decide")
                .put("approvalId", approvalId)
                .put("decision", decision)
                .put("optionId", optionId)
                .put("answers", answers?.let { JSONObject(it) }),
        ).map { events ->
            requireBridgeResult(events, "approval.decide.result").toApprovalDecisionResult(approvalId, decision, optionId)
        }.result
    }

    suspend fun removeQueuedPrompt(machine: Machine, chatId: String, operationId: String): BridgeSendResult<String?> {
        return sendRawBridgeMessage(
            machine = machine,
            payload = JSONObject()
                .put("type", "chat.prompt.remove")
                .put("chatId", chatId)
                .put("operationId", operationId),
            allowPartialOnFailure = true,
        ).map { events ->
            events.lastOrNull {
                it.optString("type") == "operation.done" &&
                    it.optString("operationId") == operationId
            }?.optString("status")?.ifBlank { null }
        }
    }

    suspend fun listSessions(machine: Machine, agentId: String, workspacePath: String): Result<List<AgentSessionInfo>> {
        return sendRawBridgeMessage(
            machine,
            JSONObject()
                .put("type", "session.list")
                .put("agentId", agentId)
                .put("workspacePath", workspacePath),
        ).map { events ->
            val sessions = requireBridgeResult(events, "session.list.result").optJSONArray("sessions")
                ?: throw IOException("Bridge returned an invalid session list.")
            sessions.toSessionInfos()
        }.result
    }

    suspend fun resumeSessionContext(
        machine: Machine, chatId: String, agentId: String, workspacePath: String, sessionId: String,
    ): BridgeSendResult<ContextResumeResult> = sendRawBridgeMessage(
        machine,
        JSONObject().put("type", "session.resume").put("chatId", chatId).put("agentId", agentId)
            .put("workspacePath", workspacePath).put("sessionId", sessionId),
    ).map { events ->
        requireBridgeResult(events, "session.resume.result").toContextResumeResult(chatId, sessionId)
    }

    suspend fun loadSession(
        machine: Machine,
        chatId: String,
        agentId: String,
        workspacePath: String,
        sessionId: String,
        onSession: (String, Boolean) -> Unit = { _, _ -> },
    ): BridgeSendResult<List<ChatMessage>> {
        return sendBridgeMessage(
            machine,
            JSONObject()
                .put("type", "session.load")
                .put("chatId", chatId)
                .put("agentId", agentId)
                .put("workspacePath", workspacePath)
                .put("sessionId", sessionId),
            onEvent = { event ->
                if (event.optString("type") == "chat.session") {
                    mainHandler.post { onSession(event.optString("sessionId"), event.optBoolean("resumable")) }
                }
            },
            allowPartialOnFailure = true,
        )
    }

    suspend fun loadRecentSession(
        machine: Machine,
        chatId: String,
        agentId: String,
        workspacePath: String,
        sessionId: String,
        limit: Int,
        onSession: (String, Boolean) -> Unit = { _, _ -> },
    ): BridgeSendResult<List<ChatMessage>> {
        return loadRecentSessionPage(
            machine, chatId, agentId, workspacePath, sessionId, limit, onSession,
        ).map { it.messages }
    }

    suspend fun loadRecentSessionPage(
        machine: Machine,
        chatId: String,
        agentId: String,
        workspacePath: String,
        sessionId: String,
        limit: Int,
        onSession: (String, Boolean) -> Unit = { _, _ -> },
        recoveryOnly: Boolean = false,
    ): BridgeSendResult<HistoryPage> =
        sendRawBridgeMessage(
            machine,
            JSONObject()
                .put("type", "session.loadRecent")
                .apply { if (recoveryOnly) put("recoveryOnly", true) }
                .put("chatId", chatId)
                .put("agentId", agentId)
                .put("workspacePath", workspacePath)
                .put("sessionId", sessionId)
                .put("limit", limit),
            allowPartialOnFailure = true,
            onEvent = { event ->
                if (!recoveryOnly && event.optString("type") == "chat.session") {
                    mainHandler.post { onSession(event.optString("sessionId"), event.optBoolean("resumable")) }
                }
            },
        ).map { events ->
            requireBridgeResult(events, "session.loadRecent.result").toHistoryPage()
        }

    suspend fun loadHistoryPage(
        machine: Machine,
        chatId: String,
        sessionId: String,
        historyId: String,
        before: Int,
        limit: Int,
    ): Result<HistoryPage> {
        return sendRawBridgeMessage(
            machine,
            JSONObject()
                .put("type", "session.history")
                .put("chatId", chatId)
                .put("sessionId", sessionId)
                .put("historyId", historyId)
                .put("before", before)
                .put("limit", limit),
        ).map { events ->
            requireBridgeResult(events, "session.history.result").toHistoryPage()
        }.result
    }

    suspend fun setConfigOption(
        machine: Machine,
        chatId: String,
        agentId: String,
        workspacePath: String,
        configId: String,
        value: String,
        sessionId: String? = null,
        sessionResumable: Boolean = false,
        onSession: (String, Boolean) -> Unit = { _, _ -> },
    ): BridgeSendResult<List<ChatMessage>> {
        return sendBridgeMessage(
            machine,
            JSONObject()
                .put("type", "session.setConfigOption")
                .put("chatId", chatId)
                .put("agentId", agentId)
                .put("workspacePath", workspacePath)
                .put("configId", configId)
                .put("value", value)
                .putSessionBinding(sessionId, sessionResumable),
            onEvent = { event ->
                if (event.optString("type") == "chat.session") {
                    mainHandler.post { onSession(event.optString("sessionId"), event.optBoolean("resumable")) }
                }
            },
        )
    }

    suspend fun refreshConfigOptions(
        machine: Machine,
        chatId: String,
        agentId: String,
        workspacePath: String,
        sessionId: String? = null,
        sessionResumable: Boolean = false,
        onSession: (String, Boolean) -> Unit = { _, _ -> },
    ): BridgeSendResult<List<ChatMessage>> {
        return sendBridgeMessage(
            machine,
            JSONObject()
                .put("type", "session.refreshConfigOptions")
                .put("chatId", chatId)
                .put("agentId", agentId)
                .put("workspacePath", workspacePath)
                .putSessionBinding(sessionId, sessionResumable),
            onEvent = { event ->
                if (event.optString("type") == "chat.session") {
                    mainHandler.post { onSession(event.optString("sessionId"), event.optBoolean("resumable")) }
                }
            },
            allowPartialOnFailure = true,
        )
    }

    fun openChatConnection(
        machine: Machine,
        chatId: String,
        agentId: String,
        workspacePath: String,
        lastEventId: Int,
        lastEventGeneration: String? = null,
        sessionId: String? = null,
        sessionResumable: Boolean = false,
        queuedPrompts: List<QueuedPrompt> = emptyList(),
        onMessage: (ChatMessage, Boolean) -> Unit = { _, _ -> },
        onApproval: (BridgeApprovalRequest, Boolean) -> Unit = { _, _ -> },
        onStatus: (String, Int?, Int, String, Boolean) -> Unit = { _, _, _, _, _ -> },
        onPromptAccepted: (String, String, String, Boolean) -> Unit = { _, _, _, _ -> },
        onPromptStarted: (String, String, Boolean) -> Unit = { _, _, _ -> },
        onOperationDone: (String, String, String, Int, Boolean) -> Unit = { _, _, _, _, _ -> },
        onSession: (String, Boolean, Boolean) -> Unit = { _, _, _ -> },
        onEventId: (Int) -> Unit = {},
        onEventGeneration: (String, Boolean) -> Unit = { _, _ -> },
        onResyncRequired: () -> Unit = {},
        onFailure: (Throwable) -> Unit = {},
        onApprovalSnapshot: (List<BridgeApprovalRequest>) -> Unit = {},
        onApprovalResolved: (String, String, Long) -> Unit = { _, _, _ -> },
        chatTitle: String? = null,
        initialMessages: List<ChatMessage> = emptyList(),
        onHistoryCapability: (Boolean) -> Unit = {},
        onPromptImage: (String, String, ImageAttachment) -> Unit = { _, _, _ -> },
        onDeleted: () -> Unit = {},
        onTitle: (JSONObject) -> Unit = {},
        onActivity: (Boolean, Int) -> Unit = { _, _ -> },
    ): ChatConnection {
        val requestBuilder = Request.Builder().url(toWebSocketUrl(machine.endpoint, machine.deviceToken))
        machine.connectionHeaders.forEach { (name, value) ->
            requestBuilder.addHeader(name, value)
        }
        var socket: WebSocket? = null
        val sendLock = Any()
        val pendingPayloads = mutableListOf<JSONObject>()
        var socketReady = false
        var attachReplayBoundary: Int? = null
        val intentionallyClosed = AtomicBoolean(false)
        val terminationNotified = AtomicBoolean(false)
        val toolReducer = ToolStreamReducer(initialMessages)
        lateinit var attachTimeout: Runnable
        fun notifyConnectionFailure(error: Throwable) {
            mainHandler.removeCallbacks(attachTimeout)
            synchronized(sendLock) {
                socketReady = false
            }
            if (!intentionallyClosed.get() && terminationNotified.compareAndSet(false, true)) {
                mainHandler.post {
                    if (!intentionallyClosed.get()) onFailure(error.withReadableMessage())
                }
            }
        }
        attachTimeout = Runnable {
            notifyConnectionFailure(IOException("Bridge did not confirm chat status in time. Reconnecting."))
            socket?.cancel()
        }
        val pump = ChatEventPump(
            schedule = { mainHandler.postDelayed(it, 32) },
            apply = applyEvent,
            checkpoint = { if (!intentionallyClosed.get()) onEventId(it) },
            deliver = { message, replay -> if (!intentionallyClosed.get()) onMessage(message, replay) },
            failed = ::notifyConnectionFailure,
            ready = readyForEvent,
        )
        val connection = ChatConnection(chatId = chatId) { payload ->
            if (intentionallyClosed.get()) false else try {
                sendExecutor.execute {
                    try {
                        beforeSend()
                        synchronized(sendLock) {
                            if (!intentionallyClosed.get()) {
                                if (socketReady) {
                                    check(socket?.send(payload.toString()) == true) { "Could not send chat request" }
                                } else {
                                    check(pendingPayloads.size < 128) { "Chat send queue is full" }
                                    pendingPayloads.add(payload)
                                }
                            }
                        }
                    } catch (error: Exception) {
                        notifyConnectionFailure(error)
                        socket?.cancel()
                    }
                }
                true
            } catch (error: java.util.concurrent.RejectedExecutionException) {
                notifyConnectionFailure(error)
                false
            }
        }
        mainHandler.postDelayed(attachTimeout, SESSION_TIMEOUT_MS)
        socket = webSocketClient.newWebSocket(
            requestBuilder.build(),
            object : WebSocketListener() {
                override fun onOpen(webSocket: WebSocket, response: Response) {
                    try {
                        beforeSend()
                    } catch (error: Exception) {
                        notifyConnectionFailure(error)
                        webSocket.cancel()
                        return
                    }
                    synchronized(sendLock) {
                        if (intentionallyClosed.get()) {
                            webSocket.cancel()
                            return
                        }
                        webSocket.send(
                            JSONObject()
                                .put("type", "chat.attach")
                                .put("chatId", chatId)
                                .put("chatTitle", chatTitle?.take(256))
                                .put("agentId", agentId)
                                .put("workspacePath", workspacePath)
                                .put("lastEventId", lastEventId)
                                .apply {
                                    if (lastEventGeneration != null) {
                                        put("lastEventGeneration", lastEventGeneration)
                                    }
                                }
                                .putSessionBinding(sessionId, sessionResumable)
                                .toString(),
                        )
                        val pendingRemovals = pendingPayloads.filter {
                            it.optString("type") == "chat.prompt.remove"
                        }
                        val pendingMessages = pendingPayloads.filterNot {
                            it.optString("type") == "chat.prompt.remove"
                        }
                        queuedPrompts.filter { it.removing }.forEach { queued ->
                            webSocket.send(
                                JSONObject()
                                    .put("type", "chat.prompt.remove")
                                    .put("chatId", chatId)
                                    .put("operationId", queued.operationId)
                                    .toString(),
                            )
                        }
                        pendingRemovals.forEach { pending -> webSocket.send(pending.toString()) }
                        queuedPrompts.filterNot { it.removing }.forEach { queued ->
                            webSocket.send(
                                JSONObject()
                                    .put("type", "chat.prompt")
                                    .put("operationId", queued.operationId)
                                    .put("chatId", chatId)
                                    .put("agentId", agentId)
                                    .put("workspacePath", workspacePath)
                                    .put("content", queued.text)
                                    .put("image", queued.image?.toJson())
                                    .putSessionBinding(sessionId, sessionResumable)
                                    .toString(),
                            )
                        }
                        pendingMessages.forEach { pending -> webSocket.send(pending.toString()) }
                        socketReady = true
                        pendingPayloads.clear()
                    }
                }

                override fun onMessage(webSocket: WebSocket, text: String) {
                    if (intentionallyClosed.get()) return
                    val event = runCatching { JSONObject(text) }.getOrNull() ?: return
                    if (event.optString("chatId") == chatId &&
                        (event.optString("type") == "chat.deleted" ||
                            (event.optString("type") == "bridge.error" && event.optString("code") == "DELETED"))) {
                        mainHandler.post { if (!intentionallyClosed.get()) onDeleted() }
                        return
                    }
                    val image = try {
                        val source = if (event.optString("type") == "session/update") event.optJSONObject("update") ?: event else event
                        if (source.has("image") && !source.isNull("image")) ImageAttachment.fromJson(source.getJSONObject("image")) else null
                    } catch (_: IllegalArgumentException) {
                        notifyConnectionFailure(bridgeConnectionFailure())
                        webSocket.cancel()
                        return
                    } catch (_: org.json.JSONException) {
                        notifyConnectionFailure(bridgeConnectionFailure())
                        webSocket.cancel()
                        return
                    }
                    val eventId = event.optInt("eventId", -1)
                    val replayBoundary = attachReplayBoundary
                    val isReplay = replayBoundary != null && eventId in 0..replayBoundary
                    fun postApplied(action: () -> Unit = {}) {
                        pump.event(eventId, text.length * 2) { if (!intentionallyClosed.get()) action() }
                    }
                    when (event.optString("type")) {
                        "bridge.accepted", "bridge.heartbeat" -> if (eventId >= 0) postApplied()
                        "chat.attached" -> {
                            val latestEventId = event.optInt("latestEventId", 0)
                            attachReplayBoundary = latestEventId
                            val eventGeneration = event.optString("eventGeneration")
                            val checkpointReset = event.optBoolean(
                                "checkpointReset",
                                latestEventId < lastEventId ||
                                    (lastEventGeneration != null && eventGeneration != lastEventGeneration),
                            )
                            if (eventGeneration.isNotBlank()) {
                                pump.event(-1, text.length * 2) {
                                    if (!intentionallyClosed.get()) onEventGeneration(eventGeneration, checkpointReset)
                                }
                            }
                        }
                        "operation.accepted" -> if (event.optString("operationType") == "chat.prompt") {
                            postApplied {
                                if (image != null) onPromptImage(event.optString("operationId"), event.optString("content"), image)
                                onPromptAccepted(
                                    event.optString("operationId"),
                                    event.optString("state"),
                                    event.optString("content"),
                                    isReplay,
                                )
                            }
                        } else {
                            postApplied()
                        }
                        "operation.started" -> {
                            postApplied {
                                if (image != null) onPromptImage(event.optString("operationId"), event.optString("content"), image)
                                onPromptStarted(event.optString("operationId"), event.optString("content"), isReplay)
                            }
                        }
                        "operation.delivered" -> postApplied {
                            onPromptAccepted(event.optString("operationId"), event.optString("status"), event.optString("content"), isReplay)
                        }
                        "operation.done", "operation.background" -> {
                            if (event.optString("operationType") == "chat.prompt" &&
                                event.optString("status") in setOf("completed", "failed")
                            ) toolReducer.finishTurn(event.optString("operationId"))
                            postApplied {
                                onOperationDone(
                                    event.optString("operationType"),
                                    event.optString("status"),
                                    event.optString("operationId"),
                                    event.optInt("queueRemaining", 0),
                                    isReplay,
                                )
                            }
                        }
                        "chat.activity" -> postApplied {
                            onActivity(event.optBoolean("backgroundWork"), event.optInt("scheduledTasks"))
                        }
                        "chat.status" -> {
                            val isSnapshot = event.optBoolean(
                                "snapshot",
                                replayBoundary != null && eventId > replayBoundary,
                            )
                            if (isSnapshot) {
                                mainHandler.removeCallbacks(attachTimeout)
                                attachReplayBoundary = null
                            }
                            postApplied {
                                if (event.has("chatTitle")) onTitle(event)
                                if (event.has("backgroundWork")) {
                                    onActivity(event.optBoolean("backgroundWork"), event.optInt("scheduledTasks"))
                                }
                                onStatus(
                                    event.optString("status"),
                                    eventId.takeIf { it >= 0 },
                                    event.optInt("queuedCount", 0),
                                    event.optString("operationId"),
                                    isSnapshot,
                                )
                            }
                        }
                        "chat.session" -> postApplied {
                            if (event.has("chatTitle")) onTitle(event)
                            onSession(event.optString("sessionId"), event.optBoolean("resumable"), isReplay)
                            (event.opt("historyReplaySupported") as? Boolean)?.let(onHistoryCapability)
                        }
                        "chat.title" -> postApplied {
                            if (event.optString("chatId") == chatId) onTitle(event)
                        }
                        "chat.resyncRequired" -> postApplied { onResyncRequired() }
                        "approval.requested" -> {
                            val request = event.toBridgeApprovalRequest()
                            postApplied { if (request != null) onApproval(request, isReplay) }
                        }
                        "approval.snapshot" -> {
                            val approvals = runCatching { event.toApprovalSnapshot() }.getOrElse {
                                notifyConnectionFailure(bridgeConnectionFailure())
                                webSocket.cancel()
                                return
                            }
                            postApplied { onApprovalSnapshot(approvals) }
                        }
                        "approval.resolved" -> postApplied {
                            onApprovalResolved(
                                event.optString("approvalId"),
                                event.optString("status"),
                                event.optLong("decidedAt", 0),
                            )
                        }
                        else -> {
                            val message = parseBridgeMessage(event.toString()).message
                            if (message != null) {
                                val prepared = toolReducer.reduce(message)
                                val weight = maxOf(text.length.toLong(), prepared.text.length.toLong() + (prepared.details?.length ?: 0))
                                pump.message(eventId, isReplay, prepared, (weight * 2).coerceAtMost(Int.MAX_VALUE.toLong()).toInt())
                            } else postApplied()
                        }
                    }
                }

                override fun onFailure(webSocket: WebSocket, t: Throwable, response: Response?) {
                    notifyConnectionFailure(t.asConnectionFailure(response?.code))
                }

                override fun onClosing(webSocket: WebSocket, code: Int, reason: String) {
                    webSocket.close(code, reason)
                    notifyConnectionFailure(bridgeConnectionFailure())
                }

                override fun onClosed(webSocket: WebSocket, code: Int, reason: String) {
                    notifyConnectionFailure(bridgeConnectionFailure())
                }
            },
        )
        connection.setCloseHandler {
            intentionallyClosed.set(true)
            mainHandler.removeCallbacks(attachTimeout)
            pump.close()
            synchronized(sendLock) {
                socketReady = false
                pendingPayloads.clear()
                socket?.cancel()
            }
        }
        return connection
    }

    private fun getJson(endpoint: String, path: String, headers: Map<String, String>): JSONObject {
        val connection = URL(toHttpBase(endpoint) + path).openConnection() as HttpURLConnection
        connection.requestMethod = "GET"
        connection.connectTimeout = TIMEOUT_MS
        connection.readTimeout = TIMEOUT_MS
        connection.instanceFollowRedirects = false
        connection.setConnectionHeaders(resolveAccountHeaders(endpoint, headers))
        return connection.useJsonResponse()
    }

    private fun postJson(endpoint: String, path: String, headers: Map<String, String>, body: JSONObject): JSONObject {
        val connection = URL(toHttpBase(endpoint) + path).openConnection() as HttpURLConnection
        connection.requestMethod = "POST"
        connection.connectTimeout = TIMEOUT_MS
        connection.readTimeout = TIMEOUT_MS
        connection.doOutput = true
        connection.instanceFollowRedirects = false
        connection.setRequestProperty("Content-Type", "application/json; charset=utf-8")
        connection.setConnectionHeaders(if (path == "/pairing/redeem") headers else resolveAccountHeaders(endpoint, headers))
        connection.outputStream.use { stream ->
            stream.write(body.toString().toByteArray(Charsets.UTF_8))
        }
        return connection.useJsonResponse()
    }

    private suspend fun sendBridgeMessage(
        machine: Machine,
        payload: JSONObject,
        onMessage: (ChatMessage) -> Unit = {},
        onApproval: (BridgeApprovalRequest) -> Unit = {},
        onEvent: (JSONObject) -> Unit = {},
        allowPartialOnFailure: Boolean = false,
    ): BridgeSendResult<List<ChatMessage>> {
        return sendRawBridgeMessage(machine, payload, allowPartialOnFailure = allowPartialOnFailure) { event ->
            onEvent(event)
            if (event.optString("type") == "approval.requested") {
                event.toBridgeApprovalRequest()?.let { request ->
                    mainHandler.post { onApproval(request) }
                }
            } else {
                parseBridgeMessage(event.toString()).message?.let { message ->
                    mainHandler.post { onMessage(message) }
                }
            }
        }.map { events ->
            val messages = mutableListOf<ChatMessage>()
            events.forEach { event ->
                if (event.optString("type") != "approval.requested") {
                    parseBridgeMessage(event.toString()).message?.let { message ->
                        mergeStreamingMessage(messages, message)
                    }
                }
            }
            messages.toList()
        }
    }

    private suspend fun sendRawBridgeMessage(
        machine: Machine,
        payload: JSONObject,
        allowPartialOnFailure: Boolean = false,
        maxResponseBytes: Int = Int.MAX_VALUE,
        onEvent: (JSONObject) -> Unit = {},
    ): BridgeSendResult<List<JSONObject>> {
        if (payload.optString("type").startsWith("session.")) {
            return withTimeoutOrNull(SESSION_TIMEOUT_MS) {
                exchangeBridgeMessage(machine, payload, allowPartialOnFailure, maxResponseBytes, onEvent)
            } ?: BridgeSendResult(Result.failure(IOException("Session request timed out. Reconnect and retry.")))
        }
        return exchangeBridgeMessage(machine, payload, allowPartialOnFailure, maxResponseBytes, onEvent)
    }

    private suspend fun exchangeBridgeMessage(
        machine: Machine,
        payload: JSONObject,
        allowPartialOnFailure: Boolean,
        maxResponseBytes: Int,
        onEvent: (JSONObject) -> Unit,
    ): BridgeSendResult<List<JSONObject>> {
        try {
            withContext(Dispatchers.IO) { beforeSend() }
        } catch (error: Exception) {
            if (error is kotlinx.coroutines.CancellationException) throw error
            return BridgeSendResult(Result.failure(error))
        }
        return suspendCancellableCoroutine { continuation ->
            val requestBuilder = Request.Builder().url(toWebSocketUrl(machine.endpoint, machine.deviceToken))
            machine.connectionHeaders.forEach { (name, value) ->
                requestBuilder.addHeader(name, value)
            }
            val events = mutableListOf<JSONObject>()
            var responseBytes = 0L
            var accepted = false

            fun completeWithPartialOrFailure(t: Throwable) {
                if (!continuation.isActive) return
                if (allowPartialOnFailure && (accepted || events.isNotEmpty())) {
                    continuation.resume(BridgeSendResult(Result.success(events.toList()), accepted = accepted))
                } else {
                    continuation.resume(BridgeSendResult(Result.failure(t.withReadableMessage()), accepted = accepted))
                }
            }

            fun completeOnClose() {
                if (!continuation.isActive) return
                if (allowPartialOnFailure && (accepted || events.isNotEmpty())) {
                    continuation.resume(BridgeSendResult(Result.success(events.toList()), accepted = accepted))
                } else {
                    continuation.resume(BridgeSendResult(Result.failure(IOException("WebSocket closed before bridge.done")), accepted = accepted))
                }
            }

            var socket: WebSocket? = null
            socket = webSocketClient.newWebSocket(
                requestBuilder.build(),
                object : WebSocketListener() {
                    override fun onOpen(webSocket: WebSocket, response: Response) {
                        webSocket.send(payload.toString())
                    }

                    override fun onMessage(webSocket: WebSocket, text: String) {
                        responseBytes += text.toByteArray(Charsets.UTF_8).size
                        if (responseBytes > maxResponseBytes) {
                            completeWithPartialOrFailure(IOException("Bridge response exceeds the control response limit. Use pagination."))
                            webSocket.cancel()
                            return
                        }
                        val json = runCatching { JSONObject(text) }.getOrNull()
                        if (json?.optString("type") == "bridge.accepted") {
                            accepted = true
                            return
                        }
                        if (json?.optString("type") == "bridge.heartbeat") {
                            return
                        }
                        if (json?.optString("type") == "bridge.done") {
                            if (continuation.isActive) {
                                continuation.resume(BridgeSendResult(Result.success(events.toList()), accepted = accepted))
                            }
                            webSocket.close(1000, "done")
                            return
                        }
                        val event = json ?: JSONObject().put("type", "bridge.text").put("text", text)
                        events.add(event)
                        onEvent(event)
                    }

                    override fun onFailure(webSocket: WebSocket, t: Throwable, response: Response?) {
                        completeWithPartialOrFailure(t.asConnectionFailure(response?.code))
                    }

                    override fun onClosing(webSocket: WebSocket, code: Int, reason: String) {
                        webSocket.close(1000, null)
                        completeOnClose()
                    }

                    override fun onClosed(webSocket: WebSocket, code: Int, reason: String) {
                        completeOnClose()
                    }
                },
            )
            continuation.invokeOnCancellation {
                socket?.cancel()
            }
        }
    }

    private fun HttpURLConnection.setConnectionHeaders(headers: Map<String, String>) {
        headers.forEach { (name, value) ->
            setRequestProperty(name, value)
        }
    }

    private fun Throwable.asConnectionFailure(httpStatus: Int?): BridgeConnectionException =
        if (this is TunnelLoginRequired) BridgeConnectionException(
            BridgeConnectionFailureCategory.Authentication, message ?: "Sign in again from Machines.",
        ) else bridgeConnectionFailure(httpStatus)

    private fun resolveAccountHeaders(endpoint: String, headers: Map<String, String>): Map<String, String> = try {
        accountHeaders?.invoke(endpoint, headers) ?: headers
    } catch (_: org.json.JSONException) {
        throw IOException("The account service returned invalid tunnel credentials.")
    } catch (_: IllegalArgumentException) {
        throw IOException("The account service returned an unsupported tunnel address.")
    } catch (_: IllegalStateException) {
        throw IOException("The account credentials could not be saved securely.")
    }

    private fun HttpURLConnection.useJsonResponse(): JSONObject {
        return try {
            val status = responseCode
            val stream = if (status in 200..299) inputStream else errorStream
            val text = stream?.bufferedReader()?.use { it.readText() }.orEmpty()
            if (status !in 200..299) {
                throw IOException("Bridge returned HTTP $status: $text")
            }
            JSONObject(text)
        } finally {
            disconnect()
        }
    }

    private fun toHttpBase(endpoint: String): String {
        return when {
            endpoint.startsWith("ws://") -> "http://" + endpoint.removePrefix("ws://")
            endpoint.startsWith("wss://") -> "https://" + endpoint.removePrefix("wss://")
            else -> endpoint.trimEnd('/')
        }.trimEnd('/')
    }

    private fun toWebSocketUrl(endpoint: String, token: String): String {
        val encodedToken = URLEncoder.encode(token, Charsets.UTF_8.name())
        return endpoint.trimEnd('/') + "/ws?token=" + encodedToken
    }

    private fun parseBridgeMessage(text: String): ParsedBridgeMessage {
        val json = runCatching { JSONObject(text) }.getOrNull()
            ?: return ParsedBridgeMessage(message = ChatMessage(MessageRole.Agent, text, System.currentTimeMillis()))
        if (json.optString("type") == "bridge.done") {
            return ParsedBridgeMessage(done = true)
        }
        if (json.optString("type") in setOf(
                "bridge.accepted",
                "bridge.heartbeat",
                "chat.attached",
                "chat.status",
                "chat.session",
                "chat.title",
                "operation.accepted",
                "operation.started",
                "operation.delivered",
                "operation.done",
                "approval.snapshot",
                "approval.resolved",
            )
        ) {
            return ParsedBridgeMessage()
        }

        val update = json.optJSONObject("update")
        if (json.optString("type") == "session/update" && update != null) {
            return ParsedBridgeMessage(
                message = update.toChatMessage()?.copy(
                    operationId = (json.opt("operationId") as? String)?.takeIf { it.isNotBlank() },
                ),
            )
        }

        return ParsedBridgeMessage(
            message = ChatMessage(
                role = MessageRole.Agent,
                text = json.toString(),
                timestampMillis = System.currentTimeMillis(),
                kind = ChatMessageKind.Activity,
                title = json.optString("type", "Bridge event"),
                details = json.toString(2),
                operationId = (json.opt("operationId") as? String)?.takeIf { it.isNotBlank() },
            ),
        )
    }

    private fun JSONObject.toChatMessage(): ChatMessage? {
        val sessionUpdate = optString("sessionUpdate")
        return when (sessionUpdate) {
            "usage_update" -> null
            "agentlink_background_tasks" -> ChatMessage(
                role = MessageRole.System,
                text = "Background tasks: ${optJSONArray("tasks")?.length() ?: 0}",
                timestampMillis = System.currentTimeMillis(),
                kind = ChatMessageKind.Activity,
                title = "Background tasks",
                details = toString(),
                activityId = "agentlink_background_tasks",
            )
            "config_option_update" -> {
                ChatMessage(
                    role = MessageRole.System,
                    text = "Config updated",
                    timestampMillis = System.currentTimeMillis(),
                    kind = ChatMessageKind.ConfigUpdate,
                    details = optJSONArray("configOptions")?.toString().orEmpty(),
                    activityId = "config_options",
                )
            }

            "available_commands_update" -> {
                ChatMessage(
                    role = MessageRole.System,
                    text = "Commands updated",
                    timestampMillis = System.currentTimeMillis(),
                    kind = ChatMessageKind.CommandUpdate,
                    details = optJSONArray("availableCommands")?.toString().orEmpty(),
                    activityId = "available_commands",
                )
            }
            "plan" -> toAgentPlanMessage(System.currentTimeMillis())
            "user_message_chunk" -> {
                val content = optJSONObject("content")
                val text = content?.optString("text").orEmpty().ifBlank { optString("text") }
                val image = optJSONObject("image")?.let(ImageAttachment::fromJson)
                if (text.isBlank() && image == null) return null
                ChatMessage(
                    role = MessageRole.User,
                    text = text,
                    image = image,
                    timestampMillis = System.currentTimeMillis(),
                    activityId = optString("messageId").ifBlank { "user_message" },
                )
            }
            "tool_call", "tool_call_update" -> toToolActivity(System.currentTimeMillis())
            "agent_message_chunk" -> {
                val content = optJSONObject("content")
                val text = content?.optString("text").orEmpty().ifBlank { optString("text") }
                if (text.isBlank()) return null
                ChatMessage(
                    role = MessageRole.Agent,
                    text = text,
                    timestampMillis = System.currentTimeMillis(),
                    activityId = optString("messageId").ifBlank { "agent_message" },
                )
            }
            "agent_thought_chunk" -> {
                val content = optJSONObject("content")
                val text = content?.optString("text").orEmpty().ifBlank { optString("text") }
                if (text.isBlank()) return null
                ChatMessage(
                    role = MessageRole.Agent,
                    text = "Thinking",
                    timestampMillis = System.currentTimeMillis(),
                    kind = ChatMessageKind.Activity,
                    title = "Thought",
                    details = text,
                    activityId = optString("messageId").ifBlank { "agent_thought" },
                )
            }
            else -> ChatMessage(
                role = MessageRole.Agent,
                text = sessionUpdate.ifBlank { "Agent update" },
                timestampMillis = System.currentTimeMillis(),
                kind = ChatMessageKind.Activity,
                title = sessionUpdate.ifBlank { "Agent update" },
                details = toString(2),
            )
        }
    }

    private fun mergeStreamingMessage(messages: MutableList<ChatMessage>, message: ChatMessage) {
        val streamId = message.activityId
        if (streamId == null) {
            messages.add(message)
            return
        }

        val existingIndex = if (message.kind == ChatMessageKind.Message) {
            messages.indexOfLast {
                it.activityId == streamId &&
                    (message.operationId == null || it.operationId == message.operationId)
            }
        } else {
            messages.indexOfFirst { it.activityId == streamId }
        }
        if (existingIndex < 0) {
            messages.add(message)
            return
        }
        if (message.kind == ChatMessageKind.Message && existingIndex != messages.lastIndex) {
            messages.add(message)
            return
        }

        val existing = messages[existingIndex]
        messages[existingIndex] = when {
            message.kind == ChatMessageKind.Activity && existing.kind == ChatMessageKind.Activity -> {
                if (existing.title == "Thought" && message.title == "Thought") {
                    existing.copy(details = listOfNotNull(existing.details, message.details).joinToString(""))
                } else {
                    mergeToolActivity(existing, message)
                }
            }
            message.kind == ChatMessageKind.Message && existing.kind == ChatMessageKind.Message -> {
                existing.copy(
                    text = existing.text + message.text,
                    operationId = message.operationId ?: existing.operationId,
                )
            }
            else -> message
        }
    }

    private fun JSONArray.toAgents(): List<Agent> {
        return List(length()) { index ->
            val item = getJSONObject(index)
            Agent(
                id = item.getString("id"),
                displayName = item.getString("displayName"),
                status = item.getString("status"),
                statusMessage = item.optString("statusMessage").ifBlank { null },
            )
        }
    }

    private fun JSONArray.toWorkspaces(): List<Workspace> {
        return List(length()) { index ->
            val item = getJSONObject(index)
            Workspace(
                id = item.getString("id"),
                displayName = item.getString("displayName"),
                absolutePath = item.getString("absolutePath"),
            )
        }
    }

    private fun JSONArray.toSessionInfos(): List<AgentSessionInfo> {
        return List(length()) { index ->
            val item = getJSONObject(index)
            AgentSessionInfo(
                sessionId = item.getString("sessionId"),
                title = item.optString("title").ifBlank { null },
                cwd = item.optString("cwd").ifBlank { null },
                updatedAt = item.optString("updatedAt").ifBlank { null },
                historyReplaySupported = item.optBoolean("historyReplaySupported", true),
            )
        }
    }

    private companion object {
        const val TIMEOUT_MS = 10_000
        const val SESSION_TIMEOUT_MS = 240_000L
    }
}

private fun JSONObject.putSessionBinding(sessionId: String?, resumable: Boolean): JSONObject {
    if (!sessionId.isNullOrBlank()) {
        put("sessionId", sessionId)
        put("sessionResumable", resumable)
    }
    return this
}

class ChatConnection internal constructor(
    val chatId: String,
    private val sendJson: (JSONObject) -> Boolean,
) {
    private var closeHandler: (() -> Unit)? = null

    fun sendPrompt(
        operationId: String,
        agentId: String,
        workspacePath: String,
        text: String,
        sessionId: String?,
        sessionResumable: Boolean,
        image: ImageAttachment? = null,
    ): Boolean {
        return sendJson(
            JSONObject()
                .put("type", "chat.prompt")
                .put("operationId", operationId)
                .put("chatId", chatId)
                .put("agentId", agentId)
                .put("workspacePath", workspacePath)
                .put("content", text)
                .put("image", image?.toJson())
                .putSessionBinding(sessionId, sessionResumable),
        )
    }

    fun removeQueuedPrompt(operationId: String): Boolean {
        return sendJson(
            JSONObject()
                .put("type", "chat.prompt.remove")
                .put("chatId", chatId)
                .put("operationId", operationId),
        )
    }

    fun close() {
        closeHandler?.invoke()
    }

    internal fun setCloseHandler(handler: () -> Unit) {
        closeHandler = handler
    }
}

data class BridgeSendResult<T>(
    val result: Result<T>,
    val accepted: Boolean = false,
)

private suspend fun <T, R> BridgeSendResult<T>.map(transform: (T) -> R): BridgeSendResult<R> =
    withContext(Dispatchers.Default) {
        BridgeSendResult(result.mapCatching(transform), accepted = accepted)
    }

private fun Throwable.withReadableMessage(): Throwable {
    val readable = message ?: localizedMessage ?: javaClass.simpleName.ifBlank { "WebSocket connection failed" }
    return if (message.isNullOrBlank()) IOException(readable, this) else this
}

private data class ParsedBridgeMessage(
    val message: ChatMessage? = null,
    val done: Boolean = false,
)
