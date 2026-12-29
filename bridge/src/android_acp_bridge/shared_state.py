"""Bridge-owned catalog and bounded event journal shared by all control surfaces."""
from __future__ import annotations

import hashlib
import json
import os
import secrets
import sqlite3
import threading
import time
import weakref
from pathlib import Path
from typing import Any

from .device_tokens import DeviceTokenStore


class ControlError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def required_text(value: Any, name: str, limit: int = 1024) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > limit or "\x00" in value:
        raise ControlError("INVALID_ARGS", f"{name} must be nonempty text of at most {limit} characters.")
    return value


def prompt_digest(text: str, image: dict[str, Any] | None = None) -> str:
    if image is None:
        return hashlib.sha256(text.encode()).hexdigest()
    return hashlib.sha256(json.dumps([text, image["id"]], separators=(",", ":")).encode()).hexdigest()


def chat_title(value: Any) -> str:
    raw = required_text(value, "title", 256)
    if any(ord(c) < 32 or 127 <= ord(c) < 160 or 0xD800 <= ord(c) <= 0xDFFF or c in "\u2028\u2029" for c in raw):
        raise ControlError("INVALID_ARGS", "title must be a single line without control characters.")
    if len(raw.encode("utf-16-le")) // 2 > 256:
        raise ControlError("INVALID_ARGS", "title must be at most 256 UTF-16 code units.")
    return raw.strip()


