# Architecture

## System Overview

```text
Android App
  WebSocket / HTTPS
Remote ACP Bridge
  stdio / process control
ACP Agent CLI
  repository workspace
```

The Android app is the control surface. Remote machines run the bridge, agent process, shell commands, Git operations, and repository workspaces.

### Lightweight browser workspace

The stdlib `start` command adds a loopback `ThreadingHTTPServer` by default to the existing Python
process and serves packaged HTML/CSS/JavaScript and the AgentLink SVG mark.
The sidebar, login screen and favicon share this local brand asset. There is no second
agent runtime, Node service, frontend build, Web Dashboard, or new dependency.
`--no-web` disables that listener; the optional FastAPI backend remains Web-free.
The gateway calls the existing shared-control executor for local chats; it proxies
authenticated `POST /control` to each explicitly configured remote stdlib Server.
Every action captures its machine/chat identity. Each VM owns its processes,
workspace, shared journal, queue, operation receipts and approval arbitration.

The plain-JavaScript client polls catalogs about every ten seconds with at most
four computers concurrently, and the selected chat's bounded event pages about
every 1.2 seconds. Hidden tabs pause journal polling and reduce catalog polling.
Failures retain clearly stale cached rows and disable affected execution/approval
controls; a failed VM does not stop other computers. Generation changes reset the
cursor with a visible history boundary. Journal truncation is explicit.
Catalogs consume deletion tombstones; absence from an offset page is not treated
as deletion while other clients may be changing the catalog.
The browser retains up to eight chat histories, each bounded to 1000 blocks/about
two million characters; individual message tails are bounded to 200000 characters.
These are page-cache limits, not Server-history deletion. Catalogs stop explicitly
at 5000 chats per computer; the visible list asks for filtering beyond 1000 rows.

Manual ordering stores composite machine/chat keys in localStorage, preserves
hidden positions during filtered reorders, and does not sort by status. Drafts
are separate in-memory values per composite key. Pending send IDs use
sessionStorage, never automatic retries; missing/unknown receipts cannot unlock
uncertain sends. Delivery-only receipts remain distinct from task completion.
Remote credentials remain in the gateway's owner-private registry, never returned
to the browser after onboarding. Closing the page does not stop tasks.

Single-image drafts use revocable blob URLs, remain scoped to captured machine/chat
keys, and are limited to eight chats. PNG/JPEG bytes (at most 5 MiB / 16 million
pixels, no automatic compression) upload only on explicit Send through the
authenticated gateway. The existing attachment store and image-aware `chat.send`
own validation, retention and execution. Upload failure retains the draft without
claiming a prompt was accepted; ambiguous prompt acceptance retains the send lock.
History resolves image metadata through the same local/remote attachment route,
with an explicit unavailable/reload state. Logout releases draft URLs.
Markdown is a dependency-free DOM-rendered subset including tables, HTTP(S) links,
lists, quotes, headings, inline formatting and fences; raw HTML and external images
are not activated. Authentication 401 opens the login dialog rather than creating
a persistent global error banner; real transport and storage errors remain visible.

### Copilot immediate input

Native Copilot renaming shares the existing serialized chat/session mutation path.
It uses the SDK's session name set/get RPCs and publishes shared title revisions
only after native readback matches. Closed bindings are temporarily resumed with
`continue_pending_work=False`, then closed; no model turn or private-file edit is
used to rename a session. ACP-only Copilot and providers without a naming API
retain their Bridge alias behavior.

Native Copilot text supplements use a separate ordered delivery lane belonging
to the active foreground operation, not a second prompt runner. It calls
`send(mode="immediate")` without changing the session's output/permission sink.
Task completion closes input admission and waits for reserved deliveries; an
old idle event cannot finish a task before its newly submitted input is echoed.
Foreground yield additionally waits for a user turn after that echo, while
session-wide cancellation still releases the task. SDK receipt is represented
by `operation.delivered`, not `operation.done`, and remains a delivery-only
durable receipt. Ambiguous sends never fall back or retry. Before-send startup/
idle races, images, automated Mochi inputs and ACP providers use the original
FIFO; pending input reservations retain their FIFO positions on fallback.

### Dashboard and portable references

Dashboard owns a lifecycle-cancelled three-minute catalog polling loop, replacing
the normal five-second loop only on that tab. `refreshDashboard` combines the
existing authenticated/paginated `chat.list` calls into a single snapshot with
per-machine failures and bounded concurrency. It compares revision/generation
and visible metadata without fetching transcripts or registering/resuming chats.
Fullscreen/keep-awake and sensor/landscape orientation changes are scoped to the
visible foreground page. The landscape choice and original orientation policy
are saved across Activity recreation; the prior policy is restored on exit.
MainActivity handles orientation/window-size changes without recreation, letting
Compose relayout while retaining its connection and pending UI operation owner.
Rotation alone does not hand ownership to the background monitor or reload stores;
actual background transitions and other configuration recreation keep their
existing lifecycle and saved-state paths.
The status wall measures the available viewport, chooses rows/columns by tile
aspect ratio and fits every Chat without scrolling. Compact tiles open a detail
dialog rather than reserving space for repeated buttons.

