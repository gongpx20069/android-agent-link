# Android App

This document describes the current AgentLink Android client implementation.

## Rotation and Activity lifetime

MainActivity handles orientation and window-size configuration changes in place.
Compose receives the updated configuration/constraints and relayouts, without
destroying the UI's connection owner, handing tasks to the background service,
or reconstructing encrypted stores solely because the phone rotated. Ordinary
background/foreground ownership rules remain unchanged. Other Activity recreation
still restores the selected tab/chat, dashboard controls and saveable text drafts.
Robolectric tests run the real Activity on API 28/35, repeatedly changing portrait/
landscape configurations and separately recreating it; hardware Keystore and real
phone transport behavior are not inferred from these tests.

## Copilot session names

The existing Rename command sends the shared rename request; with an updated
Server using native Copilot SDK transport, it also sets and confirms the original
Copilot session name. Update/restart the Server as well as the app when deploying
this fix. Bound native Copilot names are limited to 100 characters; a rejected or
unconfirmed native rename stays a visible error instead of pretending an alias is
the native title. Unbound chats and providers without naming RPCs retain Bridge aliases.

## Immediate Copilot input

The existing Add action sends text to native Copilot during active foreground
work. A `sending` acceptance stays in the pending list. `operation.delivered`
moves it into the user timeline with a localized receipt-only label, without
replacing the original active operation or notifying completion. The same path
handles live events, replay and background monitoring. `delivery_unknown`
removes the item from automatic retries and shows an explicit do-not-resend
warning. Per-message delivery labels persist in encrypted Chat storage.
Other providers, image inputs, automatic follow-ups and startup/yield races keep
the queue; a previously queued operation is not overtaken. Update and restart
the Server as well as updating Android to enable native immediate input.

## Dashboard and phone transfer

The Dashboard tab displays a single-screen status wall, not a scrolling list.
Rows, columns, spacing and text density adapt to the available width/height and
Chat count, including landscape and fullscreen. All tiles stay in the viewport;
very dense walls abbreviate labels, and tapping a tile shows readable details,
highlight acknowledgement and an Open action (disabled for stale states).
While visible, the page follows the device sensor even when system auto-rotate is
locked. Landscape explicitly selects either landscape orientation; Auto rotate
returns to sensor-driven rotation. This selection survives Activity recreation,
and leaving/backgrounding the page restores the previous orientation policy.
Pastel block backgrounds distinguish working (blue), approval (amber), ready
(mint), failed (rose), interrupted (peach), unconfirmed (lavender) and stale (gray).
Status text remains visible; color is not the only indicator.
The page uses its own compact header instead of the repeated AgentLink app bar,
with a neutral canvas, grouped controls and softly shaded cards. Chat names take
priority; larger tiles add a machine label and status badges. Dense tiles replace
the Updated badge with a yellow dot while retaining the outline and accessible
update label.
Each tile has a static, equal-length status strip in its state color, never a
percentage or animated progress indicator. Tiles sort by attention priority:
approval, failed/interrupted, stale/unconfirmed, ready, then working. Stale cached
states never rank as live approvals. Equal-priority tiles keep their catalog
order; each unified refresh reorders the wall when statuses change.
Dashboard, navigation, Settings and Data migration use the selected app language.
Entering it
checks the shared catalogs immediately, then refreshes all saved machines every
three minutes while the page is in the foreground. It replaces the regular
five-second foreground catalog poll on that page; existing task/approval sockets
are not cancelled. No transcript or model prompt is fetched for the dashboard.
Checks are read-only, paginated, and limited to four concurrent machines.
One completed refresh updates the cards together. Unavailable computers retain
explicitly stale cached cards and show an error instead of appearing idle.
Changes to catalog revision/generation or displayed state, and newly discovered
chats after the first snapshot, receive a bright yellow outline and an Updated
label (or a dot on dense tiles) without replacing the status background.
Highlights remain until dismissed; dashboard viewing does not mark chat messages read.

The page keeps the screen awake only while visible in the foreground. Fullscreen
hides app/system bars; its exit button or Back restores them. Leaving the page or
backgrounding the app restores normal screen timeout. This is not a wake lock,
screen-unlock mechanism, or a guarantee against OS battery/thermal restrictions.

Settings > Data migration opens a full-height picker for individual machines and
Chat references. Selecting a Chat includes its machine authorization; toggling a
machine selects/deselects its Chats. Export and copy link is one explicit action,
without a password field. The v2 `acpclient://transfer#...` link carries its random
encryption key: possession alone grants computer access, as the warning explains.
Copy uses sensitive clipboard metadata; the dialog blocks screenshots and does
not save links in recreation state. Both phones need a v2-capable app. Open the
link on another phone to preview it automatically, or paste it into Settings >
Data migration > Import and preview (the Machines pairing-link input also routes
transfer links). Names/endpoints/Chat titles and counts precede explicit import.
Older v1 links still require the original user-set export password; the UI offers
re-exporting with the updated app as the alternative.

Transfer includes device bearer tokens and freshly resolved tunnel-connect
authorization, not GitHub/Microsoft access/refresh tokens. Account bindings are
not copied to a new phone. Imported tunnel authorization expires: pair again via
QR or signed-in account discovery to renew it. Both phones share the exported device identity and revocation.
Chat references include IDs, titles, workspace/agent and native session binding,
not transcripts, image bytes, drafts, queued prompts, approvals or IPC grants.
History comes from the existing Server recovery path where supported.
Matching machines update credentials; identity/endpoint conflicts and locally
deleted chats are rejected. Existing chats/history are preserved. Storage failures
are explicit; a partially saved import can safely be retried.

## Compact chat composer

The default composer is one 48dp-high row (it accommodates larger accessibility
fonts): actions/attachment thumbnail, one visible line of text, an optional stop
icon while busy, and an arrow send/queue button. Every icon has a localized
accessibility label and a 48dp touch target. Text and image flows share this row.
Newlines are preserved in the draft; Actions > Expand editor opens a multiline
dialog without sending or clearing it.

Actions contains Attach image, preview/removal for a selected image, image/storage
help, and the existing agent commands. Commands retain their original session,
busy, connection and approval gates and are disabled during image processing.
There is no permanent command strip, image-limit text, cache notice or second
stop row. A selected thumbnail replaces the actions glyph, not the input row.
Image processing and cancellation progress occupy their respective buttons;
explicit errors, session updates and real queued tasks remain visible when needed.
Stopping still targets only the current task and never submits or erases a draft;
sending a follow-up remains available while the task is busy.

