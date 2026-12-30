# Product Requirements

## Lightweight Web workspace

- Start a polished browser control surface by default with the existing Python
  Server without Node services or a heavy frontend framework. No Web Dashboard.
  Allow opting out with `--no-web`; preserve the optional FastAPI backend without Web.
- Unify local and VM chats with computer labels/filtering, separate drafts and
  explicit targets for creation, sending and approvals. Remote processes remain
  on their own VM; browser traffic goes only through the local gateway.
- Use persistent manual drag/keyboard ordering, not status priority. Filtered
  moves preserve hidden rows' global positions. Android Dashboard sorting is unchanged.
- Support text conversation streaming through bounded shared-journal polling,
  tool details, rename, queue removal, guarded cancellation, exact permission
  choices and question answers. Render Markdown tables/links, lists, quotes and code
  without executing HTML or fetching external images. Native session picking remains
  in the existing clients.
- Allow one PNG/JPEG pasted or selected per message (5 MiB / 16 million pixels),
  with preview/removal and optional text. Require declared image support, preserve
  per-chat drafts, upload only on explicit Send, and render retained image history.
- Treat initial/expired login as a dialog state, not a persistent page warning.
- Keep uncertain sends visibly locked, never auto-resend, and distinguish input
  delivery from completion. Surface offline, stale, truncated and reset history.
  Retain independent operation and approval ownership across client switches.
- Require startup-code login and explicit VM onboarding. Keep remote credentials
  owner-private on the gateway; explain that this storage is not encrypted at rest.

## Additional input during execution

- Send human text supplements to a running native Copilot task through the
  SDK immediate mode without waiting for the task to finish or cancelling it.
- Keep images, automated follow-ups and non-native providers on the existing
  queue. Preserve ordering if an earlier input is already queued.
- Distinguish pending inputs, confirmed delivery and uncertain delivery. A
  delivery receipt must never imply model consumption, start a separate task,
  complete the current task, dismiss approvals or trigger completion alerts.
- Keep operation-ID deduplication and restart/reconnect recovery. Never resend
  an input whose delivery outcome is uncertain.

## Status dashboard and cross-phone transfer

- Offer a single-screen adaptive Dashboard status wall with optional fullscreen and foreground-only
  keep-screen-on. Refresh shared chat status immediately on entry and every
  three minutes thereafter, as a unified snapshot; allow manual refresh.
  Fit all Chats into the viewport without scrolling; show details on tile tap.
  Support sensor rotation even with system auto-rotate locked, plus an explicit
  landscape action. Restore the prior orientation policy outside the foreground
  Dashboard. Use distinct pastel status blocks with readable status labels;
  update highlights must preserve the status background color.
  Portrait/landscape changes must relayout without tearing down the foreground
  connection owner or losing the selected chat and unsent draft; real background
  monitoring and unrelated Activity recreation remain supported.
  Use static status strips, not invented progress percentages. Sort approval
  first, then failed/interrupted, stale/unconfirmed, idle and finally working;
  preserve catalog order within each priority group.
  Dashboard, navigation, Settings and Data migration follow the selected language.
- Highlight updated/new chats in a bright color plus a text label, retain that
  highlight until acknowledged, and distinguish offline/stale from confirmed idle.
- Put Data migration in Settings, with individual machine/Chat selection and a
  single Export and copy action, including device/tunnel authorization.
  New self-contained links need no password; clearly warn that anyone with the
  link gains machine access. Preserve old password-link import compatibility.
  Require explicit import preview/confirmation; never silently replace a
  different computer or restore locally deleted chats.
- Preserve existing local history. Never export/replay queued actions or copy
  provider/account OAuth credentials. Explain shared device revocation and tunnel
  authorization expiry; a second phone may need account login for renewal.

## Shared chat lifecycle

