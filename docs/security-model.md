# Security Model

## Security Goal

The Android app must let users control powerful remote coding agents without accidentally creating a remote shell, file deletion tool, or secret exfiltration path.

## Trust Boundaries

### Loopback Web gateway

The stdlib `start` command enables Web by default; `--no-web` disables it.
Web binds only `127.0.0.1`; its port must not be forwarded through a tunnel.
All requests require the exact loopback Host. Mutations additionally require the
same Origin and `X-AgentLink-Web: 1`. A random startup access code creates an
HttpOnly/SameSite=Strict, eight-hour browser session; codes are not placed in URLs
or static assets. Logout invalidates the session; restarting invalidates all
sessions. Login attempts and active session counts are bounded. HTTP is used only
on loopback, so the cookie is not marked Secure. This is a trusted single-user
control surface, not a multi-user authorization boundary against local processes,
browser extensions or other services sharing the loopback cookie host.

The gateway reuses local runtime permissions and remote revocable device-token
authorization; it does not bypass approvals or expose an independent shell API.
`POST /control` on remote stdlib Servers requires the existing device bearer token,
not a browser cookie. Only explicitly configured targets are contacted. Pairing
links require a displayed target and user confirmation before network access.
Plain HTTP targets must resolve exclusively to non-public, non-link-local
addresses; the request pins the checked address while retaining the original Host.
HTTPS uses normal certificate validation. Proxies and redirects are disabled;
only `X-Tunnel-Authorization` is accepted as an additional relay header.

The browser attachment proxy applies these same protections before reading an
upload and never accepts arbitrary resource URLs. PNG/JPEG bytes are bounded to
5 MiB and decoded/validated by the existing attachment store (16 million pixels).
Uploads are explicit Send actions, not paste-time transfers. Remote upload receipts
are checked against the original SHA-256, MIME and size; downloaded bytes must match
their ID and declared allowed MIME. History uses authenticated same-origin URLs
with no-store/nosniff headers; previews use local revocable blob URLs. Markdown
only creates HTTP(S) links opened with `noopener noreferrer`; raw HTML, executable
links and external Markdown images remain inert text.

Unlike the hashed incoming-device token store, `web-machines.json` contains
**recoverable remote device/tunnel credentials, not encrypted-at-rest values**.
Its directory/files use owner-only ACLs/modes and atomic replacement. Do not share
the directory or its backups. Tokens and headers are excluded from public
connection responses and request logs. Removing a connection does not revoke the
credential on the VM; a partially failed pairing may already have consumed the
link/issued a device grant. Check the target before trying a fresh link.

Tool detail reads require the existing device bearer token (or authenticated Web
control route) and bind both reference and immutable snapshot to the requested
chat. They never accept a filesystem path or execute a tool. Bodies remain in the
owner-private Bridge database with bounded retention; references do not bypass
authorization. Deleting a shared chat removes its retained tool bodies/snapshots.
Android caches only explicitly loaded first pages with authenticated encryption in
no-backup storage; Web keeps a bounded in-memory cache, cleared on logout. Approval
payloads retain their existing review information and are not reduced to tool titles.

Agent output, names and tool details are rendered as text/DOM nodes, never raw
HTML. CSP forbids external scripts and embedding; there are no external image
loads. Browser storage holds only ordering keys and pending operation IDs, not
saved credentials or transcripts. Ambiguous sends are not replayed automatically;
corrupt pending state blocks sending until explicitly reviewed. Approval options,
form validation, expiration and first-decision-wins remain owned by BridgeRuntime.
Clients display the actual resolved result, including an earlier different decision.

### Immediate input delivery

Immediate input uses the existing authenticated Chat prompt path and the active
native Copilot session. It neither grants permissions nor cancels tools. It
preserves the originating task's output and approval ownership; scheduled work
remains session-scoped. Operation ID and content-digest deduplication are written
before attempting delivery. If the SDK fails after a send might have occurred,
the input is marked delivery-unknown, never requeued automatically. Restart
marks unresolved sending receipts interrupted; it cannot prove provider
consumption. A confirmed delivery receipt is not a successful task result.