Transfer links are a bounded, versioned, explicitly whitelisted projection of
machine credentials and Chat references. Settings owns the Data migration entry.
v2 AES-GCM links carry a fresh random key with the ciphertext and are bearer
capabilities, not password-protected secrets. Legacy v1 PBKDF2/password decoding
remains supported. OAuth account state and pending actions are excluded.
Decryption/preview never contacts a Bridge. Confirmed imports validate
identity collisions and deletion tombstones, persist machine credentials through
MachineStore and new references through ChatStore, then let normal synchronization
recover history. The two stores are not a cross-store transaction: failures report
incomplete imports, preserve existing chats, and permit idempotent retry.

### Shared deletion and terminal creation

Bridge chat deletion is an authenticated control action serialized against chat
request admission and prompt/event state. It atomically replaces chat metadata
with a persistent tombstone and removes chat-owned journal, receipts and image
rows. Idle provider processes, subscribers and history snapshots are released;
native provider session files and workspaces remain untouched. Tombstones survive
restart and prevent old clients from recreating the same identity. Android stores
its own encrypted removed-ID set in the same transaction as local record deletion.
User removal also stores a durable deletion outbox entry in that transaction using
ChatDatabase's encrypted `state` infrastructure (no new database or scheduler).
Entries retain original machine/chat identity and last error, independently of the
removed row. The durable outbox StateFlow drives pending/error UI. Network retries
pass the store durability barrier; a process-wide mutex and existing foreground/
bounded background ownership handoff serialize attempts. Cancellation leaves the
intent retryable; a lost acknowledgment safely repeats the idempotent control action.
Local cached busy flags never veto local removal; server admission remains authoritative.
Local approvals and notifications are cleaned without sending decisions; removed-ID
guards reject late approval/unread updates as well as chat writes/imports/registration.
It consumes live deletion events and explicit paginated catalog tombstones; absent
rows alone are not deletion evidence.

Terminal `/new` uses the shared agent/workspace catalog and a numbered input
state machine on the existing command worker. `/resume` lists saved sessions for
the current Chat's agent/workspace and requires a separate `y`. It preserves the
Chat ID/title and uses advertised replay or context-only recovery without a model
prompt. Confirmation checks the captured human revision/session binding under the
runtime admission lock; stale/busy selections fail instead of retargeting.
Successful replay publishes a context boundary, the latest five message bubbles
and activity metadata to the existing journal while the session-change guard is
held. Existing messages/cursors remain valid; Android receives the new binding
and history through the same Chat subscription. Terminal deleted-chat events also clear retained transcript
rows and suppress late queued display events; numbering is monotonic.

### Compact composer

Text-only and image-enabled composers use the same `CompactComposerRow` for
actions, single-visible-line editing, send/queue and current-task stop controls.
ChatDetailScreen supplies command availability and cancellation state; the row
does not infer task completion. ImagePromptComposer retains encrypted attachment
ownership and upload logic, decoding a small inline thumbnail off the main thread.
Expanded editing and attachment/help dialogs use the existing draft rather than
introducing a second queued message or protocol surface.

### Image input

The composer copies one system-picked PNG/JPEG into encrypted private image storage.
Decode, orientation correction, downsampling (maximum 2048-pixel edge), encoding and
AES-GCM run on IO workers; thumbnails decode to at most 512 pixels. The encoder
enforces a 1 MiB upload target, reducing JPEG quality and then dimensions, or
reducing PNG dimensions while preserving alpha.
The existing 5 MiB transport/read limit still accepts older clients and history.
Only metadata enters saveable draft state, encrypted chat JSON, WebSocket events
and queued prompts.
The SQLite chat schema does not change. Foreground and background receivers apply
the same attachment reducer before accepting/starting a prompt.

Authenticated bounded HTTP uploads use the existing device and tunnel credentials,
reject redirects and verify the returned SHA-256 metadata. The bridge validates
actual PNG/JPEG decoding with Pillow (a required dependency) and stores bytes in a
separate shared-state SQLite table. Queue dispatch constructs ACP image blocks or
native Copilot SDK blob attachments only after capability checks. Image-bearing
operations run individually, while neighboring text-only operations retain batching.
Provider replay maps known image bytes back to chat-scoped metadata; unknown external
attachments are explicitly represented as unavailable, not inlined into history.

Both image stores are bounded LRU caches, not permanent archives. Android protects
encrypted draft references and durable queued/running image references, independently
of the hot message window. Bridge in-memory reference counts protect accepted inputs
until every using operation completes/cancels; restart interrupts tasks and releases
those process-local pins. New uploads have a ten-minute submission grace period.
Only incoming new image writes run retention/capacity maintenance: expire copies
older than seven days, then apply LRU eviction to fit 256 MiB. Reads update recency
without changing image age or running cleanup. Android keeps an independent age
marker beside each encrypted image, with legacy age initialized from its file time.
Downloaded history stays in memory; it neither grows disk cache nor triggers scans.
Eviction preserves text, task receipts and attachment metadata; task deduplication
still works after its image bytes have been evicted. SQLite free pages are reused;
the database file need not immediately shrink when cache rows are removed.

### Shared controller model

Mochi is an optional primary controller, AgentLink Android is the credential owner
and trusted authorization/approval/detail surface, and the terminal is another
human controller. They address the same bridge-owned workspace/chat/session/task
IDs, not shadow conversations. An explicit same-device Android Activity grants
scoped access to a Messenger service; credentials never enter Mochi tool results.

