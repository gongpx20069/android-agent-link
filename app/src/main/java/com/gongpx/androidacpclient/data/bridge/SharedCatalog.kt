package com.gongpx.androidacpclient.data.bridge

import com.gongpx.androidacpclient.data.model.Chat
import com.gongpx.androidacpclient.data.model.Machine
import org.json.JSONObject

/** Follow every catalog page before deciding whether a legacy local chat needs registration. */
suspend fun BridgeClient.listSharedChats(machine: Machine): List<JSONObject> =
    kotlinx.coroutines.withTimeout(30_000) {
        val chats = linkedMapOf<String, JSONObject>()
        var offset = 0
        var pages = 0
        while (true) {
            check(++pages <= 100) { "Shared catalog exceeds 100 pages." }
            val result = controlRequest(machine, "chat.list", JSONObject()
                .put("offset", offset).put("limit", 100).put("includeDeleted", true))
            check(result.optString("status") == "ok") { "Shared catalog is unavailable." }
            val data = result.getJSONObject("data")
            val rows = data.getJSONArray("chats")
            for (index in 0 until rows.length()) {
                val row = rows.getJSONObject(index)
                chats[row.getString("chatId")] = row
            }
            if (!data.optBoolean("hasMore")) break
            val next = data.getInt("nextOffset")
            check(next > offset) { "Shared catalog pagination did not advance." }
            offset = next
        }
        chats.values.toList()
    }

internal fun Chat.hasUnappliedCatalogEvents(remote: JSONObject): Boolean {
    val generation = remote.optString("eventGeneration").takeIf { it.isNotBlank() }
    return (generation != null && generation != bridgeEventGeneration) ||
        remote.optLong("revision", 0) > lastBridgeEventId
}

/** Preserve cached history and replay cursors; remote identity/binding is authoritative. */
fun mergeSharedChat(machine: Machine, remote: JSONObject, local: Chat?): Chat {
    require(!remote.optBoolean("deleted")) { "A deleted shared chat cannot be imported." }
    val id = remote.getString("chatId")
    require(id.isNotBlank() && id.length <= 256)
    require(local == null || (local.id == id && local.machineId == machine.id)) {
        "Shared chat identity collides with another machine."
    }

    val path = remote.getString("workspacePath")
    require(path.isNotBlank())
    val workspaceId = remote.getString("workspaceId")
    val agentId = remote.getString("agentId")
    val base = local ?: Chat(
        id = id, title = remote.optString("chatTitle", id),
        machineId = machine.id, machineName = machine.displayName,
        workspaceId = workspaceId, workspaceName = workspaceId, workspacePath = path,
        agentId = agentId, agentName = agentId, createdAtMillis = System.currentTimeMillis(),
    )
    return base.applySharedTitle(remote).copy(
        workspaceId = workspaceId, workspacePath = path,
        workspaceName = machine.workspaces.firstOrNull { it.id == workspaceId }?.displayName ?: workspaceId,
        agentId = agentId, agentName = machine.agents.firstOrNull { it.id == agentId }?.displayName ?: agentId,
        acpSessionId = remote.opt("sessionId") as? String,
        acpSessionResumable = remote.optBoolean("sessionResumable"),
        historyReplaySupported = remote.optBoolean("historyReplaySupported", base.historyReplaySupported),
        agentStatus = remote.optString("status", base.agentStatus),
        backgroundWork = remote.optBoolean("backgroundWork"),
        scheduledTasks = remote.optInt("scheduledTasks"),
    )
}

/** Catalog replies and replay may arrive after a newer live rename. */
fun Chat.applySharedTitle(remote: JSONObject): Chat {
    val name = remote.opt("chatTitle") as? String ?: return this
    require(remote.optString("chatId") == id && name.isNotBlank() && name.length <= 256) {
        "Invalid shared chat title."
    }
    val generation = (remote.opt("titleGeneration") as? String)?.takeIf { it.isNotBlank() }
    val revision = remote.optLong("titleRevision", 0)
    require(revision >= 0) { "Invalid shared title revision." }
    if (generation == null && titleGeneration != null) return this
    if (generation == titleGeneration && revision < titleRevision) return this
    return copy(title = name, titleRevision = revision, titleGeneration = generation)
}

suspend fun BridgeClient.renameSharedChat(machine: Machine, chat: Chat, title: String): JSONObject {
    val result = controlRequest(machine, "chat.rename", JSONObject()
        .put("chatId", chat.id).put("title", title)
        .put("expectedSessionId", chat.acpSessionId ?: JSONObject.NULL))
    check(result.optString("status") == "ok") {
        result.optString("message", "Rename is unavailable. Update the computer Bridge and reconnect.")
    }
    val remote = result.getJSONObject("data").getJSONObject("chat")
    check(remote.optString("chatId") == chat.id && remote.optString("chatTitle") == title.trim() &&
        remote.optLong("titleRevision") > 0 && remote.optString("titleGeneration").isNotBlank()) {
        "Bridge did not confirm this rename. Refresh before retrying."
    }
    return remote
}

suspend fun BridgeClient.deleteSharedChat(machine: Machine, chatId: String) {
    val result = controlRequest(machine, "chat.delete", JSONObject().put("chatId", chatId))
    check(result.optString("status") == "ok") {
        result.optString("message", "Shared deletion is unavailable. Update the computer Bridge and reconnect.")
    }
    val data = result.getJSONObject("data")
    check(data.optString("chatId") == chatId && data.optBoolean("deleted")) {
        "Bridge did not confirm deletion of this chat. Refresh its status before retrying."
    }
}