### Cross-phone transfer links

Transfer is an explicit user-authorized export of Bridge device credentials and
current relay-connect authorization. Both receiving and sending phones use the
same device token; revoking it invalidates both. A new v2 link alone grants the
recipient the same Bridge access, not a narrower read-only capability, even when
only a subset of Chat references is selected. Share only with trusted devices;
never post a link publicly. The export screen warns before copying credentials.
GitHub/Microsoft OAuth access/refresh tokens, IPC grants, provider credentials,
transcripts, images, approvals and queued actions are excluded.

The v2 link fragment contains a version, random 256-bit AES key, random 96-bit
nonce, and AES-256-GCM ciphertext/tag. The embedded key removes manual passwords;
encryption does NOT protect against anyone holding the link, nor authenticate
the sender. Import remains an explicit trust decision. Older v1 links use a random
128-bit salt and PBKDF2-HMAC-SHA256 at 210,000 iterations with the original
12–256 character password, which is still required to import them.
Version-specific AAD is authenticated. Payloads are limited
to 128,000 UTF-8 bytes, 200 machines and 200 Chat references; links are limited to
180,000 characters before decoding. No network download, public link host,
compression, or automatic credential import occurs. Reject invalid endpoints,
public cleartext transports, unapproved headers and identity conflicts.
Decryption errors never echo the link or credentials.

The dialog uses secure-window flags and in-memory-only secret UI state.
Explicit copying marks the clipboard sensitive, but cannot prevent another app
chosen by the user from retaining and using the bearer link. Decryption first presents
names/endpoints/Chat titles/counts; only confirmation writes credentials to existing encrypted
stores. Current tunnel authorization is time-limited, not a transferable account
login. Dashboard polling is read-only and does not approve, send, resume or
cancel tasks.

### Offline chat removal

Explicit confirmation authorizes local removal plus durable retries of `chat.delete`
on the original machine/chat only. The encrypted retry record never copies machine
credentials or targets a replacement computer. Disconnecting the local subscription
does not cancel provider work or answer approvals. Local approval records/notifications
are removed without issuing decisions; blocking server approvals must be handled on
another client. Remote busy/authorization failures remain pending and visible, not
interpreted as successful deletion. Native session history and project files remain
outside this operation.

### Image attachments

Image upload, download and capability endpoints require the paired device bearer
token and the existing private transport. Hashes are not authorization: an image is
resolved only within the requested existing chat. Android refuses redirects, bounds
response reads and verifies exact bytes against MIME/size/SHA-256 metadata. Selection
uses system-granted per-file access, never a gallery-wide permission or a remotely
interpreted `content://` URI. Normalization strips original metadata.

Android bytes are AES-GCM encrypted with identity-bound AAD and excluded from backup.
Bridge bytes inherit the owner-private but **unencrypted** shared SQLite disk policy;
protect that disk and backups. Images are sent to the chosen coding agent/provider
only when the user sends the prompt, under that provider's data policy. No independent
public image-hosting service is used. Event journals, logs and task queues contain
metadata rather than Base64. Unknown provider replay images become explicit markers.

Uploads are limited to 5 MiB/16 million pixels; both stores have 256 MiB quotas.
Both stores automatically evict least-recently-used image copies under quota pressure.
The phone protects draft/queue/running references; Bridge pins accepted inputs until
completion/cancellation and gives new uploads a ten-minute submission grace period.
At each new image upload both sides first prune unprotected copies saved/uploaded
more than seven days ago, even below quota, then apply the capacity policy. Reads
do not extend retention. There is no timer, startup scan or history-download sweep;
Android displays downloaded history in memory rather than repopulating disk cache.
If all space is
protected, the new write fails rather than discarding in-flight inputs. Cleanup affects
only app-owned image bytes, never original phone gallery files, chat text or task receipts.
History may no longer display an evicted image if neither cache retains it; the UI
explains this rather than treating it as complete restored image history.
Deleting a local chat or removing a draft preview does not securely erase all image
copies on the bridge or provider. This version adds no image-upload permission to
the Mochi IPC service and does not broaden execution approvals.