`shared_state.py` uses standard-library SQLite for the private catalog, bounded
event journal and durable task deduplication. `control.py` provides authenticated
grouped control operations. Existing attach/prompt paths register the original IDs;
all prompt execution continues through the existing runtime queue and ACP manager.
Event fan-out is connection-specific multicast and disconnect removes only that
connection. Human revisions protect Mochi continuations, independent of event
generation resets. Restart ambiguity is represented as interrupted, not success.

The stdlib transport bounds each connection's outbound bytes/message count and
pending requests. A write watchdog shuts down only a failed or stalled socket,
waking its reader/writer and removing subscriptions without cancelling accepted
operations. Reconnection uses the durable event journal. When an idle Copilot
turn outgrows the live replay window, automatic history recovery prefers a
bounded, complete journal snapshot over reloading the live SDK session.
Copilot provider fallback stores its recovery checkpoint on the existing
expiring history snapshot so identical retries reuse the projected rows.
Connection-scoped logs
associate transport failures with chat IDs, not just a localhost relay port.
Terminal stdout/stderr capture assembles complete lines per writing thread and
omits empty notices. Repeated known Dev Tunnel SSH send-window waits are counted
and summarized at most once per 30 seconds of continued reports (with remaining
counts emitted when the host output closes); unrelated diagnostics are preserved.
This limits log noise, not network backpressure itself.

The state is authoritative for accepted messages, confirmed configuration, task
status and event cursors. Pending approval decisions remain in the existing runtime
approval state machine. Drafts, scroll and folding stay client-local. Read responses
declare observation time, online state, journal truncation and page continuation;
an offline client cannot claim current remote status.

Each durable task also retains a bounded agent-answer excerpt and an independent
monotonic receipt revision. `task.read` returns the exact task without scanning
the bounded journal, so event trimming/reset does not erase its final outcome.
Queued operations do not inherit another turn's output; members of a running
batch share that turn's answer. Startup changes unfinished receipts to
`interrupted` and advances their revision, never to success. The existing JSON
task records are extended additively; no SQLite table migration is needed.
General chat snapshots omit answer excerpts to keep page payloads bounded.

## Why a Bridge Exists

Many coding agents communicate over stdio and assume a desktop/server environment. Android should not directly manage those agent processes. The bridge provides:

- Remote transport for Android.
- Agent process lifecycle management.
- Authenticated relay or private-network transport and machine pairing.
- Workspace discovery.
- Permission and approval mediation.
- Session persistence and reconnection.
- Logs and diagnostics.

## Bridge Implementation

The MVP bridge is implemented as a Python subproject under `bridge/`.

Initial choices:

- Python 3.11+
- Python standard library HTTP/WebSocket server as the default runtime path
- Authenticated Microsoft Dev Tunnels as the default remote transport
- Tailscale CLI integration through subprocess calls
- Optional FastAPI/Pydantic/uvicorn backend for future richer transport work
- Required `qrcode` dependency for compact CLI QR rendering

The Python bridge is optimized for MVP speed and cross-platform development. Users explicitly install it with Conda, uv, or Python venv/pip before startup; the bridge never creates a Python environment or installs packages at startup. The `python bridge\run.py` source helper uses the active Python environment and forwards to the package CLI without modifying that environment. Third-party bridge dependencies must be declared in `pyproject.toml` and exposed through requirements files for pip, uv, and conda installation. A later release may package it as a standalone executable so developer machines do not need to install Python manually.

Kimi Code and Qwen Code use the same persistent `AcpAgentSession` transport as
Claude, selected by a shared agent registry used for discovery and shared-control
validation. Windows npm launchers resolve the installed manifest's JS bin entry,
confined to that package, rather than executing command-shell strings. Kimi
elicitation is native; Qwen's question extension adapts to the common form
approval flow and translates validated answers back to its wire response.
Provider settings remain advertised, session-scoped configuration operations:
Android and terminal `/config` expose settings beyond model/allow-all without
adding per-provider navigation. Kimi/Qwen do not claim Claude/Copilot's extended
background-work completion guarantees.

DeepSeek Harness uses the same registry and ACP connection, with a pinned
developer-preview CLI release check. Its negotiated no-replay capability flows
through session summaries/bindings and durable shared/Android metadata.
`session.resume` is separate from history loading: it reserves the chat, restores
context, broadcasts configuration and a boundary notice, and retains the journal.
Android preserves saved messages and explicitly acknowledges unrecoverable gaps
only after synchronized idle, rather than manufacturing a history snapshot.

OpenCode uses the shared ACP session and dynamic catalog as well. Its
Windows npm launcher is the narrowly allowed extensionless `bin/opencode`
entry in `opencode-ai`, confined to the package and checked for a Node shebang.
Native executables run directly. Explicit loopback/ephemeral-port/no-mDNS
arguments override local network configuration for its backing HTTP server.
EOF shutdown gives its wrapper/native process time to exit normally.