- Android deletion must remove the shared Server Chat after explicit confirmation,
  and synchronize removal to other clients. Accept removal offline by atomically
  saving local removal and an original-machine/chat server-deletion intent.
  Hide locally only after persistence succeeds; show pending server deletion and
  errors until acknowledged. Retry on reconnect/restart, never retarget a missing machine.
- Never implicitly stop active/queued work or delete agent-native history/project
  files. Require authoritative server idle state for remote deletion, not cached
  busy flags for local removal. Persist deletion markers against stale registrations.
  Pending approvals are not approved or denied by removal; explain that another
  client must handle work/approvals while server deletion is pending.
- Interactive `/new` offers installed-agent and existing-workspace selection;
  `/resume` selects and confirms a saved native session for the current Chat's
  agent/workspace, preserving that Chat ID and synchronizing its binding to Android.
  To restore history in another Chat, use `/new` first, then `/resume`.
- Synchronize terminal-created chats automatically while Android is foreground.
  Do not send a model prompt merely to create/resume or publish failed partial chats.
- `/rename <name>` renames the current shared Chat on Android and the interactive
  Server. Reuse an available provider naming RPC; otherwise persist a Bridge alias.
  Update titles only after confirmation, retain names across reconnect/restart,
  overlay session-picker names, and reject stale catalog/replay title revisions.
  Renaming is an idle-only metadata operation, not a model prompt. The Android
  command menu also offers a name editor with visible errors and submitting state.
  Bound native Copilot chats must update the original Copilot session name through
  the SDK and confirm it before reporting success, not silently update only a
  Bridge alias. Copilot's 100-character naming limit and native RPC errors remain explicit.

## Compact chat input

- Keep the normal input area to one row, including attachment/actions, text,
  send/queue, and stop when a task is running; retain 48dp touch targets.
- Replace persistent image/cache explanations and command chips with an actions
  menu. Use a small inline thumbnail, with preview and removal available there.
- Preserve multiline text and offer an expanded editor without sending; keep
  errors, pending queues and important transient state explicit.
- Preserve command gates, failed-submission drafts, image-only input and exact
  current-task cancellation. Stopping must never submit the composed draft.

## Single-image prompts

- Attach one PNG/JPEG from Android, preview/remove it, and send with optional text.
- Preserve attachment references in saved messages and queued prompts across reconnect
  and foreground/background ownership changes. Keep drafts after upload failure.
- Bound normalization, uploads, downloads and storage; keep image work off the UI thread.
- Compress Android-selected images to at most 1 MiB before upload; preserve PNG alpha
  and show the final compressed preview. Keep the 5 MiB transport limit for older clients.
- Automatically reclaim oldest-unused image copies on both phone and Bridge at quota
  pressure, protecting drafts and queued/running work. Preserve chat text and show an
  unavailable/cleared marker when both image copies are gone.
- Only on incoming image uploads, first expire copies saved/uploaded over seven days
  ago, then enforce 256 MiB. Viewing does not renew age; no scheduled/startup/browsing
  cleanup. Protected in-flight copies remain exempt until their work finishes.
- Require real ACP image capability or native Copilot model vision support. Reject
  unsupported/unknown capabilities explicitly without dropping the image.
- Reuse private pairing/tunnel credentials; keep image bytes out of the event journal.
- Keep image operations separate from text batches and include image identity in deduplication.
- Require updates on both App and Bridge; real provider/model compatibility and physical
  device acceptance remain distinct from mocked protocol and UI regressions.

## Claude ACP integration

- Launch a separately installed, validated Claude ACP adapter, not `claude --acp`.
  Distinguish adapter installation from successful provider authentication.
- Keep existing Android navigation and shared Bridge-owned sessions. Show exact
  permission options, independent question forms, and collapsible background work.
- Gate history/session operations on negotiated capabilities and paginate session
  lists. Never replace a process that owns active work to fetch its transcript.
- Keep delivering output and interactions between RPCs; announced background tasks
  delay completion and remain cancellable. Unsupported features and provider
  failures are explicit, not empty successful history or invented idle.