### Same-device Mochi controller

AgentLink retains device/tunnel/account credentials. The exported authorization
Activity and Messenger service require explicit user grants and validate the real
calling UID/package and installed signing identity; a claimed package, request ID
or successful Activity result is not itself authorization. Grants are scoped and
revocable in AgentLink. The model cannot grant itself access, approve an execution
request, or authorize a permission escalation with an argument such as `confirmed`.

The bridge authenticates AgentLink's existing device connection. Android applies
the finer controller scope and forces the controller source; bridge authentication
alone does not identify the originating model. Shared catalog reads use authenticated
WebSocket control requests; the unauthenticated legacy HTTP workspace endpoint
continues to expose only explicitly configured startup workspaces.

New workspace operations require bridge-owner `--workspace-root` opt-in in addition
to the Android grant. Destinations are canonicalized and existing directories are
not overwritten; clone accepts credential-free HTTPS only. This is not a sandbox
against a malicious local user modifying directory links concurrently. ACP agent
permissions and human execution approvals still govern subsequent agent work.

The durable SQLite conversation journal is owner-private **but not encrypted**.
It contains sensitive prompt/output content, unlike the separate hash-only device
token store. Protect the disk and backups. Bounded history/truncation and interrupted
restart states must remain visible; they are not evidence that an external action
never ran. No automatic write retries are permitted after uncertain acceptance.

DeepSeek Harness uses a fixed native ACP launch profile with no permission-bypass
flags. Provider credentials remain local and one-shot approvals retain exact
offered option IDs. Context resume checks chat scope, busy state and session
ownership; it neither resends old prompts nor reads DSH's private storage to
reconstruct history. Missing-history notices must remain visible after recovery.

Task receipts contain only an exact task identity, source, state/revision/time,
and a 2,000-character agent-answer excerpt with an explicit truncation flag.
They omit prompt digests, thoughts and raw tool/error payloads. The same native
read grant, caller signer and machine scope are checked before request and reply.
Receipt text remains untrusted remote content, never an instruction to perform
follow-up actions or proof of verified completion.

```text
Android UI
  trusted for user decisions
Network
  untrusted unless protected by TLS/private network
Bridge
  trusted only after authentication
Agent
  semi-trusted; must be mediated by approvals
Workspace
  sensitive source code and local developer files
External services
  untrusted by default
```

## Default Deployment

Kimi/Qwen launch without yolo/allow-all flags and keep provider authentication on
the computer. Provider-selected mode settings can grant automatic execution only
through explicit human selection of advertised values. Qwen ask-user permissions
are recognized before permission selection and require validated form answers;
legacy generic approval cannot silently submit an unanswered question.
Neither provider is offered client filesystem or terminal capabilities. Windows
npm shims resolve only JS entry points within the expected installed package;
workspace paths and shim contents are never interpolated into a command shell.

Chat renaming is an authenticated, idle-only metadata operation. Titles are
single-line text bounded to 256 UTF-16 code units, not command-shell arguments or
model prompts. Native Copilot's SDK name set/get RPCs and the Qwen ACP extension
are invoked with structured parameters and an
authoritative session/workspace; false confirmations, permission errors and
transport failures do not silently become Bridge-only success. Fallback names
stay in Bridge-owned private storage, not vendor session databases. Native
provider and Bridge storage updates cannot be one transaction: storage failure
after provider success reports an uncertain result and allows retrying the same
name. The companion IPC action allowlist does not expose rename.