Shared renaming uses `chat.rename`, serialized against prompts/config/session
changes. Native Copilot uses name set/get confirmation as described above.
Qwen's ACP `renameSession` extension is reused on its owning live
process, or a temporary initialized process for a closed session. Only explicit
method-not-found selects the Bridge fallback; other errors remain failures.
`session_titles` stores aliases by agent/canonical workspace/session separately
from Chat lifetimes. Confirmed `chat.title` journal events persist monotonically
versioned metadata and notify terminal/phone subscribers. Attach status snapshots,
session bindings and catalogs carry the same title version; Android foreground
and background owners apply it without replacing transcripts or checkpoints.

## App Modules

### Android streaming and persistence

Tool activity now has a summary plane and an on-demand detail plane. `ToolDetails`
stores merged ACP replacement snapshots in the existing Bridge SQLite database;
only bounded summary fields/reference/version enter the chat journal, replay,
history and Web control responses. The live local terminal observer still sees
the original tool events. Existing retained journals are projected on startup.
Tool bodies have a 4 MiB per-record and combined 64 MiB retention budget; metadata
indexes avoid scanning body blobs for quota checks. Read snapshots are immutable,
expire after 30 minutes and return JSON text in pages under 32 KiB. Authentication
and chat/ref ownership checks reuse the existing device/control boundary.

Android and Web fetch only on explicit expansion, page navigation or refresh.
Running-version changes do not initiate reads; a transition to completed/failed/
cancelled refreshes only an open card. Closing/navigation/backgrounding cancels
requests, including Android HTTP body reads. Android caches first pages using
RecordCipher in an 8 MiB no-backup cache; Web keeps at most 128 pages in memory and
clears them at logout. Detail reads do not affect event cursors or task state.
Bridge, App and Web must be updated together; no compatibility negotiation, new
service, polling loop or generic delta protocol is introduced.

The current single app module uses a shared, ordered `ChatStore` rather than
serializing the lifetime chat collection for each token. `ChatDatabase` stores
encrypted message/approval records separately from chat metadata. The single IO
writer batches changed rows, commits cursor/effects together, and supplies a
durability barrier before network sends. Activity/service socket ownership remains
explicit, but both owners use the same cache, write queue and failure state.

Android Chats ordering is a separate `chatOrder` ID list in the existing encrypted
`state` table, exposed by `ChatStore` as a StateFlow. Compose previews long-press
reordering and edge scrolling, then stages one write on release through the
existing IO writer/error surface. It never writes captured Chat objects back.
Only Chats applies the saved positions: catalog ownership and Dashboard priority
ordering remain unchanged. Unknown/deleted IDs are removed and new chats append.
No new dependency, schema version, Server API or cross-device synchronization is
needed.

The socket reader parses events and reduces tool JSON off main. `ChatEventPump`
combines only adjacent compatible text/thought deltas or full tool snapshots; it
keeps controls ordered, bounds queued work, and delivers small main-thread batches.
The UI still owns its Compose state and applies the resulting callbacks on main;
this is not a wholesale migration of UI business logic to a worker.

Completed history is paged from disk; the live working set is a recent window plus
unfinished-turn rows. Markdown parsing uses background conflated snapshots and
bounded display pages. See `android-app.md` for thresholds and exceptions.

Robolectric and OkHttp MockWebServer are test-only dependencies, added to exercise
real SQLite transactions, legacy migration, large encrypted records, rollback,
bounded history growth, and WebSocket durability ordering on hosts without a device.
These tests do not establish phone frame-time or heap/GC performance.

Compose saveable state holders isolate chat drafts/navigation from reconnects
and other chats. New-session lists are keyed by computer/agent/mode, and modal
request identity prevents late responses from reopening dismissed dialogs.
Configuration/recovery applies against current chat state rather than the dialog's
old message snapshot. Explicit mobile stop uses the existing exact-task control
API; authoritative events, not cancellation acknowledgement, settle busy state.

Planned Android modules:

- `app`: Android entry point and navigation.
- CameraX and ML Kit Barcode Scanning in `app` for QR-based machine pairing.
- `core:model`: shared domain models such as Chat, Machine, Workspace, Approval.
- `core:acp`: ACP JSON-RPC models and protocol handling.
- `core:bridge`: bridge API client and connection manager.
- `core:security`: permission policy and approval state.
- `feature:chats`: chats list and chat detail.
- `feature:machines`: machine management.
- `feature:approvals`: approval center.
- `feature:diffs`: diff viewer.
- `feature:logs`: logs and command output.

The current Android skeleton starts as a single `app` module. The module boundaries above are the target split once the pairing and machine-management flow stabilizes.

## Domain Model

### Machine

Represents a remote environment that can run the bridge.

Important fields:

- `id`
- `displayName`
- `endpoint`
- `authState`
- `connectionState`
- `pairingState`
- `bridgeVersion`
- `supportedAgents`

### Workspace

Represents a project directory on a machine.

Important fields:

- `id`
- `machineId`
- `displayName`
- `absolutePath`
- `isFavorite`
- `lastUsedAt`

In ACP, the selected workspace maps to:

```json
{
  "method": "session/new",
  "params": {
    "cwd": "/absolute/path/to/workspace",
    "mcpServers": []
  }
}
```

### Chat

Represents the user-facing task/thread.

Important fields:

- `id`
- `title`
- `machineId`
- `workspaceId`
- `agentId`
- `acpSessionId`
- `acpSessionResumable`
- `status`
- `permissionMode`
- `createdAt`
- `updatedAt`

### Approval

Represents a user decision requested by an agent or bridge.