class SharedState:
    EVENT_LIMIT = 10000
    EVENT_BYTES = 128 * 1024
    RESULT_CHARS = 2000

    def __init__(self, path: Path | None = None) -> None:
        self.lock = threading.RLock()
        self._active_receipts: dict[str, set[str]] = {}
        if path is not None:
            path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            DeviceTokenStore._make_private(path.parent)
            if path.exists():
                DeviceTokenStore._make_private(path)
        self.db = sqlite3.connect(str(path) if path else ":memory:", check_same_thread=False)
        self._finalize = weakref.finalize(self, self.db.close)
        if path:
            DeviceTokenStore._make_private(path)
        self.db.executescript("""
            PRAGMA journal_mode=WAL;
            CREATE TABLE IF NOT EXISTS metadata(key TEXT PRIMARY KEY, value TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS workspaces(id TEXT PRIMARY KEY, path TEXT UNIQUE NOT NULL, data TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS chats(id TEXT PRIMARY KEY, data TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS events(chat TEXT NOT NULL, seq INTEGER NOT NULL, data TEXT NOT NULL,
                PRIMARY KEY(chat,seq));
            CREATE TABLE IF NOT EXISTS tasks(chat TEXT NOT NULL, id TEXT NOT NULL, data TEXT NOT NULL,
                PRIMARY KEY(chat,id));
            CREATE TABLE IF NOT EXISTS session_titles(agent TEXT NOT NULL, cwd TEXT NOT NULL,
                session TEXT NOT NULL, title TEXT NOT NULL, PRIMARY KEY(agent,cwd,session));
        """)
        with self.db:
            self.db.execute("INSERT OR IGNORE INTO metadata VALUES('generation',?)", (secrets.token_hex(16),))
            for identity, raw in self.db.execute("SELECT id,data FROM chats").fetchall():
                if json.loads(raw).get("pendingCreation"):
                    self.delete_chat(identity)
            # Process restart cannot prove that an external command stopped or completed.
            for chat in self.chats():
                if chat["status"] in {"busy", "waitingApproval"} or chat.get("backgroundWork") or chat.get("scheduledTasks"):
                    chat["status"] = "interrupted"
                    chat.update(backgroundWork=False, scheduledTasks=0)
                    self._put_chat(chat)
            for chat, identity, raw in self.db.execute("SELECT chat,id,data FROM tasks").fetchall():
                task = json.loads(raw)
                if task["state"] in {"starting", "running", "queued", "sending", "waitingApproval", "background"}:
                    task["state"] = "interrupted"
                    task["revision"] = task.get("revision", 0) + 1
                    task["updatedAt"] = int(time.time() * 1000)
                    self.db.execute("UPDATE tasks SET data=? WHERE chat=? AND id=?", (json.dumps(task), chat, identity))
        self.generation = self.db.execute("SELECT value FROM metadata WHERE key='generation'").fetchone()[0]

    def close(self) -> None:
        with self.lock:
            self._finalize()

    def workspace(self, path: str, identity: str | None = None, name: str | None = None) -> dict[str, Any]:
        key = os.path.normcase(str(Path(path).expanduser().resolve()))
        with self.lock, self.db:
            existing = self.db.execute("SELECT data FROM workspaces WHERE path=?", (key,)).fetchone()
            if existing:
                return json.loads(existing[0])
            item = {"id": identity or "ws_" + hashlib.sha256(key.encode()).hexdigest()[:24],
                    "displayName": name or Path(path).name or path, "absolutePath": path}
            self.db.execute("INSERT INTO workspaces VALUES(?,?,?)", (item["id"], key, json.dumps(item)))
            return item

    def workspaces(self) -> list[dict[str, Any]]:
        with self.lock:
            return [json.loads(row[0]) for row in self.db.execute("SELECT data FROM workspaces ORDER BY id")]

    def _put_chat(self, chat: dict[str, Any]) -> None:
        self.db.execute("INSERT OR REPLACE INTO chats VALUES(?,?)", (chat["chatId"], json.dumps(chat)))

    def register(self, payload: dict[str, Any], *, pending: bool = False) -> dict[str, Any] | None:
        identity, path = payload.get("chatId"), payload.get("workspacePath")
        if not isinstance(identity, str) or not identity or not isinstance(path, str) or not path:
            return None
        required_text(identity, "chatId", 256)
        required_text(path, "workspacePath", 4096)
        with self.lock:
            existing = self.db.execute("SELECT data FROM chats WHERE id=?", (identity,)).fetchone()
            if existing:
                if json.loads(existing[0]).get("deleted"):
                    raise ControlError("DELETED", "This shared chat was deleted. Create a new chat to resume its agent session.")
                # Old client caches may be stale. Never let an attach replace authoritative bindings.
                return json.loads(existing[0])
            workspace = self.workspace(path)
            chat = {"chatId": identity, "chatTitle": str(payload.get("chatTitle") or payload.get("title") or workspace["displayName"])[:256],
                    "workspaceId": workspace["id"], "workspacePath": path,
                    "agentId": str(payload.get("agentId") or "copilot-cli"),
                    "sessionId": payload.get("sessionId"), "sessionResumable": payload.get("sessionResumable") is True,
                    "status": "idle", "revision": 0, "humanRevision": 0, "configOptions": [],
                    "eventGeneration": self.generation,
                    "updatedAt": int(time.time() * 1000)}
            chat.update(titleRevision=0, titleGeneration=self.generation)
            if isinstance(chat["sessionId"], str):
                alias = self.session_title(chat["agentId"], path, chat["sessionId"])
                if alias is not None:
                    chat["chatTitle"] = alias
            with self.db:
                if pending:
                    chat["pendingCreation"] = True
                self._put_chat(chat)
            return chat

    def publish_chat(self, identity: str) -> dict[str, Any]:
        with self.lock, self.db:
            chat = self.chat(identity)
            chat.pop("pendingCreation", None)
            self._put_chat(chat)
            return chat

    def chat(self, identity: str) -> dict[str, Any]:
        with self.lock:
            row = self.db.execute("SELECT data FROM chats WHERE id=?", (identity,)).fetchone()
            if not row:
                raise ControlError("NOT_FOUND", "Shared chat was not found.")
            chat = json.loads(row[0])
            if chat.get("deleted"):
                raise ControlError("DELETED", "This shared chat was deleted.")
            return chat

    def is_deleted(self, identity: str) -> bool:
        with self.lock:
            row = self.db.execute("SELECT data FROM chats WHERE id=?", (identity,)).fetchone()
            return bool(row and json.loads(row[0]).get("deleted"))

    def delete_chat(self, identity: str) -> None:
        with self.lock, self.db:
            self._put_chat({"chatId": identity, "deleted": True, "updatedAt": int(time.time() * 1000)})
            for table in ("events", "tasks"):
                self.db.execute(f"DELETE FROM {table} WHERE chat=?", (identity,))
            if self.db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='images'").fetchone():
                self.db.execute("DELETE FROM images WHERE chat=?", (identity,))
            for table in ("tool_details", "tool_snapshots"):
                if self.db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone():
                    self.db.execute(f"DELETE FROM {table} WHERE chat=?", (identity,))
            self._active_receipts.pop(identity, None)

    def bind_session(self, identity: str, session: str) -> None:
        with self.lock, self.db:
            chat = self.chat(identity)
            alias = self.session_title(chat["agentId"], chat["workspacePath"], session)
            if alias is not None and alias != chat["chatTitle"]:
                chat.update(chatTitle=alias, titleRevision=chat.get("titleRevision", 0) + 1,
                            titleGeneration=self.generation)
            chat.update(sessionId=session, sessionResumable=True, status="idle",
                        humanRevision=chat["humanRevision"] + 1, updatedAt=int(time.time() * 1000))
            self._put_chat(chat)

    def session_title(self, agent: str, cwd: str, session: str) -> str | None:
        path = os.path.normcase(str(Path(cwd).expanduser().resolve()))
        with self.lock:
            row = self.db.execute("SELECT title FROM session_titles WHERE agent=? AND cwd=? AND session=?",
                                  (agent, path, session)).fetchone()
            return row[0] if row else None

    def _save_session_title(self, chat: dict[str, Any]) -> None:
        if chat.get("sessionId"):
            path = os.path.normcase(str(Path(chat["workspacePath"]).expanduser().resolve()))
            self.db.execute("INSERT OR REPLACE INTO session_titles VALUES(?,?,?,?)",
                            (chat["agentId"], path, chat["sessionId"], chat["chatTitle"]))

    def title_snapshot(self, identity: str) -> dict[str, Any]:
        chat = self.chat(identity)
        return {"type": "chat.title", "chatId": identity, "chatTitle": chat["chatTitle"],
                "titleRevision": chat.get("titleRevision", 0), "titleGeneration": self.generation}

    def chats(self, include_deleted: bool = False) -> list[dict[str, Any]]:
        with self.lock:
            return [chat for row in self.db.execute("SELECT data FROM chats ORDER BY id")
                    if not (chat := json.loads(row[0])).get("pendingCreation")
                    and (include_deleted or not chat.get("deleted"))]

    def task(self, chat: str, identity: str) -> dict[str, Any] | None:
        with self.lock:
            row = self.db.execute("SELECT data FROM tasks WHERE chat=? AND id=?", (chat, identity)).fetchone()
            return json.loads(row[0]) if row else None

    def tasks(self, chat: str) -> list[dict[str, Any]]:
        with self.lock:
            return [{key: value for key, value in json.loads(row[0]).items() if key not in {"resultText", "resultTruncated"}}
                    for row in self.db.execute(
                "SELECT data FROM tasks WHERE chat=? ORDER BY rowid DESC LIMIT 100", (chat,))]

    def task_receipt(self, chat: str, identity: str) -> dict[str, Any]:
        with self.lock:
            self.chat(chat)
            task = self.task(chat, identity)
            if task is None:
                raise ControlError("NOT_FOUND", "Task was not found. Do not resend an uncertain write.")
            return {key: task.get(key, default) for key, default in {
                "chatId": chat, "taskId": identity, "source": "unknown", "state": "unknown",
                "revision": 0, "updatedAt": 0, "resultText": "", "resultTruncated": False,
            }.items()}

    def _update_active_receipts(self, chat: str, event: dict[str, Any]) -> None:
        kind = event["type"]
        update = event.get("update", {})
        text = None
        if kind == "session/update" and update.get("sessionUpdate") == "agent_message_chunk":
            content = update.get("content")
            if isinstance(content, dict) and content.get("type") == "text" and isinstance(content.get("text"), str):
                text = content["text"]
        waiting = kind == "chat.status" and event.get("status") in {"waitingApproval", "busy"}
        if text is None and not waiting:
            return
        for identity in tuple(self._active_receipts.get(chat, ())):
            task = self.task(chat, identity)
            if task is None:
                continue
            if event.get("sessionScoped") or (
                    event.get("operationId") and event["operationId"] != task.get("batchOperationId", identity)):
                continue
            original = task.copy()
            if text is not None:
                combined = task.get("resultText", "") + text
                task["resultText"] = combined[:self.RESULT_CHARS]
                task["resultTruncated"] = task.get("resultTruncated", False) or len(combined) > self.RESULT_CHARS
            if waiting and task["state"] != "background":
                state = "waitingApproval" if event["status"] == "waitingApproval" else "running"
                if task["state"] != state:
                    task.update(state=state, revision=task.get("revision", 0) + 1, updatedAt=event["timestamp"])
            if task != original:
                self.db.execute("UPDATE tasks SET data=? WHERE chat=? AND id=?", (json.dumps(task), chat, identity))

    def append(self, chat_id: str, event: dict[str, Any]) -> None:
        with self.lock, self.db:
            if self.is_deleted(chat_id):
                return
            original = event
            raw = json.dumps(event, ensure_ascii=False)
            if len(raw.encode("utf-8")) > self.EVENT_BYTES:
                event = {key: value for key, value in event.items()
                         if key in {"type", "chatId", "operationId", "eventId", "timestamp", "status", "source"}}
                event["truncated"] = True
                event["notice"] = "Event exceeds shared journal limit; details are incomplete."
                raw = json.dumps(event)
            self.db.execute("INSERT OR REPLACE INTO events VALUES(?,?,?)", (chat_id, event["eventId"], raw))
            self.db.execute("DELETE FROM events WHERE chat=? AND seq <= ?", (chat_id, event["eventId"] - self.EVENT_LIMIT))
            try:
                chat = self.chat(chat_id)
            except ControlError:
                return
            event = original
            chat["revision"] = event["eventId"]
            chat["updatedAt"] = event["timestamp"]
            kind = event["type"]
            if kind == "chat.activity":
                chat.update(backgroundWork=event["backgroundWork"], scheduledTasks=event["scheduledTasks"])
            elif kind == "chat.status":
                chat["status"] = event.get("status", "unknown")
            elif kind == "chat.session":
                first_binding = not chat.get("sessionId")
                chat["sessionId"] = event["sessionId"]
                chat["sessionResumable"] = event.get("resumable", False)
                if "chatTitle" in event:
                    chat.update(chatTitle=event["chatTitle"], titleRevision=event["titleRevision"],
                                titleGeneration=self.generation)
                if isinstance(event.get("historyReplaySupported"), bool):
                    chat["historyReplaySupported"] = event["historyReplaySupported"]
                if first_binding and chat.get("titleRevision", 0) > 0:
                    self._save_session_title(chat)
            elif kind == "chat.title":
                chat.update(chatTitle=event["chatTitle"], titleRevision=event["titleRevision"],
                            titleGeneration=self.generation)
                self._save_session_title(chat)
            elif kind == "operation.accepted" and event.get("source") != "mochi" and not event.get("duplicate"):
                chat["humanRevision"] += 1
            elif kind == "session/update" and event.get("update", {}).get("sessionUpdate") == "config_option_update":
                chat["configOptions"] = event["update"].get("configOptions", [])
            self._put_chat(chat)
            self._update_active_receipts(chat_id, event)
            if kind in {"operation.accepted", "operation.started", "operation.delivered", "operation.background", "operation.done", "chat.prompt.remove.result"}:
                identity = event.get("operationId")
                if identity:
                    task = self.task(chat_id, identity) or {"taskId": identity, "chatId": chat_id}
                    if event.get("status") == "already_started":
                        return
                    task.update(state=event.get("status") or event.get("state") or "running",
                                updatedAt=event["timestamp"], revision=task.get("revision", 0) + 1)
                    if "source" in event:
                        task["source"] = event["source"]
                    if "batchOperationId" in event:
                        task["batchOperationId"] = event["batchOperationId"]
                    for key in ("parentOperationId", "messageId"):
                        if key in event:
                            task[key] = event[key]
                    if kind == "operation.accepted":
                        task["contentDigest"] = prompt_digest(str(event.get("content", "")), event.get("image"))
                    self.db.execute("INSERT OR REPLACE INTO tasks VALUES(?,?,?)", (chat_id, identity, json.dumps(task)))
                    active = self._active_receipts.setdefault(chat_id, set())
                    if task["state"] in {"starting", "running", "waitingApproval", "background"}:
                        active.add(identity)
                    else:
                        active.discard(identity)

    def events(self, chat: str, after: int = 0, limit: int = 50, budget: int = 180000) -> dict[str, Any]:
        with self.lock:
            bounds = self.db.execute("SELECT MIN(seq),MAX(seq) FROM events WHERE chat=?", (chat,)).fetchone()
            rows = self.db.execute("SELECT seq,data FROM events WHERE chat=? AND seq>? ORDER BY seq LIMIT ?",
                                   (chat, after, limit + 1)).fetchall()
            events, size = [], 0
            for _, raw in rows[:limit]:
                count = len(raw.encode("utf-8"))
                if events and size + count > budget:
                    break
                events.append(json.loads(raw))
                size += count
            last = events[-1]["eventId"] if events else after
            return {"events": events, "latestEventId": bounds[1] or 0, "nextEventId": last,
                    "hasMore": bool(rows and rows[-1][0] > last),
                    "truncated": bool(bounds[0] and after < bounds[0] - 1),
                    "eventGeneration": self.chat(chat).get("eventGeneration", self.generation) if self.db.execute(
                        "SELECT 1 FROM chats WHERE id=?", (chat,)).fetchone() else self.generation}

    def recovery_events(self, chat: str, checkpoint: int) -> list[dict[str, Any]] | None:
        if not 0 < checkpoint <= self.EVENT_LIMIT:
            return None
        with self.lock:
            rows = self.db.execute("SELECT seq,data FROM events WHERE chat=? AND seq<=? ORDER BY seq",
                                   (chat, checkpoint))
            events = []
            budget = 4 * 1024 * 1024
            for seq, raw in rows:
                budget -= len(raw.encode("utf-8"))
                if budget < 0 or seq != len(events) + 1:
                    return None
                event = json.loads(raw)
                if event.get("truncated") or event.get("eventId") != seq or event.get("chatId") != chat:
                    return None
                events.append(event)
            return events if len(events) == checkpoint else None

    def reset_events(self, chat: str) -> str:
        with self.lock, self.db:
            self.db.execute("DELETE FROM events WHERE chat=?", (chat,))
            generation = secrets.token_hex(16)
            row = self.db.execute("SELECT data FROM chats WHERE id=?", (chat,)).fetchone()
            if row:
                data = json.loads(row[0])
                data.update(revision=0, eventGeneration=generation, humanRevision=data["humanRevision"] + 1)
                self._put_chat(data)
            return generation