OpenCode likewise receives no client filesystem/terminal capabilities or
permission-bypass flags. Its own policy defaults most operations to allow:
users must configure `ask` rules locally for operations requiring human review.
Only emitted ACP requests can be mediated by AgentLink; the bridge does not
override provider configuration or invent missing requests. Exact option IDs
are preserved, and `always` is a broader session-scoped decision.
Its internal HTTP server is explicitly restricted to `127.0.0.1`, port `0`,
with mDNS disabled. The extensionless npm entry is allowed only for OpenCode's
known `bin/opencode` Node launcher, with package containment still enforced.

Use a private authenticated Microsoft Dev Tunnel as the default transport. Anonymous tunnel access is prohibited; pairing payloads carry a short-lived, machine-specific `X-Tunnel-Authorization` connect token.

Tailscale is an explicit alternative transport and requires both Android and the developer machine to install the Tailscale client and join the same tailnet. Localhost mode remains an explicit manual-testing opt-in.

The Android MVP permits cleartext HTTP/WebSocket traffic only for private Tailscale or LAN endpoints. Relay endpoints must use HTTPS/WSS and authenticated access.

## Authentication Requirements

Claude runs a locally installed, pinned ACP adapter without permission bypass.
The bridge advertises only implemented form and task-reporting capabilities,
not client filesystem/terminal access, native child sessions or URL elicitation.
Unknown reverse-RPC methods receive explicit errors. Permission selections must
match the original option and kind; legacy approval chooses only allow-once.
Question answers are schema-validated and cannot approve a tool. Answers are
kept only in bounded in-memory approval state, not echoed into the bridge journal;
the provider may persist the resulting conversation. Local login remains separate.

The native Copilot adapter uses the installed, authenticated local CLI; it does
not copy credentials into configuration, download another runtime, or silently
fall back to a different transport. It does not pass `--allow-all` or install an
automatic permission-approval handler. Native permission requests, including
background requests, use the existing human approval path asynchronously.
Without an approval callback they are rejected. The existing confirmed
`allow-all` UI can change the native permission mode; provider-managed policy
still applies. The adapter uses `permissions.setMode` and checks both success and
the authoritative returned mode; a rejected or mismatched mode is an error, not
a successful permission change. Resuming history does not automatically continue
pending work.

- Every bridge must require authentication.
- Use short, revocable tokens for MVP.
- Use one-time, short-lived pairing tokens in QR codes.
- Exchange pairing tokens for revocable device tokens only after local confirmation on the developer machine.
- Store Android tokens in secure platform storage.
- Never commit tokens or local endpoints containing secrets.
- The bridge should support token rotation.
- Relay access headers such as `X-Tunnel-Authorization` are credentials. Store them only in secure platform storage, scope them to a single paired machine, and never log them.

### Restart-safe device authentication

Production bridge startup stores only SHA-256 hashes of random device tokens in
`%LOCALAPPDATA%\AgentLink\device-tokens.json` on Windows, or
`$XDG_STATE_HOME/AgentLink/device-tokens.json` (default `~/.local/state`) elsewhere.
The dedicated directory and files are user-private: protected current-user-only
Windows ACLs, or directory mode `0700` and file mode `0600`. Writes use a flushed,
atomic replacement; the bridge never returns a newly issued token if persistence
fails. Invalid/unreadable stores fail explicitly rather than silently forgetting
paired devices. Back up this file as sensitive authentication state, not as source.
Use `--device-token-store` only with a dedicated private directory.

Library/test construction with no configured store remains memory-only and never
writes to the real user profile. HTTP access logs redact query strings, including
WebSocket device tokens.

This durability does **not** renew Dev Tunnel connect tokens, extend their lifetime,
or permit anonymous access. Legacy QR relay credentials require re-pairing when
expired. Account-backed connections separately obtain fresh connect tokens using
the owner's identity; they still require the bridge device credential.

### Account discovery boundaries

OAuth device authorization happens only against the fixed provider endpoints in
an external browser. GitHub uses the client ID published for client apps by the
Dev Tunnels SDK; Microsoft uses AgentLink's own publisher-provided client ID.
No client secrets are embedded. Microsoft account claims from the direct TLS
token response identify the locally stored account; management API authorization
is always performed by the tunnel service, not by decoded claims.