Important fields:

- `id`
- `chatId`
- `machineId`
- `workspaceId`
- `type`
- `riskLevel`
- `summary`
- `details`
- `status`
- `createdAt`
- `decidedAt`

## Connection Model

The app uses machine-level HTTP calls for setup and discovery, and chat-scoped WebSocket channels for interactive agent work.

Machine setup/discovery remains machine-scoped:

```text
Android -> Machine A bridge HTTP: pairing, health, agents, workspaces
Android -> Machine B bridge HTTP: pairing, health, agents, workspaces
```

Interactive work is chat-scoped. The target architecture is one persistent logical WebSocket channel per active chat:

```text
Chat 1 -> Machine A bridge WebSocket -> Bridge ChatChannel(chat_1) -> ACP Agent Session
Chat 2 -> Machine A bridge WebSocket -> Bridge ChatChannel(chat_2) -> ACP Agent Session
Chat 3 -> Machine B bridge WebSocket -> Bridge ChatChannel(chat_3) -> ACP Agent Session
```

Each chat channel reconnects independently. A failure on one chat must not affect other chats on the same machine or chats on other machines.

The previous one-shot request WebSocket model (`open WS -> send one prompt -> wait for bridge.done -> close`) is transitional only. It is not reliable enough for long-running agent turns, approvals, mobile network transitions, or replay after disconnect.

## Persistent Chat Channel Target Design

Each active chat has a bridge-side `ChatChannel` with:

- `chatId`
- `machineId`
- `agentId`
- `workspacePath`
- `acpSessionId`
- current status: `idle`, `busy`, `waitingApproval`, `disconnected`, or `failed`
- active `operationId`, if any
- recent event log / ring buffer
- pending approval references
- one active prompt operation and a FIFO of queued prompt operations

Android has a matching `ChatConnection` with:

- WebSocket state: connecting, connected, reconnecting, disconnected
- last received `eventId`
- local cached timeline
- local input/composer state
- the persisted ACP session ID and whether at least one prompt has made it resumable

The bridge is authoritative for active execution status. Android may cache status for UI, but it must converge back to bridge state after reconnect.

### Event Replay

Bridge emits every chat-visible event with a monotonically increasing `eventId` scoped to `chatId`.

On reconnect, Android sends `lastEventId`:

```json
{
  "type": "chat.attach",
  "chatId": "chat_123",
  "sessionId": "sess_abc",
  "sessionResumable": true,
  "lastEventId": 128
}
```

The bridge replays cached events with `eventId > lastEventId`, then sends the current `chat.status`. This prevents lost tool updates, approval requests, and `done` events across mobile network interruptions.

### ACP Session Binding

The Bridge emits a replayable `chat.session` event whenever a Chat creates, restores, or replaces its ACP session. Android immediately stores `sessionId` and `resumable` in encrypted Chat storage and includes them on future attach, prompt, and config requests.

An ACP session created only to read config options may be an empty shell that the agent cannot list or load yet. Its binding has `resumable=false`. After the first successful `session/prompt`, the Bridge emits the same binding with `resumable=true`.

After a Bridge restart, the first request for a bound Chat restores the supplied session ID before doing more work. If a non-resumable empty shell no longer exists, the Bridge may create a replacement and reports the old ID in `replacedSessionId`. A missing resumable session is an error and must never be silently replaced. Once a live session exists for a Chat, it remains authoritative over stale session IDs captured by already queued prompt requests.

Session lifecycle changes are serialized per Chat, so attach recovery, recent-history loading, config changes, and prompts cannot stop or replace one another's ACP process. Attach reads an existing live binding without waiting for the active prompt, preserving reconnect and event replay while work is running. Different Chats use different lifecycle locks and remain concurrent.

If Android's `lastEventId` is older than the bridge cache window, the bridge returns a resync-required event so Android can call `session.loadRecent` or ask the user to reopen the session.

### Operation Lifecycle

Copilot uses the pinned Python `microsoft-copilot-sdk==2.0.1` dependency (protocol v4) and the installed
CLI's native stdio transport by default. It does not download another CLI or
change the selected model. `copilot_session.py` projects native events onto the
existing wire updates; Android, terminal, and Mochi keep the same API.
The SDK v2 client explicitly selects `RuntimeConnection.for_spawned_stdio`,
not its default in-process runtime. Process working directory belongs to that
connection; `mode="coding-agent"` preserves coding-agent defaults. Permissions
and streaming callbacks use the nested session `permissions` and `events` options;
protocol types come from the public `copilot.rpc` namespace. Resume retains the
saved model and uses `continue_pending_work=False`. The package rename does not
change persisted session IDs or the Bridge journal format. Remove the old
`github-copilot-sdk` distribution before installing the new one because both own
the `copilot` Python package.
The adapter continuously consumes session events on a dedicated thread, while
permission decisions run outside the SDK event reader. Root `assistant.idle`
releases only the foreground slot after the user turn starts; `operation.background`
keeps its receipt nonterminal until root `session.idle` (excluding autopilot pauses).
The next FIFO batch can start before background work finishes. `chat.activity`
and attach snapshots independently carry background activity and schedule count.
Turn/interaction and tool ownership keep earlier output and approvals attached
to their origin; autonomous turns are session-scoped, not new human task results.
Neither `send()` acknowledgement, `assistant.message`, child idle, nor
`assistant.turn_end` releases the foreground slot. Native session idle includes
background agents and attached shell commands. Errors and connection
loss fail visibly; a heartbeat detects a dead transport without limiting task
duration. A completed streaming message does not repeat its earlier deltas.
Live-session history reads reuse the native session rather than stopping it.
See [session lifecycle design](session-lifecycle.md).