- Kimi Code, Qwen Code, DeepSeek Harness and OpenCode also use the shared ACP transport.

## OpenCode native ACP integration

- Offer OpenCode through the shared Android/terminal/controller agent catalog.
- Reuse negotiated history/context recovery, streaming, images, cancellation,
  exact permission choices and advertised model/mode/effort configuration.
- Keep authentication local; document OpenCode's default-allow policy and
  explicit `ask` configuration rather than changing user rules silently.
- Bind its internal server to loopback with a random port and no mDNS.
- Do not claim native TUI attachment, structured question-tool support or
  extended background-task completion beyond negotiated ACP behavior.

## DeepSeek Harness context recovery

- Support the pinned native `dsh --profile acp` preview through common streaming,
  permissions, cancellation and advertised model/reasoning settings.
- Label no-replay sessions; restore context without erasing saved messages or
  representing unavailable external history as an empty recovered transcript.
- Show a boundary when switching sessions and a persisted warning for missing
  journal events. Continue after gaps only following an authoritative idle state.
- Keep provider credentials on the computer. Do not inspect private session
  databases, negotiate unsupported client surfaces or install agents implicitly.

## Kimi and Qwen native ACP integration

- Support current JavaScript Kimi Code (`kimi acp`) and Qwen Code (`qwen --acp`)
  in Android, terminal and the shared controller catalog.
- Keep credentials on the computer. Installation discovery is not authentication.
- Reuse negotiated list/load/resume, exact permissions and cancellation.
  Translate Qwen questions into answer forms, never generic allow/deny prompts.
- Expose advertised mode/thinking/reasoning settings via `/config`, preserve
  grouped model value IDs, and never enable permission bypass at startup.
- Do not claim attachment to native vendor terminals or integration with
  Qwen's separate daemon, nor unreported background-work completion.

## Mochi shared control

- Expose only three grouped Mochi tools: workspace list/create, chat list/create/read,
  and control send/cancel/configure, plus a corresponding built-in Skill.
- Connect via an explicit Android authorization screen, with actual caller identity
  and resource/capability selection. Never expose machine or relay credentials.
- Use the same authoritative Chat and Workspace IDs in Mochi, Android and CLI;
  import shared catalogs rather than creating parallel task state.
- Read current task/configuration/approval/cursor state, not just assistant text.
- Keep execution approvals and permission escalation in trusted human UI.
- Reject stale Mochi follow-ups after human takeover, and never automatically rerun
  uncertain writes or interrupted tasks after restart.
- Keep new-workspace operations restricted to explicit bridge-owner roots.
- Offer bounded durable read-only task receipts for Mochi's asynchronous follow-up.
  Reconnect/replay must not resend work; completed execution is not verified
  fulfillment. Local result presentation and next-wake briefings belong to Mochi,
  while approvals, continuation and cancellation retain the same native chat.

## Account-based computer discovery

- Offer GitHub and Microsoft login from Machines, with QR/link pairing retained
  as a fallback. Microsoft uses explicit delegated tunnel consent, not only
  identity login or an unconfigured `.default` request.
- Distinguish live-verified authorization/API access from unverified physical-phone
  pairing, connection and renewal. Do not ask users to fix app registration.
- Discover only AgentLink-labelled computers owned by the selected account.
- First pairing displays a matching code for visual comparison and requires
  explicit `y/N` confirmation on the computer (default deny); account
  login alone never grants permission to operate it.
- Obtain fresh relay credentials for saved account-backed computers without
  requiring another QR scan while identity authorization remains valid.
- Explicitly show login denial, expiry, configuration gaps and pairing failure.
- Do not promise permanent login, computer-host uptime or unlimited mobile
  background monitoring. Client ID/tenant setup belongs to the publisher, not users.

## Vision

Create an Android app that lets a developer control coding agents running on multiple remote machines. The app should feel like a mobile chat client, but each chat is backed by a specific machine, workspace, and ACP agent session.