Microsoft login and refresh request
`46da2f7e-b5ef-422a-88d4-2a7f9de6a0b2/all openid profile offline_access`.
This is delegated tunnel access, not just basic identity consent or a
single-tunnel connect grant. The browser prompts for the user's authorization,
and the UI tells users to review it. The application uses the identity only for
management reads and obtaining tunnel-scoped connect tokens; the broad identity
credential is never sent to the bridge. No first-party Microsoft client ID is
borrowed. A successful live `/all` request does not establish that every tenant's
consent policy allows the same request.

Tunnel labels and device names are not proof of identity. Account pairing is
enabled only in authenticated Dev Tunnel startup, displays a random six-digit code
for visual comparison, and requires explicit `y`/`yes` approval at a `[y/N]` prompt.
Enter or any other input denies access. Unlike retyping the code, this relies on
the user actually comparing both screens before approving; the prompt requests
that comparison. Account pairing cannot use the QR auto-approve option.
Attempts expire after two minutes. One console request at a time and a minimum
ten-second request interval bound prompting; an unanswered console input blocks
additional prompts until dismissed. Device labels reject control characters.
Poll credentials are random, supplied in POST bodies, and terminal approval is
consumed only after durable device-token issuance. Storage failures are explicit.

Account tokens are encrypted, excluded from backup/transfer, never logged, and
never sent to bridges. Connect tokens are scoped to the selected tunnel and cached
briefly in memory. Management pagination and forwarding origins are validated and
credential-bearing clients refuse redirects. Saved bindings include the account
ID; switching identities cannot reuse another account's grant. Sign-out is local,
not remote revocation. Network failures never enable anonymous fallback.

## Pairing QR Security

The QR code may include endpoint metadata, pairing ID, a short-lived pairing token, expiry, bridge fingerprint, and short-lived relay access headers needed to reach the bridge. It must not include long-lived credentials or broad third-party tokens.

Recommended QR properties:

- Expires within 2-5 minutes.
- Single use.
- Bound to the bridge instance and machine fingerprint.
- Requires local confirmation before issuing a device token.
- Safe to regenerate without invalidating already paired devices.
- Relay access headers in the QR should be short-lived and scoped to the single tunnel or machine endpoint.

## Approval Policy

### Always Require Approval

- Running shell commands.
- Writing files.
- Deleting files.
- Installing dependencies.
- Changing Git history.
- Creating commits or pushing branches.
- Accessing external network services from the agent.
- Reading files outside configured workspace roots.

### May Be Auto-Approved After Explicit Opt-In

- Reading files inside the selected workspace.
- Listing configured workspace files.
- Running safe status commands such as `git status`.
- Reading non-sensitive logs generated by the current chat.

### Never Auto-Approve

- `git reset --hard`
- force push
- recursive delete
- commands with secret-looking inline values
- writing credential files
- changing bridge configuration

## Approval Screen Requirements

Every approval must show:

- Machine
- Workspace
- Chat
- Agent
- Action type
- Exact command or file path
- Risk level
- Reason requested by agent
- Approve and deny actions

Approvals must not use vague labels such as "continue" when the action is risky.

Android cards separate exact one-time options from persistent options; persistent
choices require a second confirmation and do not claim a scope or duration beyond
what the provider supplies. Missing target details and unverified risk stay explicit.
Compact previews do not replace exact targets: the detail popup retains the full
summary, machine/workspace, operation and error. State colors indicate workflow
status, not risk; they are paired with text and readable light/dark contrast.
Pending cards cannot be dismissed by swipe-to-delete. New-request notifications
only navigate to trusted review UI, never authorize an operation directly. Their
public lock-screen version omits chat titles, commands and other request details.

### Approval recovery