`--copilot-transport acp` explicitly selects the old compatibility path. It lacks
the native backend's whole-session/background completion guarantees. Claude Code
uses the version-checked Claude ACP adapter. A failed native startup never
silently switches transport. `acp_connection.py` owns a continuous ordered
reader, request-ID routing, bounded buffering, and non-blocking reverse-RPC
workers. The Claude adapter's negotiated async-task extension supplies task
state; prompt return alone does not release announced background tasks.
Native child sessions are not negotiated, and child-attributed text is activity
rather than a root answer. Generic ACP keeps capability-based list/load/resume;
Copilot's native SDK remains independent of the ACP transport.

Prompt, session load, model changes, and approval decisions are operations inside the chat channel. Each operation has an `operationId`.

```text
Android -> chat.prompt(operationId)
Bridge  -> operation.accepted(operationId)
Bridge  -> chat.status(busy)
Bridge  -> session/update(eventId, operationId)
Bridge  -> operation.done(operationId)
Bridge  -> chat.status(idle)
```

Android should not infer chat busy/idle from WebSocket open/closed state. WebSocket connectivity and agent execution status are separate state machines.

### Queued Prompt Operations

ACP prompt turns are serial within one session. AgentLink therefore queues every `chat.prompt` at the bridge instead of issuing overlapping `session/prompt` requests. A per-chat worker runs one prompt at a time; workers for different chats remain independent. At each turn boundary, the worker atomically drains every prompt already waiting, preserves their FIFO order, joins their text with blank lines, and sends the result as one ACP prompt. Prompts accepted after that drain wait for the following batch.

```text
Android -> chat.prompt(op_1)
Bridge  -> operation.accepted(op_1, state=starting)
Bridge  -> operation.started(op_1)
Android -> chat.prompt(op_2)
Bridge  -> operation.accepted(op_2, state=queued, queuePosition=1)
Android -> chat.prompt(op_3)
Bridge  -> operation.accepted(op_3, state=queued, queuePosition=2)
Bridge  -> operation.done(op_1, queueRemaining=2)
Bridge  -> operation.started(op_2, batchSize=2)
Bridge  -> operation.started(op_3, batchSize=2)
Bridge  -> ACP session/prompt("op_2 content\n\nop_3 content")
Bridge  -> operation.done(op_2, queueRemaining=1, batchSize=2)
Bridge  -> operation.done(op_3, queueRemaining=0, batchSize=2)
Bridge  -> chat.status(idle)
```

Each batch member keeps its own operation ID and receives individual `operation.started` and `operation.done` events so Android can move each user message into the timeline and reconcile replay idempotently. ACP updates for the combined turn use the first member's operation ID. The chat stays `busy` between batches and becomes `idle` only after the queue drains. Prompt operation IDs are idempotency keys. Android persists a removal tombstone and retries it on the ordered chat channel; reconnect sends cancellation-only tombstones before normal queued prompts and never resends removed content. The Bridge also records cancellation that arrives before its prompt, preventing a late frame with that operation ID from executing. A queued prompt can be removed before the batch snapshot; a member already drained into an active batch is not silently cancelled.

The WebSocket reader and writer run independently so the bridge can accept queue and approval messages while an ACP prompt request is still running. Chat events are serialized through the connection writer and remain replayable by `eventId`.

### Optional local terminal client

`start --interactive` adds a `TerminalClient` alongside the standard-library
server. `prompt-toolkit` is an explicit optional dependency (`interactive` extra):
its full-screen `Application` owns one input buffer and a separately focusable
conversation control. It is not a PTY wrapper around an agent CLI.
The ACP process retains its dedicated protocol stdin/stdout.

`FullScreenTerminal` renders a header, scrollable conversation, status area and
compact input. A 100 ms event drain and diff-based redraw preserve drafts/focus.
Tab switches focus; Enter toggles a tool/group; arrows and page keys navigate.
Mouse clicks also toggle. Browsing freezes following and End resumes it.
`DraftControl` explicitly focuses on click and resumes following even if input was
already focused during a mouse scroll. Printable keys/bracketed paste in conversation
focus transfer to the input buffer without submission. Returning to input or
submitting resumes following; switching focus into conversation alone does not pause
it. A pre-render focus transition check also covers returning from config/pairing.
Lines
are wrapped by cell width so long unbroken output remains keyboard-accessible.
Operation acceptance supplies the single user-message echo.

`Transcript` retains at most 160 entries and roughly 2 Mi characters across chats,
128 Ki characters per text entry, and 64 tools per task group. Tool projections
have a 32 Ki-character traversal budget and bounded nesting. Partial fields
preserve prior values; supplied content arrays replace rather than append.
Tool identity includes chat and operation. Expansion/page state survives updates;
completed tool groups remain in the bounded view and failed titles stay visible
even while collapsed. Overflow/eviction is explicit and affects no Android events.