## Primary User

A developer who wants to start, monitor, and approve coding-agent work from a phone while the actual development environment remains on a workstation, devbox, or server.

## Core Mental Model

```text
Chat
  belongs to Machine
  runs in Workspace
  maps to ACP Agent Session
```

- The **Chats** list is the home screen.
- Machine and workspace are context labels and execution boundaries for each chat.
- Users should always know where an agent action will run before approving it.

## MVP Features

### Predictable mobile interaction

- Preserve selected computer/agent during background refresh and scope asynchronous
  lists to the selection that requested them.
- Keep every returned session reachable; confirm context switches and configuration
  changes before applying them, and never reopen dismissed dialogs on late replies.
- Preserve drafts across chats/tabs and unsuccessful submissions. Block sending
  during context changes rather than silently targeting a different session.
- Keep identity and task status prominent; make verbose connection diagnostics
  expandable and present GitHub/Microsoft account login and discovery before
  QR/link pairing and the saved computer list.
- Offer explicit cancellation of the current task without sending the draft,
  clearing unrelated queued messages or claiming that a cancellation request is completion.

### Optional computer terminal

- Allow explicit `--interactive` mode alongside Android, with the same Chat,
  workspace, ACP session and serialized prompt queue.
- Use AgentLink's own input UI, not the agent's native terminal UI. Concurrent
  replies must not corrupt the user's draft.
- Do not require finding or copying Chat IDs. Automatically select the sole
  discovered chat while input is empty. For multiple chats, offer stable numbers
  labelled with project, phone title, agent, status and full workspace path.
- Keep terminal selection fixed until explicitly changed. Background phone
  connections must not retarget a draft; picker input must never execute as chat.
- Display selected-chat conversation and tool status, not Android delivery logs.
  Other chats display only task/approval notices.
- Keep input compact and show chat, runtime status, model, queue size,
  and contextual hints in a persistent width-aware status bar. Preserve drafts
  during refresh/resize and support monochrome.
- Use a full-screen redrawable conversation with tool groups/details collapsed by
  default, keyboard/mouse expansion, stable focus and paused following while browsing.
- Input clicks must restore visible typing. Typing/pasting from conversation focus
  must transfer to the draft, not disappear or submit. Returning to input or sending
  resumes following; focus changes into conversation alone must not pause it.
- Render agent Markdown headings, emphasis, lists, quotes, code blocks and tables
  in place without duplicate completion output. Bound retained content and explicitly
  page source text for long replies/layouts that cannot fit, without dropping Android events.
- Provide slash completion and an agent-backed `/model` picker. Confirm changes
  before displaying success and synchronize configuration to the phone. Reject
  busy/stale-session changes without freezing input or bypassing approval.
- Provide `/allow-all` through the same shared configuration path: display current
  state, support advertised boolean/select choices, require a separate risk
  confirmation, and never auto-resolve pending approvals or invent unsupported options.
- Keep prompts and approval details literal. Markdown must not execute code,
  fetch images, open links or pass remote terminal control sequences through.
- Provide explicit terminal copying of the latest reply or selected message/tool,
  with source formatting preserved and retention-limit warnings. Left-drag selects
  displayed text without Shift; Ctrl+Y copies the highlighted portion. A clickable,
  draggable right-side scrollbar browses retained conversation rows. Support native
  terminal selection by disabling app mouse handling. Android messages support
  long-press partial selection in messages, plan steps and tool details, without
  Copy all buttons. Selection applies to the displayed page; code-section copy
  remains available and oversized code-copy requests fail visibly, never truncate.
- Avoid duplicate input echoes and per-update tool lines. Retain bounded completed
  tool groups and show failed tool titles even while collapsed.
- Keep pairing and approval explicit through one input controller, with default
  denial and authoritative expiry. Never treat terminal text as raw shell input.
- In interactive mode, show the QR/link only on `/qrcode` (alias `/pairing`) in a
  persistent dedicated view. Other server modes still show it at startup.
