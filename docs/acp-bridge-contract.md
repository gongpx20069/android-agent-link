# ACP Bridge Contract

This document describes the Android-to-bridge contract. It is intentionally separate from standard ACP because machine management and workspace discovery are app-specific concerns.

## Transport

### HTTP shared control and loopback Web API

The stdlib Server additionally accepts `POST /control`, with
`Authorization: Bearer <device-token>` and a bounded JSON control request.
It returns the existing single `control.result` envelope
`{type, requestId, status: "ok", data}` or `{type, requestId, status: "error", code, message}`;
no WebSocket `bridge.done` frame is needed. Business errors retain that envelope;
authentication/transport errors use HTTP errors with `{error}`. Request bodies
are JSON objects of at most 512000 bytes, with Content-Length and no chunked body.
Existing WebSocket/Android contracts are unchanged.

Shared control now supports `approval.decide` with `chatId`, `approvalId`,
`decision` (`approved`/`denied`), optional exact `optionId`, or question `answers`.
Its data is the existing `approval.decide.result`, including `resolved`, actual
`status` and optional `optionId`. A previously resolved approval returns its
original result, not permission to override it. Unresolved/invalid requests report
`CONFLICT`. Existing runtime option, answer, chat and expiry validation applies.

A separate loopback listener, enabled by stdlib `start` unless `--no-web` is set,
serves `/`, `/app.js`, `/style.css`, and `/agentlink.svg` (the public local brand asset).
Its browser API uses same-origin checks and an HttpOnly session cookie:
`POST /api/login {code}`, `POST /api/logout {}`, `GET /api/machines`,
`POST /api/control {machineId, request}`, `POST /api/machines/save
{id?, name, endpoint, token, headers?}`, `POST /api/machines/pair {link}`,
and `POST /api/machines/remove {id}`. `local` is reserved for this runtime.
Public machine rows contain only `id`, `name`, `endpoint`; credentials are never
returned. Successful registry/login mutations return `{ok: true}`. Pairing the
same normalized endpoint replaces that connection's credential while retaining
its ID; ambiguous duplicate endpoints are rejected. Registry saves verify remote
control before persistence. Remote Servers must be upgraded before onboarding.
The browser API is not exposed on the remote Bridge listener.

Authenticated browser image routes are `GET /api/attachments/capabilities` and
`GET|POST /api/attachments`, with URL-encoded `machineId` and `chatId`; image GET
also requires `id`. Capability and upload responses retain the version-1 shapes
below; POST is raw PNG/JPEG with Content-Length, bounded to 5242880 bytes and no
chunked body. Cookie/Host and POST Origin/header checks precede upload reads.
Local requests reuse runtime capabilities/storage; remote requests proxy the
fixed `/attachments` routes with server-held device/tunnel credentials and the
same transport restrictions as control. Receipts must match uploaded SHA-256,
MIME and size; downloads must match their ID and PNG/JPEG MIME. Images use
`Cache-Control: no-store` and `X-Content-Type-Options: nosniff`. Missing images,
unsupported sessions, upload limits and invalid remote responses are explicit errors.

### Single-image attachments (version 1)