Agent replies use the existing safe Rich/markdown-it renderer. Each changed small
message is rendered in place, including unfinished syntax, not appended a second
time on completion. Cached rendered rows are bounded by retained entry count and
invalidated by revision/width. Replies over 8 Ki characters use explicit source
pages; tools use literal JSON detail pages. This avoids arbitrarily expensive
Markdown/layout work while keeping bounded retained content accessible.

Explicit `/copy` and conversation Ctrl+Y snapshot retained source and write it
to a local clipboard utility in a worker thread. No remote OSC52 or shell
interpolation is used; contents travel via stdin, with bounded timeouts and
explicit errors. A left-button drag selects displayed text without Shift, and
Ctrl+Y copies that selection instead of the focused entry's source. Dragging
does not activate a tool. The right-side scrollbar supports track clicks and
thumb dragging through retained rows while pausing auto-follow; End resumes it.
`/mouse` dynamically disables app mouse reporting for native
terminal selection. Android wraps each message body in SelectionContainer and
uses long-press selection and the system copy menu for rendered text, plan steps
and tool details on the current page, without Copy all buttons. The code-section
copy action retains the original source. A 128 Ki UTF-16 limit rejects oversized
code-section writes without replacing the clipboard; there is no extra transcript
cache or continuous clipboard work on streaming updates.

Android selection regressions use Compose UI tests on Robolectric with native
text metrics at the minimum supported API level. They exercise long-press and
the system-menu copy callback on real message, plan and tool-detail composables,
rather than testing only the clipboard helper. Test libraries are debug/test-only.

Only agent replies are formatted: prompts, labels, tool summaries and approval
details remain literal. Remote control sequences are removed before parsing;
only locally generated styling is decoded into prompt-toolkit formatted fragments.
Hyperlinks are displayed as text, images as placeholders; no remote resource is
fetched and no code executes. Width follows the terminal and `NO_COLOR` disables
color. Table columns use folding rather than ellipsis overflow. Layouts whose
nesting or column count cannot fit the terminal display original text with an
explicit notice, rather than silently losing content. Raw HTML is not supported.
Python-side runtime/tunnel output is captured into bounded literal notices while
the alternate screen is active. `/qrcode` (alias `/pairing`) exposes the original startup QR/link
in a separate scrollable view, not in the retained transcript.
Interactive startup stores this display without printing it; other server modes
retain the startup QR/link output.

The runtime's optional `LocalClient` observer receives request metadata and each
new sequenced event before fan-out. It does not register as the Android chat
emitter, so phone attach/reconnect cannot evict it and it cannot evict the phone.
Terminal prompts use `websocket_responses` with a unique operation ID and the
selected chat's agent, workspace and latest session binding. Existing queue,
batching, approval and replay behavior is reused without a new wire protocol.
Terminal-created chats are local metadata only, not new Android chat cards.

Each observed chat has a stable per-run number. Optional `chat.attach.chatTitle`
metadata labels the terminal with the phone's title; older clients fall back to
workspace/agent plus a bounded first observed prompt excerpt. Labels are plain,
single-line text and never routing keys. `/chats` takes a snapshot of numbered
choices; input outside the snapshot is rejected rather than sent as a prompt.
The sole known chat is selected automatically only while input is empty and no
selection exists. Additional attaches and background reconnects never change it:
Android startup/monitor attachments do not identify foreground focus. Discovery
only queues metadata; selection and notices happen in the terminal render loop.

The observer enqueues only bounded display projections and updates session/status
metadata under a local lock; it does not perform input or terminal writes under
the runtime event lock. Rendering consumes reply fragments every 100ms. Queue
overflow is explicitly reported and affects only terminal display. The terminal
owns no full history; selected-chat output is live-only. `/approvals` queries the
runtime's authoritative, unexpired pending requests rather than relying on the
display queue. Local input releases its lock before calling the runtime.

Slash completion combines reserved AgentLink commands with advertised agent
commands. `/model` runs configuration requests in worker threads, shows actual
agent-provided choices, and verifies the confirmed value. Chat/session selection
is pinned to the request. The runtime reserves idle chats across config changes,
rejecting prompts/history/config races. Session mismatches are checked under the
agent's chat lock. Configuration responses are sequenced/broadcast to the phone
and observer without another attach. Terminal `/resume` restores a saved session
inside the current shared Chat, as does Android's in-chat resume.
`/allow-all` uses the same `ConfigPicker` and async config request path, matching
Android's normalized permission option names. Boolean options become string-valued
Off/On choices; select options keep advertised values. A separate confirmation
state requires `y` after choice selection, displays the shared chat/current/target
values and risk, and never resolves pending approvals. Boolean confirmation accepts
the agent's boolean or equivalent string result; success still requires the
requested value. The status area displays the latest permission configuration.

Interactive pairing uses a bounded confirmation broker with the same runtime
console lock. `/pair y|n` answers a displayed request; there is no competing
`input()`. Exit or timeout denies approval. A single asyncio input/render loop
runs on the main thread; the stdlib listener runs in a joined background thread.
Shutdown closes terminal state, denies pairing and stops the HTTP server; already
started config workers finish within the agent's request timeout.

### Runtime log summaries