## Single-image input

The image-enabled composer supports one PNG/JPEG, with or without text, using the
system Photo Picker and its document-picker fallback; no broad gallery permission
is requested. A selected image is copied immediately, oriented and downsampled off
the main thread. Source files are limited to 20 MiB and 16 million pixels; normalized
uploads are automatically compressed to at most 1 MiB. JPEG encoding tries quality
90/80/70/60 before reducing dimensions; PNG retains transparency and reduces dimensions
when needed. Each pass checks the actual byte count. Processing is cancellable between
passes, and the preview shows the final compressed image. Re-encoding removes source
EXIF metadata. The Bridge's 5 MiB transport limit remains for compatibility.

Preview/removal, a progress indicator and explicit retryable errors accompany the
draft. Per-chat saveable state retains metadata across chat/tab navigation and normal
activity recreation; bytes remain encrypted under a dedicated Android Keystore key
in `noBackupFilesDir`. Upload failures keep the draft, and submission validates the
original chat/machine/workspace/session binding. History thumbnails load from the
encrypted cache or authenticated download; tapping opens a larger preview.

Queue persistence and both connection owners preserve image metadata on reconnect.
Copies are immutable and hash-verified. Each phone automatically makes room below
its 256 MiB image quota when a new image is prepared for upload: first remove copies
saved more than seven days ago, then evict least-recently-used copies as needed.
Reads refresh recency, not the independent saved-age marker. These checks run once
per incoming image write (also for duplicates), never on a timer, startup or browsing.
Encrypted per-chat draft references survive recreation; removing/replacing
or submitting a draft releases its old protection. Queue references and a separately
persisted operation-to-image map protect running inputs even after timeline windowing.
Completed/cancelled operations release those references through both connection owners.
Only cache files with validated image filenames are eviction candidates.

History falls back to authenticated Bridge download if its local copy was evicted.
Downloaded history is displayed in memory without repopulating disk cache or sweeping it.
If neither side retains a copy, the UI explicitly says the image was cleared or is
unavailable; chat text and metadata are not deleted. Large previews also retry the
Bridge if the local copy was evicted since thumbnail display. Quotas occupied entirely
by protected drafts/tasks still fail explicitly. An upload not accepted within the
Bridge's ten-minute submission grace period may be reclaimed under pressure.

The App and Bridge both need image-capable builds. Unsupported agents/models and old
bridges fail explicitly before image submission; there is no silent text-only fallback.

## Native coding agents

Kimi Code and Qwen Code appear through the bridge's existing dynamic agent catalog.
No vendor-specific navigation is added. `/config` lists advertised select/boolean
settings, including modes and thinking/reasoning; grouped model options are
flattened for display without changing their value IDs. Command availability
refreshes on configuration updates as well as command updates. The existing
configuration request/acknowledgement and busy guards remain authoritative.
Kimi question forms support native choices/multi-select; Qwen questions show
suggested options and accept required text answers, including custom answers.

OpenCode also uses this dynamic catalog, configuration UI, session recovery,
image input and approval cards/notifications without provider-specific app UI.
Only operations configured to `ask` in OpenCode generate approvals; its default
policy permits most operations. Structured OpenCode question forms are not
negotiated.

DeepSeek Harness uses the same agent picker, permissions and `/config` UI.
Negotiated `historyReplaySupported` persists in encrypted chat metadata and
passes through shared-catalog and foreground/background connection updates.
No-replay session pickers are labelled explicitly. Context resume retains local
messages, timeline and disk-pagination cursor, clears only provider history-page
pointers, and marks a context boundary instead of replacing the transcript.
Journal-gap recovery waits for an authoritative idle status with no background
work or schedules. A busy response keeps the live connection and defers the next
attempt; other failures retain the gap until the user taps Retry. When history
replay is unsupported, Android keeps saved messages, shows a gap warning, and
acknowledges the checkpoint without requesting replay.

## Interaction review

New-chat computer/agent choices survive catalog refreshes. Session-list state is
scoped to computer, agent and mode; late responses cannot populate another
selection. Both session pickers scroll through every returned entry rather than
silently limiting the list. Recovery and configuration dialogs require explicit
confirmation, and dismissed dialogs cannot be reopened by an older response.
Session/configuration changes use current chat state, preserving newly arrived
messages; conflicting operations block sending while retaining the draft.

The `/rename` command opens a name editor; `/rename <name>` submits directly.
It sends `chat.rename`, not an agent prompt, and does not optimistically replace
the Chat title. The title and its revision/generation persist in encrypted Chat
metadata; both Activity and background service process title events/snapshots.
Older catalog replies, replay and legacy registration payloads cannot undo a
confirmed rename. This feature requires updated App and Bridge builds.

Saveable state holders retain per-chat drafts across chat/tab navigation. A
rejected local submission does not clear the composer. The chat header keeps
identity/status visible and collapses full paths and connection diagnostics into
Details. Machines presents GitHub/Microsoft account login and discovery first,
followed by QR/link pairing and the saved computer list.

Stop current task targets its exact operation ID through `task.cancel`, never
a `/stop` prompt. The UI keeps the task busy until authoritative completion,
does not discard queued messages, and explicitly reports uncertain/error results.
Compose regressions cover selection refresh, stale list responses, full session
access, confirmation, draft retention, and stopping without submitting a draft.
Physical-device layout/frame-time acceptance remains separate.

## App identity