- Preserve ordinary headless behavior. Clearly explain that terminal-local new
  chats do not automatically appear on Android and history selection is live-only.

### Chats

- Show all chats across all machines.
- Allow long-press drag ordering, edge scrolling and accessible Move up/Move down
  actions. Save the order on this phone across restarts without status-priority
  reordering; new chats append. Preserve tap, ordinary scroll and swipe deletion.
  Dashboard retains its separate status-priority sorting.
- Persist the ACP session ID behind each chat so app or bridge restarts continue the same agent conversation instead of creating a replacement.
- Sessions with completed prompt history must remain discoverable through the agent after the shared Chat is deleted.
- Display chat title, machine, workspace, agent, status, and pending approval count.
- Show an unread indicator for chats with completed Agent responses that the user has not opened.
- Support creating a new chat.
- Support opening an existing chat.
- Support completed, idle, running, failed, and disconnected states.
- Tool calls show live title/status but never prefetch large arguments, file/diff
  bodies or output. Expansion reads a paged snapshot; running tools allow manual
  refresh and refresh once on completion only if still expanded. Reopening an
  unchanged cached page does not download it again. Replay/history follow the same
  summary rule. Detail errors/expiration are explicit and never rerun the tool.

### New Chat

The new chat flow must collect:

- Machine
- Workspace
- Agent
- Permission mode
- Initial prompt, optional

Permission modes for MVP:

- **Manual approval**: all write and command operations require approval.
- **Read-only**: agent can inspect context but cannot write files or run commands.
- **Trusted workspace**: selected low-risk operations may be auto-approved after explicit user opt-in.

### Chat Detail

- Keep send/navigation responsive while streaming; do not synchronously serialize
  the entire chat archive on the UI thread.
- Retain older history on disk and browse it in explicit pages. Long replies/tool
  outputs must remain accessible through page controls, with no silent truncation.
- Preserve durable-before-send prompts/cancellations and atomic event/checkpoint
  recovery while batching updates. Surface storage failures and stop unsafe sends.
- Automatically migrate the legacy encrypted chat/approval data during upgrade;
  do not require clearing app data. Explain that legacy APK downgrade is unsupported.

- Show user prompts and agent responses.
- Stream agent updates when available.
- Show tool calls inline with status.
- Show current machine, workspace, and agent in the header.
- Maintain a persistent chat connection while the chat is active.
- Recover from mobile network drops by reconnecting and replaying missed bridge events.
  Automatic history recovery must not reset other clients' replay positions or
  leave Retry blocked indefinitely. Do not cancel an in-flight load on repeated
  taps. Allow explicit confirmation to keep a local history gap and continue
  an idle, synchronized, resumable session without deleting the chat.
- Show busy, idle, waiting-for-approval, and disconnected states from bridge-reported chat status.
- For native Copilot, remain busy while background agents or attached shell
  commands are running, even if the main agent has returned a waiting reply.
  Continue delivering tool output and approvals until session-level completion;
  do not run queued prompts or replace the session for history/configuration
  while that work is active.
- Synchronize every persisted Chat's Bridge status when the app starts, so the Chat list is correct before a Chat is opened.
- Allow prompts submitted while a chat is busy or waiting for approval to queue in FIFO order. After the active response completes, concatenate every prompt already waiting and send them together as the next ACP turn; prompts added during that turn form the following batch.
- Show queued prompts separately from the conversation timeline and allow removing a prompt before it starts, with immediate local feedback.
- Keep each queued prompt collapsed to an 80-character preview with a two-line
  display cap. Tapping expands/collapses the full original message in a bounded
  scroll area; cap the entire queue area's height even when many prompts wait.
  Preview truncation must never truncate saved or transmitted prompts.