Every chat attach returns an authoritative chat-scoped pending approval snapshot,
even after the request event has been acknowledged. Requests include creation and
expiry times in epoch milliseconds. Decisions and the five-minute timeout emit
replayable `approval.resolved` events. Clients must wait for resolution or a
successful `approval.decide.result`, not infer success from sending a decision.
Retries return the existing terminal result, including expiry, without changing it.
The bridge retains the latest 1,000 terminal decisions in memory; approvals are
not restored across bridge restarts. A denial never falls back to an allow option.

### Android chat storage

Chat bodies, titles, workspace metadata, prompts, tool details, approvals and replay
cursors are stored as authenticated AES-256-GCM payloads under a dedicated
Android Keystore key. Record identity is authenticated as associated data. Each
rewrite uses a fresh nonce. Large ciphertexts are split into small SQLite rows and
authenticated after reassembly; missing/reordered/modified parts fail closed.

This is record encryption, not whole-database encryption: opaque chat/message/
approval IDs, row positions, role/kind enums, record sizes and table relationships
remain visible in SQLite indexes. No plaintext transcript, tool body, command,
workspace path, identity credential or device token is written to database payloads.
The database is excluded from cloud backup/device transfer because its Keystore
key cannot be transferred.

Migration reads existing encrypted preferences and commits all imported data and
the migration marker together before removing legacy values. It does not permit
downgrade to a legacy-store-only APK. Storage failures are visible and block sends.
User prompts/cancel tombstones pass a durability barrier before network transmission;
received approval changes and their chat cursor commit together, rather than relying
on separate encrypted preference commits.

### History snapshot boundaries

Recent-history loads require the session's workspace instead of silently selecting
the bridge home directory. Pagination uses an immutable chat/session-bound snapshot;
it never reloads ACP or replaces an active session. Snapshots include tool/diff,
plan, and control information for reviewing agent actions. They live only in memory,
expire after 30 minutes, and are bounded to 16 snapshots (one per chat). Expired,
evicted, restarted, or mismatched snapshots fail explicitly; partial replay is not
represented as complete history.

A successful explicit `session.loadRecent` also replaces that chat's replay
baseline: it discards the old event log, rotates a per-chat `eventGeneration`,
and returns `latestEventId: 0` alongside the new generation. Clients save this
checkpoint with the snapshot before attaching, so events from the previous ACP
session cannot reappear in the new timeline. Other chats are unaffected; history
pagination never changes checkpoints. Loading fails with `session_busy` while
that chat has an active prompt/approval, and prompts cannot start during the load.
Failed loads preserve the previous replay baseline.

## Workspace Boundaries

- Workspace paths must be absolute on the remote machine.
- Bridge must check requested paths against allowed roots.
- ACP `cwd` is the primary workspace root.
- ACP `additionalDirectories` may expand roots only when configured and visible to the user.

## Logging Rules

Interactive terminal mode is an explicitly selected conversation surface, not a
diagnostic log. It displays user/agent text and approval details to the local
computer user. Do not share terminal recordings as sanitized logs. Input history
is disabled and no new transcript file is written.

Phone titles and prompt excerpts in the numbered chat picker are bounded display
labels, not session identifiers or authorization. Background connections never
change an existing terminal selection, and automatic initial selection waits for
empty input. Picker numbers resolve against the displayed snapshot; an invalid
choice cannot become a prompt or select a newly arrived, unseen chat.

The local terminal is trusted by possession of the bridge's console; it does not
add an unauthenticated network API. Phone authentication and pairing remain
unchanged. Terminal prompts and decisions use the existing runtime queue and
approval resolver, not direct access to agent stdin or a shell. The local pairing
broker accepts approval only after the request is displayed and before expiry;
exit denies pending pairing. Terminal approval requires reviewed details, and
truncated requests must be approved on Android instead.