The app and README use the mint/lavender interlocking-ring mark introduced on
the [AgentLink website](https://gongpx20069.github.io/hi-mochi/agentlink/).
`docs/assets/agentlink-icon.svg` is the standalone vector artwork;
`docs/assets/agentlink-logo.svg` is the README wordmark.

Both manifest icon attributes use `mipmap/ic_launcher`. Android 8+ selects
the adaptive icon with a full-bleed `#192B2C` background and a transparent
108-unit foreground; the mark fits inside the central 66-unit safe circle.
Android 13+ additionally supplies a white-alpha monochrome layer for themed
icons. The unqualified vector provides a non-adaptive fallback without
density-specific bitmaps (the app minimum SDK is 26).

Completion, approval, error, and monitoring notifications use the separate
transparent white `ic_agentlink_notification` silhouette, never the opaque
launcher background. Android 12+ uses the manifest launcher icon for its
system splash; no new startup screen or delay is introduced.
`AppIconTest` checks resource selection, rendering, safe-zone geometry, and
notification icon wiring on Android 8 and 13. This branding update changes
neither application ID nor signing configuration or stored data.

## Mochi same-device integration (protocol 1)

AgentLink remains the credential-owning proxy. Mochi never receives device tokens,
relay headers, OAuth credentials, machine endpoints, or a reusable capability token.
The bridge is the shared Workspace/Chat/Task authority, not a second Mochi chat store.
Foreground Android refreshes the shared workspace/chat catalog every five seconds
(plus network time), imports exact chat/workspace/session IDs, and uses the existing
authenticated attach/replay lifecycle and encrypted chat cache for messages,
configuration, approvals and task status. Local legacy chats absent from the fully paginated catalog register using
`chat.register` with their exact chat ID, title, workspace path, agent ID and saved
session/resumability. Existing attach/prompt registration remains compatible;
discovery does not create a replacement remote chat. Registration must be
idempotent and must not replace an existing remote binding if another frontend
registered the same ID while catalog pagination was in flight.
Catalog refresh is foreground-only; existing bounded background monitoring still
handles chats handed off by the App, not perpetual discovery of new remote chats.

### Explicit IPC

- Package: `com.gongpx.androidacpclient`.
- Exported bound Messenger service:
  `com.gongpx.androidacpclient.integration.AgentLinkControlService`.
- Exported authorization activity:
  `com.gongpx.androidacpclient.integration.AgentLinkAuthorizationActivity`.
- Both exported components declare integer manifest metadata
  `com.gongpx.androidacpclient.PROTOCOL_VERSION=1`.
- No implicit intents, credential-bearing URIs or caller-supplied package identity.
  Invoke the fixed activity with `startActivityForResult`, action
  `com.gongpx.androidacpclient.AUTHORIZE`, and a fresh random `requestId`
  matching `[A-Za-z0-9_-]{16,128}`. Success returns `RESULT_OK` with **only**
  the echoed `requestId` and integer `protocolVersion=1`; denial returns cancelled.
  Re-read service status and shared state after returning.
- Service request: `Message.what=1`, `replyTo` Messenger and Bundle string fields
  `requestId` (`[A-Za-z0-9_-]{1,128}`), `method`, `arguments` (JSON object string).
  Reply: `Message.what=2`, Bundle strings `requestId`, `result`.
- Result envelope: `{"status":"ok","data":{...}}` or
  `{"status":"error","code":"...","message":"..."}`. Codes:
  `PERMISSION_DENIED`, `INVALID_ARGS`, `CONFLICT`, `NOT_FOUND`, `PROVIDER_ERROR`,
  `TIMEOUT`, `CANCELLED`. Permission/config errors may add `needsAuthorization`
  or `needsApproval`; these are hints, not authorization.
- Arguments are bounded to 128 KiB and result JSON to 256 KiB, measured both as
  UTF-8 and UTF-16 Binder payload estimates. Oversize replies fail explicitly rather
  than truncating history. Use paginated reads (`limit` 1–100, default 50).
  Requests run on IO with a 30-second outer timeout and 25-second bridge timeout,
  with at most eight active calls total and two per UID. Binder death, local timeout
  and service cancellation **do not cancel remote tasks**.

### Three tools

All remote operations require a user-granted `machineId`. Unknown arguments,
endpoints, credentials and non-Mochi `source` values are rejected.

| Method | `action` | Permission / bridge action |
| --- | --- | --- |
| `agentlink_workspace` | `machines` | read; permitted machine IDs and display names only |
| `agentlink_workspace` | `list`, `create` | read / create; `workspace.list`, `workspace.create` |
| `agentlink_chat` | `list`, `read` | read; `chat.list`, `chat.read` |
| `agentlink_chat` | `task` | read; `task.read` with exact chatId/taskId; bounded durable result receipt |
| `agentlink_chat` | `create` | create; `chat.create` |
| `agentlink_control` | `send` | control; `chat.send` |
| `agentlink_control` | `status` | safe before grant: protocol version, authorized/needsAuthorization, connected (provider transport only); granted status adds scope |
| `agentlink_control` | `cancel` | control; `task.cancel`, honest unsupported/already-started outcomes |
| `agentlink_control` | `configure` | control; returns `PERMISSION_DENIED` + `needsApproval`, never forwards configuration |

Transport lifecycle calls may also use `method:"status"` or `method:"revoke"` with
`arguments:"{}"`. Revocation deletes only the actual calling package's grant,
never a package selected by an argument; `agentlink_control` action `revoke` is
equivalent. Its result has `protocolVersion:1`, `authorized:false` and
`needsAuthorization:true`. Status includes `connected:true` to acknowledge the
reachable Android provider transport, **not** remote bridge health; individual
remote calls report bridge errors.

The additive `task` action is for authorized read-only task follow-up, not a
fourth model tool. It uses the same UID/signer/machine/read-grant checks before
dispatch and delivery. Mochi can periodically collect receipts for its own
submitted operations, including after reconnect, without keeping an IPC
subscription alive or replaying a write. Old bridges reject the unknown action
explicitly; clients must show that follow-up needs a bridge update.

`chat.send` requires `chatId`, `content`, stable `operationId`, and integer
`expectedHumanRevision` from a fresh `chat.read`. Android forces `source:"mochi"`;
an optional caller-supplied source is accepted only when already exactly `mochi`.
It returns the acknowledged task ID/state, not the completed answer; read chat
events/status later. A human revision conflict is surfaced without auto-retrying
the write or replacing the caller's expected revision. Workspace creation is
restricted by bridge workspace roots and the explicit create grant.

Trusted handoff uses the **same fixed activity**, action
`com.gongpx.androidacpclient.OPEN_CHAT` or
`com.gongpx.androidacpclient.OPEN_APPROVAL`, with `requestId`, `machineId`, `chatId`.
It validates the actual calling activity, current signer, read grant, machine scope
and remote chat before opening AgentLink's chat (including inline approvals).
Android Back returns through the activity to the caller with the same nonce-only
result. It never auto-approves or changes configuration.
The chat is imported into the existing encrypted store before navigation, so a
newly created CLI/Mochi chat does not depend on the next catalog refresh.
`com.gongpx.androidacpclient.MANAGE_ACCESS` on the same fixed Activity opens
AgentLink's trusted connected-app management screen and returns on Android Back.

### Authorization and revocation

The consent screen identifies the installed caller's label, package, UID and
SHA-256 APK signer certificate digests. The user selects machines and independent
read/control/create permissions; read is preselected, machines and write access
are not. Grants cover **all present and future workspaces/chats on selected
machines**; finer workspace/chat grants are not yet offered. Different APK signers
are supported through this explicit user consent, not signature permission bypass.
Grant records are encrypted, excluded from backup/transfer and bound to package
plus the exact current signer set. Signer changes require new consent. Shared-UID
callers are rejected because Binder cannot distinguish their packages.

Every Messenger request validates `Message.sendingUid` against installed package
identity and current signers. Remote calls recheck grants before dispatch and before
returning data. Revocation is available under **Settings → Connected apps · Mochi
access and revocation**; it blocks subsequent access but cannot undo submitted
remote work. Consent and revocation screens reject obscured touches and screenshots.

## Current Scope

The initial Android app supports machine onboarding plus an MVP chat shell:

- Compose application shell.
- Bottom tabs: Chats, Approvals, Machines, Settings.
- Chats is the default home screen. Chat status and connection status are separate;
  the last synchronization time and actionable connection errors remain visible.
- Tool cards receive only title/status and a versioned detail reference, including
  during background monitoring, replay and history loading. Expanding downloads one
  snapshot page; running tools do not poll. Refresh is explicit except for one
  automatic final-version refresh while expanded. Closing the card, leaving the
  screen or backgrounding cancels detail requests. Text remains selectable.
- Detail pagination uses an immutable snapshot, replacing the displayed page rather
  than accumulating unbounded output. First pages use an 8 MiB encrypted cache in
  no-backup storage, expiring after seven days. Errors remain visible and retryable.
  Update Bridge and App together; there is no old-client protocol compatibility.
- In-app QR scanning with CameraX and ML Kit Barcode Scanning.
- `acpclient://pair?data=...` deep-link handling.
- Manual pairing-link paste fallback.
- Pairing token redemption through the bridge.
- Secure machine storage using AndroidX Security encrypted preferences.
- Health, agents, and workspaces loading from the bridge.
- New Chat form with two modes: create a new ACP session, or open an existing resumable ACP session returned by the selected machine and agent.
- New and loaded Chats persist their ACP session ID and resumable state, then restore that exact session after Android or Bridge restarts.
- Chat list and WhatsApp-style chat detail view with full conversation history.
- Long-press a Chats card and drag up/down to reorder; holding near an edge scrolls
  the list. Release saves the order locally; cancelling discards the preview.
  Accessibility actions offer Move up/Move down. Ordinary scrolling, tap-to-open
  and left-swipe deletion remain available. This requires an updated APK.
- Manual Chats order survives restart in the existing encrypted `state` storage,
  independently of chat updates and Dashboard priority sorting. New chats append;
  deleted IDs are pruned. The order is not synced to other phones or Web.
- Chat, resolved approval, and machine list rows move left by only the fixed Delete-action width, keeping most of the row visible. Swiping right closes the action, and deletion still requires tapping Delete. Pending approvals cannot be swiped away: denial is an explicit card action.
- Chat list rows and the chat detail header show a small status dot: busy while a prompt is running, idle otherwise.
- Completed Agent responses show a red unread dot on the chat list until that chat is opened.
- On startup, Android synchronizes persisted Chats with at most three unsynchronized
  foreground attachments in flight, prioritizing the selected/busy chats. Idle Chats
  disconnect after synchronization; busy Chats remain monitored until completion.
- Foreground and background `chat.attach` requests include the phone's chat title
  as optional display metadata for the bridge terminal's numbered picker. It is
  refreshed on attachment, is compatible with older bridges, and does not mark
  a chat as focused or change session routing.
- When a prompt completes while AgentLink is in the background, Android shows one system notification whose title is the Chat name and whose body is the latest Agent response. No completion notification is shown while the app is in the foreground, and tapping a notification opens the matching chat.
- Opening a chat automatically scrolls to the newest message.
- Fixed bottom prompt box for sending chat messages.
- While an Agent turn is running, the send button becomes Add and submits the prompt to the bridge FIFO. At the next turn boundary, all prompts already waiting are shown as individual user messages but sent to ACP as one FIFO-ordered batch. Queued prompts appear in a separate pending area and tapping Remove hides one immediately while retaining a durable encrypted cancellation tombstone. Android retries pending cancellations with bounded exponential backoff, including after process restart, and never resends removed content.
- Each pending prompt defaults to an 80-Unicode-code-point preview (plus an
  ellipsis for longer text), with line breaks flattened and at most two rendered
  lines. Tap the preview to expand/collapse the original text. Expanded text
  scrolls within 120 dp; the queue itself scrolls within 180 dp so it cannot
  consume the whole chat screen. Expansion is keyed by chat/operation, and neither
  previewing nor expanding changes the saved/sent prompt or its removal behavior.
- In Chat detail, the history list and prompt composer move above the Android soft keyboard while the header stays anchored; the composer does not keep the bottom navigation bar gap above the keyboard.
- Horizontally scrollable command chips above the prompt box.
- Chat prompt WebSocket calls disable the client read timeout, send WebSocket pings, and ignore bridge accepted/heartbeat events; the bridge responds to pings and sends heartbeat messages during long-running Agent turns so idle network paths do not abort the prompt while waiting for ACP updates.
- After a local prompt is submitted, Android keeps the optimistic busy state until the bridge confirms `busy` or `waitingApproval`; an attach/replay `idle` received before that confirmation must not clear the busy indicator.
- Target chat communication uses a persistent WebSocket per open chat, with `chat.attach`, `lastEventId`, bridge event replay, operation IDs, and bridge-authoritative `chat.status`. The older one-shot WebSocket request flow is transitional.
- Bilingual UI with a Settings language selector: System, English, or Chinese. System mode uses Chinese only when the device language is Chinese; otherwise it uses English.
- Settings includes a Session load history page size, defaulting to 5 text bubbles.
  Associated tool/activity, plan and control rows are retained. Partial history is
  labelled and a Load older history action fetches earlier snapshot pages without
  restarting the agent. Opening a different session replaces the visible history
  and adopts that session's workspace instead of mixing two conversations.
- Settings includes a Feedback card welcoming feature requests, bug reports, and development collaboration. It opens a new GitHub Issue for this repository and provides the developer email `gongpx20069@vip.qq.com`.
- Built-in `model` chip that opens a model picker from ACP session config options.
- The bridge's full-screen terminal `/model` picker uses the same configuration
  operations. Confirmed config updates are sequenced/broadcast through the existing
  chat channel, so phone chips and dialogs refresh through their normal config
  event handling. Busy configuration changes are rejected by the bridge. No
  additional Android event type or subscription is needed.
- Common command chips are prioritized before other ACP-advertised commands: `model`, `resume`, and `allow-all`.
- Built-in `allow-all` opens an on/off picker when the ACP agent exposes the `allow_all` session config option.
- Agent/system message bubbles render basic Markdown: headings, bullets, quotes, fenced code blocks, pipe tables, bold, italic, inline code, and link-style text. Tables honor Markdown column alignment and scroll horizontally when wider than the message bubble.
- Message bodies, plan steps and expanded tool details support long-press text
  selection: drag the selection handles and choose the system Copy action.
  There are no Copy all buttons. Selection is limited to rendered content on the
  current page; change pages to select other content. Code sections retain their
  explicit copy action, which rejects text above 128 Ki UTF-16 code units with a
  visible error rather than silently truncating. Tool expansion is restricted to
  the header so detail selection does not collapse the card.
- Collapsible agent activity cards for ACP `tool_call` and `tool_call_update` events.
- ACP `plan` updates render as a dedicated compact progress card with step status and priority indicators; each full plan update replaces the previous card instead of appearing as a Tool Call activity.
- Approval list with approve/deny actions backed by ACP `session/request_permission`.
- Pending approvals also appear inside their chat with machine, workspace, action,
  exact supplied details and expiry. They do not force navigation away from the
  current screen. Approvals and decisions are encrypted at rest; submission failures
  remain visible and retryable. Bridge snapshots reconcile them after restart.
- Foreground completion in another chat shows an actionable in-app message;
  notification-disabled state is visible in the header and Settings.
- Background monitoring uses a bounded foreground service only for outstanding
  work, hands connections back before foreground synchronization, and stops after
  completion or platform/time limits. It cannot guarantee delivery after force-stop.
- Automatic update checks on app startup and manual update checks from Settings.

GitHub Copilot CLI uses the bridge's native SDK adapter by default. The adapter
separates foreground readiness from background completion. `operation.background`
releases the matching foreground operation without finishing tools or notifying
completion; `operation.done` follows when the background work actually settles.
Chat labels show background activity and registered schedule count independently
of foreground status. These fields survive encrypted storage/catalog/attach replay.
Foreground and bounded background connection owners continue receiving output and
approvals while the chat is ready for another message. Both Bridge and Android
must be updated for this extended WebSocket lifecycle.
`--copilot-transport acp` is an explicit compatibility option without the native
background-completion guarantee. Claude Code uses the separately installed,
version-checked Claude ACP adapter; detection does not claim authentication.
Unavailable agents cannot start chats or session-list requests. Claude model and
permission-mode pickers appear only when the session advertises those options.

Permission cards preserve exact option IDs and label persistent permission.
Questions have a separate bounded, scrollable form for text, numbers, booleans
and enumerated single/multi-select fields. The bridge validates answers before
resolving the shared pending request. Reconnect and encrypted storage preserve
the original schema/options; an answer is not an execution approval. Mochi
continues to hand off to this trusted UI, never deciding approvals itself.
Background-task updates have a collapsible count/list in the chat header and
individual activity cards. The existing busy state and prompt queue are retained.

## Pairing UX

The bridge prints both an Android pairing link and a compact CLI QR code on every startup.

The Android app supports account discovery plus the two existing QR/link paths:

1. Sign in from Machines, find computers using the same Dev Tunnel identity,
   select a computer, compare the confirmation code on both screens, and enter
   `y` at the computer console to approve (`Enter` declines).
2. Scan the QR code in the Machines tab with the built-in camera scanner.
3. Paste the `acpclient://pair?data=...` link into the Machines tab.

Account login uses the providers' OAuth device authorization flow: copy the short
code, complete sign-in in the external browser, and return to AgentLink. The app
honors polling intervals, slow-down, denial, cancellation and expiry. It never
collects a password. Microsoft device login accepts the provider's exact official
verification hosts, including `login.microsoft.com`, while rejecting lookalike
domains. GitHub authorizes Microsoft's **Visual Studio Tunnel Service**
application, whose public client ID is explicitly documented for clients by the
Dev Tunnels SDK. This is not an AgentLink-owned GitHub application.

Microsoft login uses AgentLink's publisher-owned public-client registration and
the explicit delegated scope `46da2f7e-b5ef-422a-88d4-2a7f9de6a0b2/all`,
alongside `openid profile offline_access`. Both initial login and refresh use
the same scope. The earlier `.default` request failed after personal-account
sign-in with a browser "code expired" message. On September 16, 2026, changing
only that resource scope to `/all` succeeded with the same client ID and account:
the token response granted `/all`, included a refresh token, and the tunnel-list
API returned HTTP 200. This validates real authorization and API access, not yet
actual refresh, connect-token issuance or physical-phone pairing/connection.

`agentlink.microsoftClientId` in `gradle.properties` provides the public default. An explicit
`AGENTLINK_MICROSOFT_CLIENT_ID` Gradle property overrides the environment and default;
a nonempty environment variable overrides the default. An explicit empty Gradle
override disables Microsoft login with an explanation. The release workflow can
use the repository variable or fall back to the checked-in default.
Disabled builds also reject saved Microsoft credentials for discovery
and relay requests; local sign-out remains available. GitHub and QR pairing remain
available. No user is asked to enter a client ID or change app registration.

Signed-in accounts are separate from paired machines. Discovery lists only
`agentlink`-labelled tunnels/ports from the management API. It enumerates all
regions and pagination links, deduplicating by the complete account/tunnel/port
binding, not computer name. When a labelled tunnel's global listing has missing,
empty or unlabelled/non-HTTP bridge ports, discovery reads its regional details
with `includePorts=true` before filtering it out. Identifiers are validated before
sending credentials; detail identity, labels and forwarding addresses are checked
again. Detail failures remain visible errors, not a successful partial list.
Account-paired machines
save the provider/account ID and tunnel/cluster/port binding, not an identity token
in the machine headers. Before HTTP and WebSocket connections, network workers
obtain a connect-scoped tunnel token; the in-memory cache lasts at most five minutes.
Microsoft refresh tokens rotate in encrypted storage when silent refresh succeeds.
Expired/revoked GitHub credentials require interactive sign-in again: no GitHub
client secret is embedded and no unsupported silent refresh is promised.

Signing out clears this phone's account tokens and cached relay grants and closes
account-backed foreground sockets. It does not delete chats, revoke the bridge's
device credentials, or sign the browser out. A different account cannot reuse the
previous account's relay grants. Address changes require explicit rediscovery and
pairing rather than silently sending device credentials to another endpoint.

The scanner only accepts `acpclient://pair` QR payloads. Camera permission is requested when the scanner opens.

## Storage

Chats and approvals use a process-wide `ChatStore` shared by the Activity and monitor
service. Initialization, migration, serialization, encryption and SQLite writes run
on one IO worker. UI callbacks stage changed message records and metadata, with a
100 ms write-behind interval. Adjacent text/thought deltas are combined in a bounded
event pump; fully reduced tool snapshots may replace adjacent snapshots. Control
events retain their order. UI delivery is scheduled at 32 ms intervals with a 4 ms
drain budget (one indivisible callback may exceed it). The socket reader is
backpressured at 256 queued entries or 2 MiB of estimated payload, and event delivery
pauses while pending/in-flight persistence exceeds 4 Mi characters. A single larger
event is allowed; these limits are not hard total-process memory ceilings.

Messages, chat metadata, approval records and unread state have AES-256-GCM encrypted
payloads in `chat-records.db`, using a dedicated Android Keystore key. Large encrypted
records are split into 64 KiB database rows to avoid CursorWindow limits; the complete
ciphertext authenticates all parts together. See the security model for index metadata
and backup exclusions. Migration imports the legacy encrypted preferences in one
transaction before removing their values. Failed imports retain the old data.
Downgrading to an APK that only reads the legacy store is not supported.

Event effects, approvals and replay checkpoints are staged under one lock and committed
in the same database transaction. Every persistent/one-shot network send waits for
the ordered durability barrier off the UI thread, preserving outbox and cancellation
tombstones before transmission. A storage/application failure stops further writes
and sends, displays an error, and requires restart/recovery; it never silently
advances a cursor past unsaved effects.

Idle chats normally retain at most 200 recent rows and approximately 512 Ki characters
of message content, plus current command/config metadata. One oversized row and an
unfinished turn are exceptions: unfinished-turn rows remain available for late tool
updates. Old durable records are not deleted. Loading saved history opens a separate
paged viewer with a Back to latest action; it does not grow the live timeline.
Remote history pages are also saved locally. Current command/config updates replace
their current state rather than accumulating one hidden control row per operation.

Markdown parsing and expanded tool-section extraction run off main. Parsing consumes
conflated source snapshots, so continued streaming cannot continually cancel a slow
parse. Inline styling and table widths are remembered. Long replies and tool details
have explicit page controls, and oversized tables show their original source instead
of forcing an enormous layout. Timeline rows have stable local IDs and content types;
approval cards are separate lazy items, and draft edits are isolated from the timeline.

Paired machine records include endpoint, bridge fingerprint, and device token. These are stored through encrypted shared preferences. Do not replace this with plain shared preferences unless a separate secure-storage design is documented first.

Paired machine records may also include per-machine connection headers, such as `X-Tunnel-Authorization` for a private Microsoft Dev Tunnel. Treat these headers like short-lived credentials: store them only in the encrypted machine record, send them only to that machine endpoint, and do not log them.

Account access/refresh tokens use separate encrypted preferences excluded from
cloud backup and device transfer. Identity tokens go only to the provider and
Dev Tunnels management API, never to a discovered bridge. Credential-bearing
HTTP clients do not follow redirects.

### Publisher setup for Microsoft login

This requires real application registration and permission validation; a random
GUID does not enable a usable login:

1. Register an AgentLink public client in Microsoft Entra with the intended
   supported account types (work/school and, if permitted, personal accounts).
2. Enable public-client/device-code authentication. No client secret belongs in
   Android. Request explicit delegated tunnel permission at login and obtain user
   consent. Finding the API in the portal's permission picker is not a prerequisite
   demonstrated by this working dynamic-consent flow.
3. Validate that the application's user token can call the tunnel management API
   and retrieve connect-scoped tokens for an owned tunnel. The implementation
   requests `46da2f7e-b5ef-422a-88d4-2a7f9de6a0b2/all`, `openid`, `profile`,
   and `offline_access`; tenant consent and conditional-access rules still apply.
   Keep the remaining physical-device and renewal checks distinct from successful
   login. Do not substitute a Microsoft first-party application's client ID.
4. To override the publisher default, set `AGENTLINK_MICROSOFT_CLIENT_ID` through
   an environment variable, Gradle property or GitHub Actions repository variable
   and rebuild. The client ID is public configuration, not a secret.

Relevant primary contracts:
- https://github.com/microsoft/dev-tunnels/blob/main/ts/src/contracts/tunnelServiceProperties.ts
- https://github.com/microsoft/dev-tunnels/blob/main/ts/src/management/tunnelManagementHttpClient.ts
- https://docs.github.com/en/apps/creating-github-apps/authenticating-with-a-github-app/generating-a-user-access-token-for-a-github-app
- https://learn.microsoft.com/en-us/entra/identity-platform/v2-oauth2-device-code

Unread chat IDs are encrypted in the chat database. Opening or deleting a chat clears
its unread state and cancels any matching completion notification.

Chat records also store `acpSessionId` and `acpSessionResumable`. A session created only for model/config discovery remains non-resumable until its first prompt completes. Empty sessions are not expected to appear in the agent's resume list because they have no conversation history.

## Network Contract

The app maps the pairing endpoint from WebSocket to HTTP for setup calls:

- `ws://host:port` -> `http://host:port`
- `wss://host:port` -> `https://host:port`

The MVP permits cleartext HTTP/WebSocket for private Tailscale or LAN endpoints. Public endpoints must use HTTPS/WSS before they are considered supported.

After pairing, the app calls:

- `POST /pairing/redeem`
- `GET /health`
- `GET /agents`
- `GET /workspaces`

If the pairing payload includes `headers`, the app sends those headers with all bridge HTTP calls for that machine.

The chat shell uses:

- `WS /ws?token=<deviceToken>`

The app maps these bridge/ACP events:

- `chat.attached` -> current chat WebSocket is attached to the bridge-side chat channel.
- `chat.status` -> authoritative chat status for busy/idle/waitingApproval/disconnected UI.
- `chat.session` -> persist the Chat's ACP session ID and resumable state. A newer `resumable=false` replay must not downgrade the same session after Android has observed `resumable=true`.
- `operation.accepted` -> the bridge accepted a prompt/load/config operation.
- `operation.accepted(state=starting)`, a legacy prompt acceptance without queue state, or `operation.started` -> the prompt is part of the active ACP turn; Android moves it from the pending area into the conversation timeline. One batched ACP turn may produce `operation.started` for multiple queued messages.
- `operation.done` -> the bridge completed a prompt/load/config operation.
- `chat.resyncRequired` -> after an idle snapshot, request `session.loadRecent`
  with `recoveryOnly: true`. While connected, wait for the bounded request
  instead of restarting it. Retry a failed load on the synchronized connection.
  A matching generation and checkpoint on that same idle connection needs no
  reattach when the queue is empty. For an idle resumable session with a known
  checkpoint, no queued prompts, approvals or background work, Continue requires
  confirmation and records a visible local history gap without sending a prompt.
- `session/update` + `tool_call` -> collapsed Agent Activity card.
- `session/update` + `tool_call_update` -> collapsed Agent Activity card with status/details.
- Updates with the same `toolCallId` replace the existing activity card, so one tool call stays as one expandable row.
- `session/update` + `agent_message_chunk` -> normal agent chat bubble. Streaming chunks are merged into one bubble instead of one word per message.
- Empty `agent_thought_chunk` updates are ignored; non-empty thought chunks appear as expandable activity.
- `available_commands_update` -> command chips above the prompt box.
- `config_option_update` -> powers the built-in `model` picker and is hidden from the chat timeline.
- `usage_update` is suppressed in chat to avoid noisy setup cards on every prompt.
- `bridge.heartbeat` -> transport keepalive; ignored for chat history.
- `bridge.done` -> legacy one-shot request terminator during the transition to persistent chat channels.

## Persistent Chat Channel Design

Opening Machines while a reconnect refreshes Dev Tunnel credentials must not
block navigation. Account metadata reads are suspending IO operations: they share
the credential lock with token refresh and discovery, whose network calls can
take tens of seconds. The account card renders a loading state first, retains
explicit read errors with a retry action, and does not mistake an uncompleted
read for a signed-out account. Login/logout refreshes use the same IO-only API.
Leaving the card cancels its UI operation without waiting on the network worker.
Credential locking, token rotation and sign-out semantics are unchanged.

The Android connection model is one `ChatConnection` per active chat. The connection opens when a chat detail screen is active or a background operation needs to keep the chat live.

Leaving a chat detail screen while the app remains visible keeps its busy connection.
When the Activity pauses, a synchronous lifecycle observer closes UI sockets and
cancels UI requests before handing outstanding chats to `ChatMonitorService`.
Resuming stops the service synchronously before reloading stores and reconnecting
the UI. The service is non-sticky and limited to one hour per handoff; it also stops
on platform timeout, authentication failure, or unrecoverable event gaps. It does
not renew tunnel credentials or guarantee delivery after force-stop. Start failures
are persisted and shown, rather than claiming monitoring is active.

On connect or reconnect, Android sends:

```json
{
  "type": "chat.attach",
  "chatId": "chat_123",
  "lastEventGeneration": "4bd67d8e...",
  "lastEventId": 128
}
```

Android responsibilities:

- Persist the Bridge event generation and latest applied `eventId` for each chat. Advance the checkpoint only after applying an event.
- Save the final idle or failed status and its cursor together before releasing an
  inactive connection. Catalog polling only invalidates synchronized chats for a
  new generation or events beyond the applied cursor, not for the attach itself.
- The initial status snapshot and one-shot session requests have a four-minute
  deadline. A missing snapshot triggers reconnect; heartbeats and replayed status
  are not confirmation. This deadline does not stop running agent turns.
- Apply replayed events idempotently.
- If replay history was truncated, keep the old checkpoint guarded while reloading recent ACP session history. Commit the recovered history and deferred event checkpoint only after both recovery and the attach status snapshot complete.
- Render busy/idle/waitingApproval from bridge `chat.status`, not from WebSocket open/closed state.
- Treat WebSocket disconnect as transport state only; do not mark the agent idle unless the bridge sends `chat.status: idle`.
- Retry status synchronization and busy-Chat monitoring after transport failure without clearing the busy indicator.
- Retry `chat.attach` with exponential backoff while the user is viewing the chat.
- Keep pending approvals visible after reconnect using both replayed events and the
  authoritative `approval.snapshot`, even when their original event was acknowledged.
- Treat `operation.done` for a completed or failed `chat.prompt` as the single completion signal for unread state and notifications.
- Suppress completion attention while `operation.done.queueRemaining > 0`; notify only when the final queued prompt completes.
- Persist queued prompt text, operation IDs, and removal tombstones in encrypted chat storage; reconcile accepted/started/done events idempotently after replay; and never discard queued text merely because an idle status arrives. A local Remove action updates the pending area immediately. Cancellation remains pending until `cancelled`, while a later `already_started` result moves the original prompt into the timeline instead of cancelling an active batch.
- Include the persisted ACP session binding on attach, prompt, and config requests so a restarted Bridge restores the same agent conversation.
- Track the active prompt operation independently of tool-call status. Ignore `chat.status=idle` until that prompt's `operation.done`, so completed tools cannot make an unfinished Agent turn appear idle.
- Request Android notification permission on Android 13 or newer. If permission is denied, unread dots still work.

The bridge is responsible for event ordering and replay. Android is responsible for caching applied events and avoiding duplicate timeline entries.

## Workspace Selection

The bridge does not bind a workspace at startup. In New Session mode, workspace is selected per chat in the New Chat form by entering the remote absolute project path. Leaving the field blank uses `~`, which the bridge resolves to the remote machine user's home directory. The selected path maps to ACP `cwd` when the bridge creates the Copilot ACP session.

In Existing Session mode, the user does not enter a workspace. AgentLink asks the selected machine and agent for all resumable sessions with ACP `session/list {}`. The selected session's own `cwd` becomes the local chat workspace display. Opening the session uses bridge `session.loadRecent`, which loads ACP history in the bridge
and replaces the loading placeholder with recent text plus associated tool, plan,
and control rows. Older rows are fetched from that immutable snapshot without
reloading the agent. Failed session switches leave the prior local history intact.

Deleting an Android Chat requires confirmation. The encrypted ChatStore commits
the local removal, unread/approval cleanup, removed-ID tombstone and pending server
deletion (original machine ID and chat ID) in one transaction. Only then does the
row disappear. Missing computers, stale busy flags and offline transport do not
prevent this local action. Storage failure does prevent acceptance; no server
request is sent. Unsent local prompts are discarded, but already accepted remote
tasks/queues continue; removing the chat never cancels a task or answers an approval.
Use another client to finish tasks or handle approvals blocking server deletion.

The app-wide **Pending deletes** action shows durable requests and their latest
errors; disappearance of a row is not a claim of server success. Foreground and
bounded background monitor owners retry every five seconds (15-second per-request
timeout), including after reconnect/app restart. The existing one-hour background
service limit and Android restrictions still apply; reopening the app resumes
pending work. Missing original machines remain pending until that identity is
available again, never retargeted to another computer. Auth, unsupported Bridge,
busy/conflict, transport errors and ambiguous replies retain the intent. Only
exact positive confirmation or an explicit tombstone from the original machine
clears it; repeated server deletion is idempotent. Connected clients handle
`chat.deleted`/`DELETED`; foreground catalog synchronization also applies explicit
deletion rows, including after reconnect. Encrypted local tombstones persist with
record deletion and reject late writes/imports after restart. Mere catalog absence
still triggers legacy registration, never deletion.

A session with completed prompt history remains in the agent's native store and
can be selected again through Existing Session, or terminal `/new` followed by
`/resume`. Terminal `/resume` alone changes the current Chat's session and keeps its
ID; a deleted Chat ID is never revived. Project files are untouched. A config-only empty session may not
be listed by the agent. Older Bridges leave server deletion visibly pending until
updated; they never yield a success-shaped local-only fallback.

The workspace does not have to be a Git repository, but Copilot's coding workflows work best inside a repository. If a parent folder such as `D:\peixianws` is selected instead of `D:\peixianws\android-agent-link`, Git-aware commands may report that the current directory is not a Git repository.

## Slash Commands and Resume

ACP slash commands are not the same as Copilot CLI's interactive slash commands. In ACP, commands must be advertised by the agent through `available_commands_update` and then sent as normal prompt text, such as `/plan ...` when that command is available.

AgentLink displays advertised commands as chips without the slash prefix. Tapping a command chip sends `/<command>` as a prompt.

`resume` is a built-in AgentLink chip rather than a prompt command. It opens a session picker backed by ACP `session/list`; choosing a session calls bridge `session.loadRecent` for the current chat and workspace. The bridge scans ACP replay internally and returns only the latest N visible user/agent message bubbles. N is configured in Settings and defaults to 5. Tool/activity cards and hidden command/config control updates do not count toward N. Typing `/resume` in the prompt is still treated as plain prompt text unless the ACP agent explicitly advertises a `resume` slash command.

`model` is also a built-in AgentLink chip. It opens a model picker backed by the latest ACP `config_option_update` option with `id == "model"`, `category == "model"`, or a model-like name. Opening the picker asks the bridge to refresh config options for the current chat, creating an ACP session first if needed. Selecting a model sends ACP `session/set_config_option` through the bridge and updates the picker with the returned `configOptions`. If options have not arrived yet, the picker explains that config options are still loading instead of sending `/model` as a prompt.

`allow-all` is a built-in AgentLink chip backed by ACP config options such as `allow_all`, `allowAll`, or `Allow All`. It opens a small on/off picker and sends ACP `session/set_config_option` when changed; boolean config options are normalized into On/Off choices. Opening the picker also refreshes config options from the bridge.

## Approval Flow

When the ACP agent sends `session/request_permission`, the bridge emits
`approval.requested` and pauses the ACP response. The request is persisted and
displayed both in the chat and Approvals. Approving or denying first shows
Submitting; only `approval.decide.result` or `approval.resolved` confirms the
decision. Failed submissions retain their error. Expired requests cannot be
approved, and an empty attach snapshot clears stale actionable state without
inventing a successful decision.

Pending cards follow the latest chat messages instead of sitting above the entire
transcript. A compact persistent review bar jumps to them without forcing a user
reading older messages to scroll. The approval center shows pending cards first,
newest first; new arrivals return the approval list to the top. The chat's request
group is also newest first, and resolved history is collapsed separately and sorted
by request time. Cards distinguish permission requests from questions. Summary text
is capped at 160 characters/two lines, target previews at 160 characters/three lines,
and metadata at one line. A full-detail popup preserves the complete summary,
agent/machine/workspace, action, target and error, with paged text and explicit copy.
Status-tinted cards use amber for pending, blue for submitting, green for approved,
red for denied/errors, orange for expired, and gray for unavailable. Light/dark
palettes retain at least 4.5:1 text contrast and always retain status labels.
Colors describe workflow status, never the safety of an operation.

One-time choices are primary actions. Persistent allow/reject choices are separate
and require another confirmation describing agent-defined scope/duration. Exact
provider option IDs are preserved. Submitting shows progress and disables decisions;
expiry disables actions without inventing Server confirmation. Resolved cards show
status rather than disabled action buttons.

Both foreground and background socket owners notify for every newly discovered,
unexpired pending approval ID, including new entries in an attach snapshot.
Persisted known IDs deduplicate replay, reconnect and ownership handoff. A dedicated
high-importance `approval_requests` channel gives each request a separate notification;
clicking it opens the exact chat and scrolls to that request. Notifications have no
authorization actions, hide details in the public lock-screen version, time out at
the request deadline, and are cancelled on resolution/reconciliation. Sound,
vibration and heads-up display remain subject to Android permissions, channel
settings and Do Not Disturb. The existing bounded monitoring/force-stop limitations
still apply; this is not cloud push.

## Validation

PR prechecks for Android are defined in `.github/workflows/android-pr-prechecks.yml` and run:

```text
gradle :app:testDebugUnitTest
gradle :app:compileDebugKotlin
```

Local Android validation requires Gradle and Android SDK. If those are not installed locally, rely on PR prechecks for Android compilation and unit tests.

Manual APK builds are defined in `.github/workflows/android-build-apk.yml`. Triggering the workflow creates a prerelease with the next `0.0.x` tag by default and uploads the signed release APK.

## Signed APK Releases and Updates

Android requires updates to be signed with the same key as the installed app. The release workflow builds `assembleRelease` and signs it with these GitHub Secrets:

- `AGENTLINK_RELEASE_KEYSTORE_BASE64`
- `AGENTLINK_RELEASE_KEYSTORE_PASSWORD`
- `AGENTLINK_RELEASE_KEY_ALIAS`
- `AGENTLINK_RELEASE_KEY_PASSWORD`

Generate a keystore once, keep it private, and store the base64-encoded `.jks` file in `AGENTLINK_RELEASE_KEYSTORE_BASE64`. After one uninstall/reinstall from the signed release APK, future signed releases can update in-place.

The app checks `https://api.github.com/repos/gongpx20069/android-agent-link/releases` for the newest `0.0.x` release. Settings also provides a manual update check and opens the APK asset or release page in the browser/system installer.