- Provide quick access to approvals, diffs, logs, and chat settings.
- Provide a Settings feedback entry that explicitly welcomes feature requests, bug reports, and development collaboration, linking to this repository's GitHub Issues and the developer contact email.
- When an Agent response completes while AgentLink is in the background, show a system notification containing the Chat name, latest Agent response, and a direct link to that Chat.
- Do not show completion notifications while AgentLink is in the foreground; use the chat-list unread indicator when the completed chat is not open.
- While foregrounded in another screen, show an actionable in-app completion or
  approval message in addition to unread indicators.
- Explain incomplete history and provide earlier-page loading. Preserve tool
  outputs, diffs and plans in recovery rather than returning text-only history.
- Show notification permission availability and a settings shortcut. Background
  monitoring is bounded to active work; display interruption/recovery guidance
  rather than promising delivery after force-stop or platform time limits.

### Approvals

- Central page for pending approvals across all chats.
- Each approval must show machine, workspace, chat, requested action, risk level, and exact target.
- User can approve or deny.
- Denied approvals should be visible in the chat timeline.
- Keep pending/submitting/resolved/expired approval states across app restarts;
  reconcile against the bridge snapshot independently of the event checkpoint.
- Do not present a decision as approved/denied until the bridge acknowledges it.
- Present each request as a distinct card after the latest chat messages, with a
  persistent review shortcut and a pending-first approval center. Keep resolved
  history separate; swiping a pending card must not deny it.
- Sort approval cards newest first, including within the chat's request group.
  New arrivals return the approval list to its top. Use distinct status-colored
  cards plus text labels; summarize content in the card and show complete context
  and operation details in a popup without truncating stored data.
- Separate one-time and persistent choices. Persistent choices require explicit
  scope confirmation; questions remain answer forms, never execution approvals.
- Post an independent system notification for every newly discovered unexpired
  pending request, even in the foreground. Deduplicate known IDs across replay and
  reconnect; click through to the exact request. Respect Android notification
  settings and existing background-monitoring limits.

### Machines

- Add, edit, remove, and test remote bridge connections.
- Add a machine by scanning a bridge-generated pairing QR code.
- Add a machine by pasting the bridge-generated pairing deep link when in-app scanning is unavailable.
- Show online/offline state.
- Show bridge version and supported agents when available.
- Default to an authenticated relay that does not require an Android companion networking app.
- Support Tailscale or private-network addresses without requiring public exposure.
- Explain that Tailscale and ZeroTier transports require their client on both Android and the developer machine.
- Show clear troubleshooting when the selected transport or bridge endpoint is unreachable.

### Workspaces

- List workspaces reported by a machine bridge.
- Allow manual workspace entry if discovery is unavailable.
- Allow favoriting common workspaces.

### Diffs and Logs

- Default computer-console output summarizes task/tool lifecycle and approvals,
  not streamed message fragments. Keep Android streaming unchanged.
- Provide metadata-only debug logging and rate-limited progress for long-running
  tasks. Replays and multi-client delivery must not repeat business activity logs.
- Retain visible pairing prompts, default-deny input, and warning/error visibility
  while routine console output is deferred.
- Show file changes caused by a chat.
- Show command output and bridge/agent errors.
- Avoid logging secrets or full sensitive file contents by default.

## Non-Goals for MVP

- Full mobile IDE.
- Local Android execution of Claude Code, Copilot CLI, or other heavyweight agents.
- Multi-tenant cloud service.
- Public bridge exposure by default.
- Automatic approval of destructive operations.

## Success Criteria

- A user can connect at least two machines.
- A user can pair a machine by scanning a QR code generated by the bridge.
- A user can create chats against different workspaces.
- A user can distinguish where each chat is running.
- A user can safely approve or deny command/file operations from Android.
- A disconnected machine does not corrupt chat state or silently lose pending approvals.
- A temporarily disconnected Android device can reconnect to an active chat and replay missed agent updates.
- A chat's busy/idle state remains accurate even if its WebSocket reconnects while an agent turn is running.
- Queued prompts execute exactly once and in submission order without overlapping ACP prompt turns in one chat.