`ConsoleLog` consumes new business events at `_append_event`, before transport
fan-out. It never changes the wire event or its replay record. Transport callbacks
do not log each delivery, and chat attach logs one replay-count summary. Unsequenced
one-shot responses are observed separately; legacy history loads summarize the
response rather than replaying tool logs.

Metadata-only summaries are keyed by `(chatId, operationId)` with sparse tool-state
tracking by `toolCallId`. Completed/failed/cancelled operations release their state.
The logger stores counters, timing, identifiers and statuses, never message bodies.
State is capped at 256 operations and 512 tool/approval entries per operation;
capacity loss produces a warning rather than unbounded growth.

The CLI owns a single progress worker, started with the server and joined on exit.
Using a monotonic clock, it reports each active operation at most once per 15
seconds, including quiet periods and approval waits. Concurrent console writes
are serialized. Pairing input defers routine output into a counter, not a backlog;
warnings and errors can still interrupt the prompt. Dev Tunnels subprocess output
is outside this gate. Log-level filtering never changes Android event delivery.

### Recovery and ownership

Bridge supervises the Dev Tunnels child separately from the local listener and
agent runtime. CLI-managed reconnects do not trigger replacement. A child exit
or terminal host connection failure triggers bounded replacement at the original
endpoint; authorization failure during replacement requires interactive sign-in.

Persistent chat channels are implemented. One-shot requests remain for bounded
discovery, history and configuration operations.

Android distinguishes transport connectivity, last synchronization time and remote
agent status. A failed connection does not imply an idle agent. Authentication
failures require explicit retry/re-pairing rather than endlessly retrying unchanged
credentials. Bridge device credentials survive restart. For account-paired
machines, a shared account service obtains fresh connect tokens on network workers;
legacy QR headers are not automatically renewed.

`TunnelAccounts` implements the two providers' device authorization flows and
the documented Dev Tunnels REST contracts using the existing OkHttp dependency.
It owns encrypted identity credentials, bounded pagination, account-bound relay
caching, and the asynchronous locally confirmed pairing client. The UI and
background service inject the same relay-header resolver into `BridgeClient`, so
HTTP and WebSocket handshakes use consistent credentials without blocking the UI.
Device authorization avoids an embedded browser, callback URI or client secret;
it requires copying a short code into the provider's external browser.

The bridge advertises labelled tunnel ports and serves bounded account-pairing
requests separately from QR token redemption. A console-confirmation lock prevents
overlapping prompts. Discovery through Microsoft management infrastructure needs
no AgentLink cloud server, but still depends on supported provider authorization.
Microsoft requests the explicit delegated resource scope `/all` on initial login
and refresh, rather than `.default`. A live personal-account test using AgentLink's
own client ID confirmed authorization, refresh-token issuance and HTTP 200 from
the tunnel-list API after the old request failed with a browser "code expired"
message. Login is restored with the corrected scope. Actual refresh, connect-token
issuance and full physical-phone pairing/connection remain separately unverified.
Computer-side Dev Tunnels login and QR pairing remain independent and available.

Tool state is reduced from ACP partial updates. Absent fields preserve their previous
values; supplied content collections replace the collection. The client retains
content blocks, diffs, raw input/output and locations rather than flattening the
wire event into a lossy activity title.

Pending approvals have encrypted local persistence and an authoritative bridge
snapshot on attach, independent of event cursors. Decisions are not considered
successful until acknowledged. Expiration is a terminal event, not a silent
transition back to busy.

Foreground and monitor callbacks share approval-notification reconciliation, using
the encrypted approval records as the known-ID set rather than a socket-local
replay flag. Each newly discovered unexpired request gets its own notification on
a dedicated high-importance channel, including requests first found in a snapshot.
Chat/request intent extras route to the exact card. Notifications expire locally
and are cancelled on authoritative resolution; notification actions cannot decide
permissions. Local deadline checks only disable decisions, not confirm resolution.

Recent ACP history is an explicitly paged snapshot with tools and plans retained.
Older pages come from an immutable bridge snapshot and never reload an active ACP
process. Event-gap recovery waits until the agent is idle and advertises incomplete
history until recovery succeeds. The event ring remains bounded and in memory;
this is not a durable, complete audit log across bridge restarts.

While the UI is foreground it owns chat sockets. Background task monitoring hands
ownership to a bounded foreground service, which persists events and raises
completion/approval notifications. Returning to the UI first stops service-owned
sockets, then reloads durable state. Monitoring ends with tasks or a time/platform
limit; it does not promise delivery after force-stop, system termination or relay
credential expiration. No cloud push infrastructure or always-on tunnel is required.

## ACP Boundary

ACP is used for agent lifecycle and conversation messages:

- `initialize`
- `session/new`
- `session/load`
- `session/resume`
- `session/prompt`
- `session/update`
- `session/cancel`
- `session/close` when supported

App/bridge management is outside core ACP:

- machine registration
- QR-based machine pairing
- authenticated relay and private-network endpoint discovery
- workspace discovery
- agent discovery
- bridge health
- approval routing
- audit events

These bridge APIs must be documented in `acp-bridge-contract.md`.

## State Principles

- Use explicit state machines for connection and prompt lifecycle.
- Persist enough state to recover the UI after app restart.
- Treat bridge state as remote truth for active agent execution.
- Treat local app state as cached control-plane state.
- Never hide machine/workspace context in a chat view.