Images are separate from event JSON. All `/attachments` endpoints require the
existing device token in `Authorization: Bearer <token>` and the usual tunnel
headers. Query parameter `chatId` selects an existing registered chat.
`GET /attachments/capabilities` returns `version: 1`, `imageSupported` (the live
session's declared capability), `maxBytes: 5242880`, and `mimeTypes`.
Unknown/unrestored sessions do not claim image support.

`POST /attachments?chatId=...` accepts a bounded PNG/JPEG binary body with its
Content-Type and Content-Length. The server validates decoding and dimensions
(at most 16 million pixels) and returns `{id, mimeType, size}`. The ID is the
SHA-256 of the exact uploaded bytes. Repeating an upload is idempotent.
`GET /attachments?chatId=...&id=...` downloads only an attachment associated with
that chat. Responses are private/no-store and never redirect. MIME types,
identifiers, sizes, authorization, and chat existence are validated server-side.
The private shared SQLite database stores bytes outside the journal. On a new
image upload, both stores first prune unprotected copies saved/uploaded more than
7 days ago, then evict least-recently-used copies if the new image would exceed
256 MiB. Text and attachment references remain in history. Bridge uploads have a
10-minute submission grace period; queued/running operations pin their images until
completion or cancellation. If only protected images remain, the upload fails
explicitly rather than deleting in-flight inputs. Missing/evicted downloads return
404 with an unavailable/automatically-cleared explanation; clients show that notice.
These checks run only on incoming new image writes, including repeat uploads.
Reads never extend the seven-day age or trigger cleanup; there is no timer or
startup sweep. Android displays downloaded history images in memory without
repopulating the disk cache, so history browsing performs no eviction/quota sweep.

`chat.prompt` and bridge `chat.send` accept optional `image: {id, mimeType, size}`.
The server resolves the ID within the chat and uses authoritative metadata.
`operation.accepted`/`operation.started` echo this metadata, never Base64.
Image operations are not combined with another queued prompt. Idempotency includes
text and image identity; a reused operation ID with different content conflicts.
Image-only prompts are valid. Old text-only requests retain their existing shape.
Old bridges reject the capability endpoint; clients must request a bridge update,
not send image metadata to a server that would silently ignore it.

The live agent is checked again at execution. ACP requires
`agentCapabilities.promptCapabilities.image == true`; native Copilot uses the
current model's vision capability and SDK blob attachments. Unsupported/unknown
capabilities fail explicitly, without sending a text-only substitute. The first
release does not extend Mochi's Android IPC upload permissions.

Provider history containing known image bytes is projected back to the same
chat-scoped `image` metadata, including on `session.history` message rows. Unknown
or unavailable external attachments are visible text markers; their Base64 is not
published in transport events or history. The terminal displays `[Image attached]`.

### Context-only session recovery

`deepseek-harness` uses `dsh --profile acp`. It supports context resume but not
transcript replay. Session-list entries and `chat.session` events expose optional
`historyReplaySupported`; missing fields retain legacy behavior. The shared
catalog retains the negotiated value.

`session.resume` accepts `chatId`, `agentId`, `workspacePath`, and `sessionId`.
It explicitly resumes context without requesting a history snapshot. Success is
`session.resume.result` with `chatId`, `sessionId`, `resumable: true`,
`contextOnly: true`, and `historyReplaySupported`, followed by `bridge.done`.
It never returns a successful empty history page. Errors use the same result
type with `error`. Busy chats and changes to the chat's agent/workspace reject
the request; use a new chat for a different workspace. Existing live sessions
are reused, and failures do not replace a working session.

The operation broadcasts the binding, advertised configuration and a context
notice through the existing journal. It retains prior journal/local messages;
when changing session IDs, the notice marks the boundary rather than presenting
earlier messages as the new session's transcript. Unsupported `session/load*`
requests still fail. If journal events have expired, a no-replay client may
continue only after an authoritative idle snapshot and an explicit visible
history-gap warning; this is not history reconstruction.

### Claude ACP and interaction compatibility

Claude uses the separately installed `@agentclientprotocol/claude-agent-acp`
adapter (validated baseline: `0.81.2`), not `claude --acp`. Discovery may return
`missing_adapter` and a `statusMessage`; `available` means the launcher is present,
not that provider authentication has been verified. Login stays on the machine.

`approval.requested` retains exact `options` (`optionId`, `name`, `kind`) and adds
`interaction: "permission" | "question"`. Questions include `requestedSchema`.
`approval.decide` accepts optional `optionId` for a permission or `answers` for a
question, alongside `decision: approved | denied`. The bridge validates the
selection/content against the pending request before resolving it. Results echo
the selected `optionId`; question answers are not echoed into the event journal.
Legacy approved decisions select only an unambiguous allow-once option, never an
allow-always escalation or a question answer. Unsupported forms fail explicitly.
The same pending ID, expiry and first-decision-wins rules apply to every frontend.

ACP initialization capabilities gate session list/load/resume. History replay
uses the existing process when that process owns the session; restoring context
never sends the old user messages as new prompts. Unsupported history is an error,
not an empty successful snapshot. `agentlink_background_tasks` session updates
carry `tasks` with `id`, `name`, `state`; these are announced provider tasks, not
an inference from transcript text. Prompt completion waits for announced tasks.
Session events and permission requests continue to be dispatched between RPCs.

### Authenticated shared control (version 1)

Discovery and shared `chat.create` / `chat.register` also accept `kimi-cli`
(current JavaScript Kimi Code, `kimi acp`) and `qwen-code` (`qwen --acp`).
Kimi negotiates `clientCapabilities.elicitation.form`; neither provider negotiates
client filesystem/terminal delegation or Claude's async-task extensions.
Qwen question permissions marked by `toolCall._meta.qwenInteractionKind` are
translated to the existing question contract. Required string fields use numeric
question-index keys; suggestions remain in field descriptions. Valid submission
returns the offered `proceed_once` option plus Qwen's top-level `answers` map.
There is no generic approve-without-answers path for these questions.
The bridge does not implement Qwen's separate daemon API.

The catalog and shared create/register actions also accept `opencode`.
It uses standard ACP1 permissions, negotiated list/load/resume, image input and
advertised model/mode/effort config options. Load/resume responses may contain
only configuration; the requested session ID is retained without inventing a
new session. No OpenCode-specific client extensions are advertised. Shared
Chat/event/approval wire shapes are unchanged.

On the default stdlib `/ws` connection, send
`{"type":"control.request","requestId":"nonce","action":"chat.read","chatId":"..."}`.
Receive `{"type":"control.result","requestId":"nonce","status":"ok","data":{...}}`
or `status:"error", code, message`, followed by `bridge.done`.
Errors include `INVALID_ARGS`, `NOT_FOUND`, `PERMISSION_DENIED`, `CONFLICT`,
`UNSUPPORTED`, `DELETED`, and `PROVIDER_ERROR`. No credential is included in data.

| Action | Arguments | Data |
| --- | --- | --- |
| `workspace.list` | none | workspaces, agents, workspaceCreationEnabled |
| `workspace.create` | mode, absolute path; repositoryUrl for clone; sourceWorkspaceId and new branch for worktree | workspace |
| `chat.list` | workspaceId optional; offset/limit (50 default, 100 max); includeDeleted boolean (default false) | chats, hasMore, nextOffset, eventGeneration |
| `chat.create` | workspaceId, agentId, title, optional caller-generated chatId | chat |
| `chat.register` | existing chatId, workspacePath, agentId, optional sessionId/sessionResumable/chatTitle | chat |
| `chat.delete` | chatId | chatId, deleted:true |
| `chat.rename` | chatId, title (1-256 characters, single line), optional expectedSessionId | chat, providerRenamed |
| `chat.read` | chatId, afterEventId (default 0), limit (30 default, 100 max) | chat, events, tasks, approvals, latestEventId, nextEventId, hasMore, truncated, eventGeneration, online, observedAt |
| `chat.send` | chatId, content, operationId, source, expectedHumanRevision | taskId, chatId, state; duplicate on retry |
| `task.cancel` | chatId, operationId | taskId, state; cancellation_requested is not completed cancellation |
| `task.read` | chatId, taskId | task, online, observedAt; bounded durable receipt, independent of journal retention |
| `chat.configure` | chatId; configId/value to set, omitted to refresh | chat |

Android's Stop current task uses `task.cancel` for the observed operation ID.
It validates the echoed task ID, distinguishes cancellation requested from
completed cancellation, and does not clear the remaining queue or mark idle
before authoritative status/events arrive. Timeout is an unknown outcome, not
proof the task stopped.

`chat.rename` is an idle-only metadata operation, never a model prompt. Native
Copilot uses SDK `session.name.set` and reads back `session.name.get` before
publishing success; names are limited to 100 characters for bound native Copilot
sessions. A restored session is resumed with pending work disabled and released
after naming, without sending a prompt or replaying history. Native naming errors,
including an older CLI missing the RPC, are explicit failures, not alias-only success.
Qwen's ACP `renameSession` extension is used for bound sessions; only its
method-not-found permits a Bridge-only fallback. Other provider errors fail without
publishing a new title. Providers without a supported naming API use persistent Bridge aliases
scoped by agent, canonical workspace and session ID (not private provider files).
An unbound Chat can also be named; its alias is associated on first binding.
Confirmed changes publish `chat.title` with `chatTitle`, monotonic `titleRevision`
and durable `titleGeneration`. These fields also appear in catalog rows and an
attach title snapshot after replay. Clients must reject older title revisions in
the same generation, including late catalog/rename replies. Session lists overlay
saved aliases, and stale registrations cannot replace authoritative names.

`chat.delete` removes the shared Chat and its Bridge journal, task receipts and
image rows, not project files or the provider's native saved session history.
Active/queued tasks, approvals and in-flight chat/session/config requests return
`CONFLICT`; deletion never implicitly cancels work. An unknown ID is tombstoned
too, so a late first registration cannot recreate it. Repeated deletion succeeds.
Durable tombstones reject register/attach/prompt/history/config with `DELETED`.
Connected subscribers receive `chat.deleted` with the exact chatId; legacy
requests for that ID receive `bridge.error` with `code:"DELETED"`.
With `includeDeleted:true`, catalog pages also contain minimal
`{chatId,deleted:true,updatedAt}` rows, including when a workspace filter is used.
Clients remove only explicit tombstones, never infer deletion from a missing row,
failed page or an empty response. New Chats use a fresh ID. Resuming a session
inside an existing Chat retains that Chat's ID; a deleted ID is never revived.
The Android companion IPC allowlist does not expose `chat.delete`.

Terminal `/resume` targets the current Chat. It supplies `expectedHumanRevision`
and `expectedSessionId` to `session.loadRecent` or `session.resume`; admission checks
them against the shared binding while claiming the session-change guard, before
calling the provider. Stale selections return `CONFLICT`.
For replay, `session.loadRecent` accepts optional boolean `publishHistory` (default
false). True requires `expectedHumanRevision` and publishes the confirmed binding,
a context boundary and the bounded history page to the existing journal/subscribers
before releasing the guard. Earlier messages and generation are retained.
The default Android snapshot/reset behavior is unchanged when this flag is absent.

Workspace modes are `directory`, `register_existing`, `clone`, `worktree`.
Mutations require a descendant of a configured `--workspace-root`; existing
destinations conflict except explicit registration. Git failures leave partial
paths intact for inspection. Workspace roots are not arbitrary shell access.

Chat metadata includes workspace/session/agent IDs, title/path, status, revision,
humanRevision, confirmed configOptions and updatedAt. Chat lists omit configOptions.
The journal retains 10,000 events per chat and records over 128 KiB become explicit
truncation notices; page data is byte bounded. Cursor consumers must handle generation
changes and gaps. Android's previously saved history is not uploaded automatically.

Mochi source requires a previously read integer humanRevision. A human accepted
message increments it and cancels queued Mochi follow-ups; active work is not
silently cancelled. Same task ID/content returns existing state even after restart;
different content conflicts. Interrupted tasks are never automatically rerun.
Different chats cannot start Mochi work in a workspace with another active chat.

`task.read` is read-only and never starts or retries work. Its `task` contains
`chatId`, `taskId`, `source`, `state`, monotonic per-task `revision`, `updatedAt`,
`resultText` (at most 2,000 characters), and `resultTruncated`. The receipt
survives journal trimming, reconnects and process restart. Only agent message
text is retained, never tool arguments, thoughts or raw error bodies. The text
is an unverified remote answer, not proof that tests passed or a request was
fulfilled. Older tasks can have empty text. `waitingApproval` is actionable;
`interrupted` means the bridge cannot prove the execution outcome. Completion,
failure, cancellation and interruption are distinct. Reading an unknown task
returns `NOT_FOUND`, never a synthetic completion. Consumers deduplicate by
chat/task/revision, keep viewed and announced state separately, and follow only
operations they submitted. Receipt observation does not authorize a follow-up.

Legacy attach/prompt registers original IDs and preserves authoritative bindings.
Explicit session history loading changes the binding and invalidates old follow-ups.
Multiple attached connections receive live events; disconnect detaches only its
subscriber. CLI observes the same event creation path without subscribing twice.

### Shared configuration updates

`session.refreshConfigOptions` and `session.setConfigOption` remain existing
request types. Both reserve an idle chat while the operation runs: active prompts,
pending approvals, history loads and another configuration operation reject the
request explicitly. A prompt arriving during configuration is rejected as retryable
busy, not silently queued for execution with an unexpected model.

Successful session/config responses are sequenced in the chat event log and
broadcast to the attached Android subscriber and local terminal observer. The
requesting one-shot connection also receives the same events and `bridge.done`.
No extra attach or subscriber replacement is required. Failures retain the existing
failed tool-update shape. Configuration values are authoritative only after an
agent response, never optimistically on selection.

The terminal `/allow-all` picker reuses these requests, with no new permission API.
It sends the actual advertised config ID and exact select value; advertised boolean
options use string values `"true"`/`"false"`, consistent with Android. A boolean
`currentValue` in the response is normalized for confirmation/display. The CLI
requires an explicit permission confirmation before sending the set request;
existing pending approvals and busy-session guards are unchanged.

Preferred MVP transport:

- WebSocket for interactive chat, streaming updates, and approvals.
- HTTPS for simple health checks and setup endpoints.

The bridge may connect to the ACP agent through stdio or another local transport.

## Authentication

MVP requirements:

- Every bridge connection must require authentication.
- Tokens must be revocable.
- Tokens must not be stored in source code.
- Android should store tokens using platform secure storage.
- The bridge should reject unauthenticated WebSocket upgrades.

Recommended deployment for personal use:

```text
Android App -> Tailscale/private network -> Bridge
```

Public internet exposure is not the default.

## Startup and Pairing

The default startup transport is an authenticated Microsoft Dev Tunnel so Android does not need a companion private-network app. Anonymous Dev Tunnel access is prohibited. Tailscale remains an explicit private-network option and requires Tailscale on both Android and the developer machine.

Startup flow:

```text
select transport (default: devtunnel)
  devtunnel:
    authenticate developer-machine CLI
    create/reuse private tunnel and short-lived connect token
    start bridge listener on localhost
  tailscale:
    detect/install Tailscale on the developer machine
    run `tailscale up --qr` if login is required
    wait for a Tailscale IP and bind the listener to it
generate one-time pairing token
show Android pairing QR code
```

See `machine-pairing.md` for the detailed state machine and QR payload.

Runtime Dev Tunnel host recovery retains the original remote endpoint and does not
restart the local listener, cancel agent work, or change device credentials.

Pairing payloads may include optional per-machine connection headers for authenticated relay transports. Android stores these headers with the machine and sends them on every bridge request for that machine. The MVP allowlist is limited to `X-Tunnel-Authorization` for Microsoft Dev Tunnels connect-token access.

## Bridge Discovery APIs

### Health

```http
GET /health
```

Response:

```json
{
  "status": "ok",
  "bridgeVersion": "0.1.0"
}
```

### Agents

```http
GET /agents
```

Response:

```json
{
  "agents": [
    {
      "id": "claude-code",
      "displayName": "Claude Code",
      "status": "available"
    },
    {
      "id": "copilot-cli",
      "displayName": "GitHub Copilot CLI",
      "status": "available"
    }
  ]
}
```

### Workspaces

```http
GET /workspaces
```

Response:

```json
{
  "workspaces": []
}
```

The bridge does not bind a workspace at startup. The Android app selects a workspace per chat. This endpoint is reserved for optional recent/allowed workspace discovery.

### Pairing Redeem

```http
POST /pairing/redeem
```

Request:

```json
{
  "pairingId": "pair_01HZZ...",
  "pairingToken": "short-lived-one-time-token",
  "device": {
    "name": "Pixel",
    "platform": "android",
    "appVersion": "0.1.0"
  }
}
```

Response after local approval on the developer machine:

```json
{
  "machineId": "machine_abc",
  "deviceToken": "revocable-device-token",
  "bridgeFingerprint": "sha256:..."
}
```

The bridge must reject expired, reused, or unconfirmed pairing tokens.

## Interactive WebSocket Messages

The target interactive transport is a persistent chat-scoped WebSocket. The older one-shot flow (`open socket`, send one request, wait for `bridge.done`, close socket) is transitional and should be replaced by the persistent channel design below.

All chat-channel messages should include:

- `type`
- `id` when request/response correlation is needed
- `chatId` when related to a chat
- `timestamp` for events

Bridge-to-Android chat events must include:

- `eventId`: monotonically increasing integer scoped to `chatId`
- `chatId`
- `type`
- `operationId` when related to a prompt/load/config operation
- `timestamp`

### Attach Chat Channel

Tool calls use mandatory lazy details (update Bridge, Android and Web together).
`tool_call` / `tool_call_update` contain title, status, toolCallId, optional kind/
parentToolCallId, `detailRef`, `detailVersion`, and `detailAvailable`, never raw
input/output, content or locations. This also applies to replay and history pages.
Event IDs retain their existing meaning; detail reads never advance a checkpoint.
`detailsTruncated` explicitly marks incomplete retained data.

Authenticated `GET /tool-details?chatId=...&ref=...` returns `{ref, snapshot,
version, offset, text, next, complete}`. `text` is one page of a formatted JSON
snapshot; subsequent pages supply `snapshot` and `cursor=next`. The immutable
snapshot prevents mixing output versions. Each page has at most 2048 characters
(under 32 KiB on the JSON wire). `tool.read` on `/control` exposes the same fields
for the loopback Web gateway. Reads never execute a tool. Missing/expired details
return an explicit error. Snapshots expire after 30 minutes; retained tool state
after seven days, subject to a combined 64 MiB quota and 4 MiB per-tool limit.
Only expansion fetches details. Running tools allow manual refresh, not polling;
completion triggers one refresh only while expanded. Approval payloads and normal
chat/operation events are not reduced.

Android opens or reconnects a persistent chat WebSocket by sending:

```json
{
  "type": "chat.attach",
  "chatId": "chat_123",
  "chatTitle": "Fix login",
  "agentId": "copilot-cli",
  "workspacePath": "D:\\repos\\android-agent-link",
  "sessionId": "sess_abc",
  "sessionResumable": true,
  "lastEventGeneration": "4bd67d8e...",
  "lastEventId": 128
}
```

Bridge behavior:

1. Authenticate the device token from the WebSocket URL.
2. Attach the socket to `chatId`.
3. Ensure the bridge has a `ChatChannel` for the chat.
4. Replay cached events with `eventId > lastEventId`.
5. Send current `chat.status` with `snapshot=true`. Replayed status events do not carry this flag, so Android must wait for the snapshot before considering startup synchronization complete.

`chat.attached` includes the current `eventGeneration`. If it differs from `lastEventGeneration`, or if `lastEventId` is greater than the Bridge's current event counter, the Bridge returns `checkpointReset=true`, replays the available generation from event `1`, and Android resets its durable event checkpoint before applying that replay.

`sessionId` and `sessionResumable` are optional for a new Chat and required once Android has received a `chat.session` binding. They allow a restarted Bridge to restore the same ACP conversation.

`chatTitle` is optional display-only metadata supplied by Android on foreground
and background connections. Interactive terminals sanitize and bound the title
to label their numbered chat picker; it never selects a session or workspace,
changes authentication, or implies that this is the phone's foreground chat.
Older bridges ignore it. With older phones, the terminal uses workspace/agent
labels and a first observed prompt excerpt instead. Titles refresh on attachment.

For `chat.prompt`, the bridge must send `operation.accepted` before execution or queueing. When execution begins it sends `operation.started` for every member of the active batch before any streamed ACP `session/update`. Streamed events for the combined ACP turn must be sent exactly once, followed by one `operation.done` per batch member. The bridge sends `chat.status=idle` only after the per-chat prompt queue drains.

Example response:

```json
{
  "type": "chat.attached",
  "chatId": "chat_123",
  "eventGeneration": "4bd67d8e...",
  "latestEventId": 135,
  "replayed": 7
}
```

Then:

```json
{
  "type": "chat.status",
  "eventId": 136,
  "chatId": "chat_123",
  "status": "busy",
  "operationId": "op_abc",
  "snapshot": true
}
```

If the requested `lastEventId` is older than the bridge cache window, the bridge returns:

```json
{
  "type": "chat.resyncRequired",
  "chatId": "chat_123",
  "latestEventId": 220,
  "reason": "event log no longer contains requested history"
}
```

Android should then reload the ACP session or ask the user to reopen the chat.
While recovery is pending, Android must not acknowledge replay checkpoints or show replayed completion notifications. It commits the new checkpoint only after both recent-session recovery and the final attach status snapshot succeed.

### Event Log and Replay Rules

- `eventId` is scoped to one `chatId`.
- Events are appended before they are sent to connected Android clients.
- Replay must preserve original event order.
- Bridge should keep a ring buffer per chat; the MVP target is at least 500 recent events per chat.
- Approval requests and terminal operation events should remain replayable while they are still actionable.
- Heartbeats are transport keepalive events and do not need to be replayed.

### Bind ACP Session

After ACP `session/new` or `session/load`, the Bridge emits:

```json
{
  "type": "chat.session",
  "eventId": 139,
  "chatId": "chat_123",
  "sessionId": "sess_abc",
  "resumable": false
}
```

`resumable=false` means the session may still be a config-only empty shell. After the first successful prompt, or immediately after loading an existing session, the Bridge emits the binding with `resumable=true`.

On a Bridge restart, requests carrying a session binding must try ACP `session/load` before creating a new session. If loading a non-resumable empty shell fails, the Bridge may create a replacement and includes `replacedSessionId` in `chat.session`. If a resumable session cannot be loaded, the operation fails; the Bridge must not silently replace conversation history. A live Bridge session always wins over a stale binding on an already queued prompt.

### Start Chat

Android sends:

```json
{
  "type": "chat.start",
  "id": "req_001",
  "chatId": "chat_123",
  "agentId": "claude-code",
  "workspacePath": "D:\\repos\\android-agent-link",
  "permissionMode": "manual_approval"
}
```

Bridge behavior:

- Spawn or attach to the requested agent.
- Initialize ACP.
- Create or load ACP session using `workspacePath` as `cwd`.
- Return chat/session state.

### Load Recent Session History

Android uses this when opening an existing ACP session or using the built-in resume picker:

```json
{
  "type": "session.loadRecent",
  "chatId": "chat_123",
  "agentId": "copilot-cli",
  "workspacePath": "D:\\repos\\android-agent-link",
  "sessionId": "sess_abc",
  "limit": 50
}
```

Bridge behavior:

- Start the ACP agent and call ACP `session/load`.
- Drain replayed ACP `session/update` history internally until replay becomes idle, or until the bridge hits its safety timeout/event cap.
- Do not stream old replay events to Android as chat timeline events.
- Convert `user_message_chunk` and `agent_message_chunk` updates into visible message bubbles.
- Return only the latest `limit` visible user/agent messages.
- Keep the loaded ACP session attached to `chatId` for future prompts.

Response:

```json
{
  "type": "session.loadRecent.result",
  "chatId": "chat_123",
  "sessionId": "sess_abc",
  "messages": [
    { "role": "user", "text": "What changed?" },
    { "role": "agent", "text": "I updated the bridge startup docs." }
  ],
  "scannedEvents": 842,
  "truncated": false
}
```

The Bridge drains and retains complete replay up to its safety event cap, then applies the requested visible-message limit after user/agent chunks have been merged into messages. If replay does not become idle before the safety deadline or event cap, loading fails and the ACP process is closed so partial history cannot be returned or leak into the next prompt.

### Send Prompt

Android sends a chat prompt over the attached chat WebSocket:

```json
{
  "type": "chat.prompt",
  "operationId": "op_prompt_001",
  "chatId": "chat_123",
  "agentId": "copilot-cli",
  "workspacePath": "D:\\repos\\android-agent-link",
  "sessionId": "sess_abc",
  "sessionResumable": true,
  "content": "Run the tests"
}
```

The bridge starts or reuses the agent session for `chatId`, uses `workspacePath`
as its working directory. Native Copilot accepts human text supplements during
an active foreground task via SDK `send(mode="immediate")`. These are additions
to that task, not independent turns with their own answer/completion receipts.
ACP backends, images, automated Mochi follow-ups, and startup/idle races retain
the per-chat FIFO. Inputs never leapfrog an already queued operation.

Immediate delivery first persists `operation.accepted` with `state: "sending"`.
An ordered sender then emits `operation.delivered`, carrying `operationId`,
`parentOperationId`, `content`, `status: "delivered"` and the SDK `messageId`.
This confirms SDK receipt, NOT model consumption or task completion. It must not
replace the active task ID, finish tools, mark idle or notify task completion.
The native output and approvals stay attached to the original active task.
If sending was not attempted because that task already yielded, a duplicate
`operation.accepted` changes the input to `queued`. An attempted send with an
unconfirmed outcome emits `operation.delivered` with `status: "delivery_unknown"`
and an explicit warning; it is never silently retried or put back into the FIFO.
Operation IDs/content digests cover both paths. Sending receipts become
`interrupted` on restart; delivered receipts remain delivered.
Unsent reserved inputs cannot be removed as ordinary queued prompts; removal
returns `already_started`, never aborting the parent task.

Update both Server and Android for immediate delivery. Copilot's
default native SDK backend releases the foreground FIFO on root `assistant.idle`
after the submitted user turn starts (excluding autopilot pauses). If the whole
session is not idle, it emits `operation.background` with `status: "background"`
and the same operation fields as `operation.done`; this is **not completion**.
Clients remove only that operation from their foreground-busy set, without
finishing its tools or notifying completion. Subsequent messages can run while
earlier work continues. Root `session.idle`, including background agents and
attached shells, settles outstanding background operations with `operation.done`
and `backgroundCompletion: true`. Errors/cancellation are not successful completion.
Assistant messages and individual tool/child completions never release the FIFO.
Older native implementations without `assistant.idle` retain the session-idle fallback.

`chat.activity` and authoritative `chat.status` snapshots carry `backgroundWork`
(boolean) and `scheduledTasks` (count of observed registered schedules), independently
of foreground `status`. Activity is persisted in the shared catalog and Android
chat metadata; it does not itself mark a chat busy. On Server restart, outstanding
background task receipts become `interrupted`, not completed. One-shot schedules
leave the count when they fire; recurring schedules remain until cancellation.
Tool ownership follows the originating turn, including late updates and approvals.
Scheduled/autonomous output has `sessionScoped: true` and no human `operationId`;
it cannot become the answer receipt of a newer user prompt. Background approvals
remain actionable without changing foreground status. Session replacement,
deletion and configuration remain guarded while background/scheduled work exists.
Task cancellation rejects requests that would use a session-wide abort to stop
unrelated background work; use provider task/schedule controls through chat.

Update both Bridge and Android for foreground/background status separation.
The explicit ACP compatibility backend instead uses the `session/prompt`
response boundary and cannot provide this background lifecycle guarantee.
Different chats may execute concurrently. At a completion boundary, the bridge
atomically drains all operations already waiting and joins their content in
FIFO order with two newline characters. Operations accepted while that combined
operation runs remain queued for the next batch. Immediately after accepting an
operation, the bridge appends and sends:

```json
{
  "type": "operation.accepted",
  "eventId": 137,
  "chatId": "chat_123",
  "operationId": "op_prompt_001",
  "operationType": "chat.prompt",
  "state": "starting",
  "queuePosition": 0,
  "content": "Run the tests"
}
```

If another prompt is already active, `state` is `queued` and `queuePosition` is one-based. When a batch becomes active, the bridge sends one event for every member:

```json
{
  "type": "operation.started",
  "eventId": 138,
  "chatId": "chat_123",
  "operationId": "op_prompt_001",
  "operationType": "chat.prompt",
  "content": "Run the tests",
  "batchSize": 2
}
```

Android uses these events to move every original user message into the timeline. ACP updates for the combined turn carry the first batch member's `operationId`. The bridge keeps the chat busy and sends:

```json
{
  "type": "chat.status",
  "eventId": 139,
  "chatId": "chat_123",
  "status": "busy",
  "operationId": "op_prompt_001"
}
```

ACP tool call events are forwarded in the same shape produced by the ACP agent, with bridge event metadata:

```json
{
  "type": "session/update",
  "eventId": 140,
  "chatId": "chat_123",
  "operationId": "op_prompt_001",
  "update": {
    "sessionUpdate": "tool_call",
    "toolCallId": "tool_abc",
    "title": "Reading files",
    "kind": "read",
    "status": "pending"
  }
}
```

```json
{
  "type": "session/update",
  "eventId": 141,
  "chatId": "chat_123",
  "operationId": "op_prompt_001",
  "update": {
    "sessionUpdate": "tool_call_update",
    "toolCallId": "tool_abc",
    "status": "completed",
    "content": {
      "result": "Tool result content from the ACP agent."
    }
  }
}
```

When the operation ends:

For native Copilot, this means ordered output has been delivered through the
root session's idle event. Failure/transport loss produces `status=failed`, not
successful completion; cancellation produces `status=cancelled`. A child agent's
reply is rendered as activity, not as the main agent's final-answer preview.

```json
{
  "type": "operation.done",
  "eventId": 142,
  "chatId": "chat_123",
  "operationId": "op_prompt_001",
  "status": "completed",
  "queueRemaining": 0,
  "batchSize": 2
}
```

Every batch member receives its own terminal event. `queueRemaining` counts member operations that have not yet received a terminal event, including operations already assigned to the next batch. If it is greater than zero, processing continues without an intermediate idle state. A queued prompt may be removed before the bridge drains it into a batch:

```json
{
  "type": "chat.prompt.remove",
  "chatId": "chat_123",
  "operationId": "op_prompt_002"
}
```

The removed operation receives `operation.done` with `status=cancelled`. Cancellation is idempotent. If the operation has not arrived yet, the Bridge records a cancelled tombstone, retains it until a matching prompt arrives, and then acknowledges that prompt as `state=cancelled` without executing it. If it has already been drained into an active batch, the bridge returns `status=already_started` and does not cancel the combined ACP turn. Android immediately hides the pending item but persists and retries its removal tombstone until replayable lifecycle events authoritatively reconcile it.

```json
{
  "type": "chat.status",
  "eventId": 143,
  "chatId": "chat_123",
  "status": "idle"
}
```

### Transport Keepalive

While a long-running ACP turn is still processing and no ACP update is ready, the bridge may send heartbeat messages. Android must ignore these for chat history and replay purposes:

```json
{
  "type": "bridge.heartbeat"
}
```

The stdlib bridge also handles WebSocket ping frames and responds with pong frames so OkHttp/client keepalive does not terminate the connection.

Each stdlib WebSocket has a bounded output queue (1,024 queued messages and
16 MiB of serialized UTF-8 payloads, including the active write) and at most
128 pending requests. A write, including pong/close frames, has a 30-second
deadline checked once per second. An idle read has no added timeout.
Queue overflow, write failure or an expired write closes only that connection
and wakes blocked socket I/O; it does not cancel accepted tasks or stop providers.
Clients reconnect using their last applied event cursor, with the existing
snapshot/resync path when the journal no longer covers the gap. A lost control
response does not confirm success; callers must reconcile authoritative state.
Disconnected requests already in progress also release any late subscriptions.

Connection logs carry a connection ID, the most recently received `chatId`,
closure reason and numeric socket error, not request content or credentials.
`connection.bound` records changes of chat scope on a shared control connection.
These IDs are distinct from Dev Tunnel SSH channel IDs.

### List Sessions

Android can request resumable ACP sessions for a workspace:

```json
{
  "type": "session.list",
  "agentId": "copilot-cli",
  "workspacePath": "D:\\repos\\android-agent-link"
}
```

Bridge response:

```json
{
  "type": "session.list.result",
  "sessions": [
    {
      "sessionId": "sess_abc",
      "cwd": "D:\\repos\\android-agent-link",
      "title": "Previous work",
      "updatedAt": "2026-07-07T00:00:00Z"
    }
  ]
}
```

### Load Session (legacy/debug)

The older `session.load` request loads a selected session and streams ACP replay updates directly to Android:

```json
{
  "type": "session.load",
  "operationId": "op_load_001",
  "chatId": "chat_123",
  "agentId": "copilot-cli",
  "workspacePath": "D:\\repos\\android-agent-link",
  "sessionId": "sess_abc"
}
```

This is retained for debugging and low-level compatibility. Normal existing-session UX should use `session.loadRecent` instead so old replay does not stream into the visible timeline; the bridge scans ACP replay internally and returns only the latest visible message snapshot.

`session.loadRecent` returns `errorCode: "session_busy"` while foreground or
background work, scheduled tasks, approvals, or another session change are active.
Clients must not interpret foreground `idle` as permission to replace history:
keep listening for activity updates and defer recovery until background work and
schedules have also cleared. Failed loads must not clear the history-gap marker.

### Set Config Option

Android can ask the bridge to refresh current ACP session config options before opening built-in pickers such as `model` or `allow-all`:

```json
{
  "type": "session.refreshConfigOptions",
  "operationId": "op_config_001",
  "chatId": "chat_123",
  "agentId": "copilot-cli",
  "workspacePath": "D:\\repos\\android-agent-link"
}
```

The bridge ensures an ACP session exists for that chat, caches `configOptions` returned by ACP `session/new` or `session/load`, forwards them as a `config_option_update` event-log entry, then sends `operation.done`.

Android changes session-level options such as model selection through the bridge WebSocket:

```json
{
  "type": "session.setConfigOption",
  "operationId": "op_config_002",
  "chatId": "chat_123",
  "agentId": "copilot-cli",
  "workspacePath": "D:\\repos\\android-agent-link",
  "configId": "model",
  "value": "gpt-5.4"
}
```

The bridge ensures an ACP session exists for that chat, calls ACP `session/set_config_option`, forwards the returned `config_option_update`, then sends `operation.done`.

### Agent Update

Bridge sends:

```json
{
  "type": "chat.update",
  "chatId": "chat_123",
  "update": {
    "kind": "agent_message_chunk",
    "text": "I will inspect the Gradle files first."
  }
}
```

### Approval Request

Bridge sends this when an ACP agent calls `session/request_permission`:

```json
{
  "type": "approval.requested",
  "eventId": 143,
  "approvalId": "approval_456",
  "chatId": "chat_123",
  "action": "run_command",
  "summary": "Run Gradle tests",
  "details": {
    "toolCallId": "tool_abc",
    "title": "Run Gradle tests",
    "kind": "execute"
  },
  "options": [
    {
      "optionId": "allow-once",
      "name": "Allow once",
      "kind": "allow_once"
    },
    {
      "optionId": "reject-once",
      "name": "Reject",
      "kind": "reject_once"
    }
  ]
}
```

Android responds:

```json
{
  "type": "approval.decide",
  "operationId": "op_approval_001",
  "approvalId": "approval_456",
  "decision": "approved"
}
```

The bridge waits for this response and then replies to the ACP `session/request_permission` request using the matching allow/reject option.

Approval requests must be written to the chat event log before they are sent to Android. If Android disconnects before seeing the request, `chat.attach` replay must show the pending approval.

## Contract Rules

- Bridge APIs must not expose arbitrary filesystem browsing by default.
- Bridge must validate that requested workspace paths are allowed.
- Bridge must not execute commands after Android disconnects unless the user explicitly allowed background execution.
- Android must not infer `busy` or `idle` from WebSocket connection state. It must use bridge `chat.status`.
- Bridge must keep active chat status independent from WebSocket connectivity.
- Every prompt/load/config operation should have an `operationId`; bridge events for that operation should echo it.
- Bridge must send enough metadata for Android to show a safe approval screen.
- Bridge must redact secrets from logs and approval summaries.
- Bridge must not generate long-lived credentials directly in QR payloads.
- Bridge must require local confirmation before completing first-time pairing.

## Recovery contract

### Account discovery and locally confirmed pairing

Account-enabled Dev Tunnel hosts advertise the `agentlink` label on the tunnel
and its bridge port. Discovery clients list only owned, labelled tunnels through
the Microsoft management API; labels are discovery metadata, not authorization.
Only service-provided HTTPS forwarding endpoints for labelled ports are used.

Dev Tunnel startup enables `accountPairing` in `GET /health`, alongside
`machineId`, `machineName`, and `bridgeFingerprint`. Other transports disable it.
`POST /pairing/request` with `{device:{name,platform,appVersion}}` creates a
two-minute pairing attempt and returns `requestId`, `pollToken`, `confirmationCode`,
`expiresAt`, and `status:"pending"`. The client displays the code; the developer
must visually compare it with the bridge console and explicitly enter `y` or
`yes` at its `[y/N]` prompt. Enter or any other input denies the request.
The code remains in the response for comparison, not numeric entry.
Device labels are unverified.
There is no automatic approval, including with `--auto-approve-pairing`.

`POST /pairing/status` with `{requestId,pollToken}` returns pending/denied/expired,
or approved plus `machineId`, `deviceToken`, `bridgeFingerprint`. The approved
result is consumed once, after durable device-token issuance succeeds. Invalid
poll credentials return 401; busy/rate-limited requests return 429; disabled
account pairing returns 403; storage failure returns 503. Poll secrets are never
placed in URLs. Only one console confirmation can be active; failed/expired
attempts cannot issue a credential. QR redemption remains supported separately.

Discovery does not remove bridge authentication. Android saves the resulting
device credential and binds it to the selected account, tunnel, cluster and port.
It never sends identity access/refresh tokens to a discovered bridge.

Device authentication survives bridge restarts through a local, user-private store of
token hashes. This does not renew Dev Tunnel access tokens or enable anonymous access.
An expired relay credential requires explicit re-pairing.

Every `chat.attach` includes `approval.snapshot` before its final status snapshot.
The envelope contains `chatId` and `approvals` (the complete current pending
`approval.requested` payloads, including `createdAt` and `expiresAt` in epoch
milliseconds). It is authoritative even when the array is empty, and independent
of the event replay checkpoint. `approval.resolved` is replayable and contains
`approvalId`, `chatId`, `status` (`approved`, `denied`, or `expired`) and `decidedAt`.
An `approval.decide` returns `approval.decide.result` with `approvalId`, `status`,
and `resolved`. Clients show submitting until this acknowledgement or the
resolution event; network failure must not be displayed as an approved decision.

`session.loadRecent` additionally returns `historyId`, `nextBefore`, `totalMessages`,
and `hasMore`. Its `messages` may include activity and plan rows as well as text
bubbles, encoded with `role`, `text`, `kind`, `title`, `details`, `activityId`,
`timestampMillis`, and stable `historyItemId`. The configured limit counts text
bubbles; associated activity/control rows are retained. The bridge retains an
immutable snapshot for pagination. `session.history` with `chatId`, `sessionId`,
`historyId`, `before`, and `limit` returns `session.history.result` with the same
page fields without reloading or replacing the running ACP session. Expired
snapshots fail explicitly; clients must not silently show partial history as full.

`nextBefore` is an exclusive row offset; `totalMessages` counts text bubbles.
Snapshots expire after 30 minutes and are bounded to one per chat, 16 total.
History `kind` values are `text`, `activity`, `plan`, and `control`; `details`
retains the full ACP update as a JSON string, including control `sessionUpdate`.

Automatic gap recovery sends `session.loadRecent` with `recoveryOnly: true`.
It must match the registered agent, workspace and session, and cannot use
`publishHistory`. It returns the existing `eventGeneration` and `latestEventId`
without clearing events, rebinding the chat or notifying other subscribers to
resync. A stale binding returns `CONFLICT`. For an idle Copilot chat whose
stream exceeded the in-memory replay window, the Bridge can build this page
from the complete, contiguous shared journal for the current session. This
does not request a second provider history load. Missing, truncated, oversized
or mixed-session journals fall back to provider recovery. Identical Copilot
retries for the same binding, generation, checkpoint and limit reuse the
unexpired provider recovery snapshot after the usual busy and binding checks.
Explicit session selection always uses the provider.

A successful explicit `session.loadRecent` also returns `eventGeneration` and
`latestEventId: 0`: it rotates only that chat's replay generation and clears its
old event log. Clients close the old connection and atomically persist the new
timeline, session binding, generation, and checkpoint before attaching again.
Active prompts/approvals return `session_busy`; failed loads preserve the old
session and replay baseline. Pagination never changes the replay generation.
Queued operations are restored only after a safe authoritative attach snapshot.

## Open Decisions

- Decision needed: exact WebSocket envelope format.
- Decision needed: whether the bridge owns chat persistence or Android owns it.
- Decision needed: whether ACP JSON-RPC is tunneled directly or normalized into app-specific events.