Agent replies may be rendered as Markdown in interactive mode. Prompts, labels,
tool summaries and approval details remain literal. ANSI/OSC escapes, clipboard
sequences and control/bidi formatting characters are stripped before parsing and
again from rendered text segments, including controls decoded from entities.
Only locally generated style sequences are decoded into formatted UI fragments.
Markdown code is never executed, links never open automatically, and image
placeholders never fetch remote or local resources. HTML is unsupported.
Long Markdown and tool content use bounded source/detail pages. Oversized retained
entries, tool projections and evicted history are explicitly labelled incomplete.
The bounded display queue excludes protocol credentials but may contain sensitive
tool arguments/output, as a deliberately selected local conversation UI. Its
overflow does not authorize requests or drop Android events. Display overflow or
history eviction clears terminal approval-review markers; re-review or use Android.
The startup pairing QR/link remains available in a separate `/pairing` view, never
added to the transcript/cache as an ordinary message.

Android copy buttons and terminal `/copy`/Ctrl+Y are explicit local clipboard
writes, never triggered by agent events. The clipboard can contain sensitive
conversation/tool content and may be visible to OS clipboard history/sync or
other clipboard consumers. No clipboard read or network transfer is introduced.
The terminal passes sanitized retained text through stdin to a fixed local
clipboard command without shell interpolation, and suppresses utility stderr
to avoid echoing private content. Missing utilities, failures and truncation are
explicit. Android refuses oversized writes without altering existing contents.

`/model` only offers agent-advertised values and waits for confirmed state before
reporting success. Configuration is refused during prompts, approvals or another
session operation. Requests are pinned to their chat/session; stale session
selections are rejected under the agent lock. Configuration broadcasts reuse the
authenticated Android subscriber, not a new endpoint or anonymous attach.
Unknown slash commands are not prompts or shell commands; advertised agent
commands use the existing prompt/approval path. Terminal `/resume` is reserved for
explicit saved-session selection and confirmation in the current shared Chat, not a
prompt or shell command. Shared deletion uses existing authenticated phone control;
the companion IPC allowlist is unchanged. Busy work cannot be implicitly killed,
and deleting a Chat does not erase provider-native session history or project files.
`/allow-all` is a terminal configuration picker, never a
prompt or a raw CLI flag. Only agent-advertised boolean/select permission options
are offered. Enter selects but does not apply: a separate risk confirmation
identifies the shared session and target value and requires `y`; `n` returns to
selection and Esc cancels. Automatic permission may let the agent execute commands
or modify files without per-action prompts. Configuration never approves existing
requests, and runtime busy/approval/session guards remain authoritative. There is
no bridge-wide auto-approval toggle, arbitrary inline value or unsupported-agent
fallback. Agent confirmation is required before reporting success.

- Bridge runtime logging is metadata-only at both `info` and `debug`: no prompt,
  reply/thought body, tool title/content/arguments, raw error payload or request URL
  is printed. Diagnostic identifiers are single-line sanitized and length-bounded.
- Initial pairing QR/link/code output is a deliberate local onboarding exception,
  not a shareable diagnostic log. External Dev Tunnels CLI output is not filtered
  by the runtime logger.
- Error events and HTTP failure status remain visible at their configured severity;
  their detailed payloads remain in the authenticated Android protocol rather than
  being copied to the terminal. High verbosity does not enable raw payload dumping.
- Redact tokens, cookies, authorization headers, SSH keys, and API keys.
- Avoid storing full file contents in logs.
- Keep enough metadata for auditing approvals and failures.
- Show bridge and agent errors without exposing secrets.

## Threats

### Malicious or Compromised Bridge

Mitigations:

- Authenticate bridge.
- Prefer private networking.
- Show machine identity clearly.
- Let user remove or disable a machine quickly.

### Agent Requests Dangerous Command

Mitigations:

- Approval gate.
- Risk labeling.
- Deny by default on ambiguous commands.
- Persist approval decision in chat timeline.

### User Approves Wrong Machine

Mitigations:

- Always show machine and workspace in chat header.
- Show machine and workspace on approval cards.
- Avoid hidden context switching.

### Secret Leakage

Mitigations:

- Redaction in logs.
- No token storage in source files.
- Do not send private file contents to Android logs unless required for display.
