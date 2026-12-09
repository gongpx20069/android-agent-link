# AgentLink user guide

[Quick start](../README.md) · [English](user-guide.md) | [中文](user-guide.zh-CN.md)

**Keep coding with your agents, even when you step away from your computer.**

AgentLink brings your remote coding-agent conversations to Android. Start a task,
follow its progress, respond to approval requests, and pick up an existing session
from your phone. Your projects and agent processes stay on your computer.

**[Download the Android APK](https://github.com/gongpx20069/android-agent-link/releases)**

## What you can do

- **Chat across computers and projects.** Choose a machine, workspace, and agent for each conversation.
- **Follow work as it happens.** Read streaming replies, tool activity, and execution results.
- **Respond from your phone.** Approve or deny requests that the agent sends for your decision.
- **Pick up where you left off.** Resume available agent sessions and view recent history.
- **Browse long conversations without loading everything.** Older saved messages and long
  replies/tool outputs are paged; history is retained, not silently deleted.

AgentLink is a remote control, not an on-phone agent runtime. Your computer must
stay awake, online, and running the bridge while you use it.

## Browser workspace

The stdlib Server's `start` command now includes Web by default; no extra flag is
needed. Use `start --no-web` to disable the browser listener. After existing tasks
finish, deliberately restart your Server. Do not start another runtime against the same
conversation database. Open the printed `http://127.0.0.1:4318` URL and enter its
Web access code. `--web-port 0` chooses a free port. Sessions expire after eight
hours or a Server restart. Never publish or tunnel this loopback Web port.

The unified chat list labels each computer and supports search, filtering,
drag ordering and Alt+Up/Down. Order is saved per browser, not sorted by status;
filtered moves preserve hidden positions. Android Dashboard sorting is separate.
Each chat has its own in-memory draft, and the composer/approval panel identifies
the target computer. Web supports text, Markdown tables/links, lists, quotes and code
formatting, tool details, rename, queue removal and guarded cancellation.
Native session picking remains in Android/the terminal. History comes
from the retained shared journal, with explicit cache limits and gap/reset notices.

Use **+ Image** or paste a copied image into the composer. One PNG/JPEG up to
5 MiB / 16 million pixels can be previewed, removed, or sent with optional text;
Web does not automatically compress it. The session must declare image support:
for a new chat, send text first to establish the connection and use a vision-capable
model. Up to eight chats can retain separate image drafts in this page; reloading
or signing out discards drafts. Nothing uploads until Send. Upload failures keep
the draft without submitting a prompt; uncertain prompt results remain locked.
History images can be opened or right-clicked to copy; unavailable/evicted images
show an explicit notice. Images use the existing bounded Server cache (256 MiB,
seven-day retention checked on writes), not permanent archival storage.
Initial or expired login opens the access-code dialog without a persistent banner.

In computer management, paste the VM's current pairing link, verify its target
and confirm the request on the VM. Remote stdlib Servers need the updated
`/control` API; they can use `--no-web` if no local browser is needed. Credentials stay in the gateway's
owner-private `web-machines.json`, **recoverable and not encrypted at rest**.
Removing a connection does not delete VM chats or revoke its device credential.
Renew expired tunnel credentials/re-pair explicitly; Web has no OAuth renewal.

New chat selects a computer, existing workspace and installed agent. To permit
registration of existing subdirectories, start with `--workspace-root C:\Repos`.
Offline computers cannot receive sends/approvals; other computers remain usable.
Check operation receipts after an uncertain send instead of sending it again.
Delivered input is not task completion. Closing the page does not cancel work.

## Dashboard

Open **Dashboard** for a single-screen status wall that automatically fits all
chats to the screen in portrait, landscape or fullscreen. The page follows device
rotation even with system auto-rotate locked. **Landscape** selects landscape
directly; **Auto rotate** returns to sensor-driven rotation. Dense walls shorten
labels; tap a tile to see its full details or open the chat. It checks all saved machines
on entry and every **3 minutes**; **Refresh** starts a check immediately.
Pastel blocks show working in blue, approval in amber, ready in mint, failed in
rose, interrupted in peach, unconfirmed in lavender and stale in gray.
New/updated chats have a bright yellow outline and an Updated label until you tap
the tile and dismiss the highlight; dense tiles use a yellow dot in place of the
label, and the status color remains visible.
Each tile's thin bottom strip indicates status, not completion percentage.
Approval-needed chats appear first, followed by failed/interrupted,
offline/unconfirmed, ready and finally working chats. Equal-priority chats retain
their catalog order; status changes take effect together after refresh.
Offline computers show stale cached status, not a confirmed idle state.
The page keeps the screen awake while visible. Use **Fullscreen** to hide bars,
and **Exit fullscreen** or Back to return; leaving the page restores normal sleep
and the previous rotation policy.

## Reorder Android chats

With an updated APK, long-press a card in **Chats**, then drag it up or down.
Hold near the top/bottom edge to scroll and release to save. TalkBack users can
use **Move up** / **Move down** actions. Normal scrolling and left-swipe deletion
are unchanged. The order survives app restarts on this phone; new chats append.
It does not change Dashboard priorities or the order on Web/other phones.

## Load tool details only when needed

With the updated Bridge, Android app and Web, tool cards initially download only
their title/status. Expand **Details** to read a snapshot; **Next page** loads more.
Running tools show a snapshot, not live output: use **Refresh** for progress.
Completion refreshes once only while the card remains expanded. Closing the card,
switching chats or backgrounding stops detail requests. Cached unchanged pages can
be reopened without downloading again. Expired details show an error; refreshing
never reruns the tool. Update all components together; this is not in APK 0.0.50.

## Add instructions while Copilot works

Type an extra instruction and tap **Add**. With the native Copilot backend, text
is delivered through its immediate mode instead of waiting for the current task.
The bubble's **Sent to Copilot · receipt only** label confirms receipt, not that
the model has processed it. Work and approvals continue on the existing task.
If delivery is unconfirmed, inspect the conversation before sending it again.
Images, other agents, automated follow-ups and inputs behind an existing queue
still wait their turn. Update/restart the Server and update the Android app.

## Move chats and machines to another phone

1. Open **Settings → Data migration → Export** and select machines and individual
   chats. Selecting a chat automatically includes its machine authorization.
2. Tap **Export and copy link**. No password is needed. Anyone with this link can
   control the included machines: send it only to a trusted device.
3. On the other phone (also updated), open the link, or paste it into
   **Settings → Data migration → Import** and tap **Preview import**.
   Review names/endpoints/chats, then confirm the import.

If your messaging app does not make the link clickable, use the paste path above.
Older password-protected links require the password you set when exporting;
alternatively, export a new link with the updated app.

Device and current tunnel authorization are included. OAuth account logins are not:
when tunnel authorization expires, pair again via QR or account discovery on that
phone. Both phones initially share the same device token and revocation.
Existing local history is retained. The link carries chat references, not a
transcript backup; history is recovered from the Server where supported.
Drafts, queued prompts, approvals and images are never migrated or replayed.

## Send an image

In the compact composer, open the **+** actions menu and choose **Attach image**.
The selected thumbnail replaces **+**; tap it for **Preview image** or **Remove
image**. The arrow sends (or queues) your draft; the square stops only the active
task. Agent commands and image/storage help are also in the actions menu.
**Expand editor** lets you edit multiple lines without growing the chat input bar.
This compact layout is available in 0.0.40+; 0.0.39 uses visible text buttons.

On version 0.0.39 or newer, open a connected chat and choose **Attach image**. Select
one PNG/JPEG in the system picker, check the preview, optionally add text, then
tap **Send** (or append it to the current task's queue). **Remove image** keeps the
text draft. Upload failures retain the draft; tap Send again to retry. Tap an image
in the conversation to open a larger preview.

Images are oriented, metadata-stripped and downsampled to at most 2048 pixels on the
long edge. Source limits are 20 MiB/16 megapixels; the app automatically compresses
the result to at most 1 MiB (1,048,576 bytes). JPEG quality is reduced first, then
dimensions if needed; PNG keeps transparency and reduces dimensions as needed.
Fine text or photo detail may be lost, so check the final preview before sending.
The original phone file is not changed. One image per prompt is supported, not files,
video or multiple selections.

Update both the Android App and the computer Bridge (including Python dependencies),
then restart the Bridge **after active tasks finish**. Merely installing a new APK
does not add this API to an old server. This is not available in release 0.0.38.
ACP agents must advertise image input; native Copilot additionally checks the selected
model's vision and MIME/size limits. An installed agent is not proof that its current
model supports images. Select a vision model if capability is unknown/unsupported.

Images travel through the existing authenticated connection to your computer and the
selected agent/provider, not a public image host. Local copies are encrypted; Bridge
copies follow its private disk policy. On each new image upload, both sides first
clear copies saved/uploaded more than seven days ago, then clear the oldest-unused
copies if needed to fit the 256 MiB cache quota. Reading does not extend those seven
days; no checks run on a timer, startup, or while browsing history. Drafts and
queued/running inputs are protected; writes fail only if no sufficient safe space can
be reclaimed. The phone can download cleared copies for in-memory viewing when the
Bridge still has them, without refilling disk cache.
If both copies are gone, history shows an image-cleared/unavailable notice and keeps
the chat text. Cache images are not a permanent photo archive; originals in your phone's
gallery are not deleted. External provider history may show an unavailable-image marker when no
matching attachment exists in that chat.

## What you need

| On your phone | On your computer |
| --- | --- |
| Android 8.0 or later and the AgentLink APK | Python 3.11 or later, Git, and an installed, signed-in coding-agent CLI |
| Internet access | Internet access and the AgentLink bridge running |

**Microsoft Dev Tunnels is the recommended connection method and the default.**
It provides an authenticated relay, so you do not need to open inbound firewall
ports or install a separate VPN/networking app on Android. Keep tunnel access
private; never enable anonymous access.

## Get started

The commands below are for Windows PowerShell.

### 1. Install AgentLink on your phone

Open [Releases](https://github.com/gongpx20069/android-agent-link/releases) and
download `agentlink-0.0.x.apk` from the newest published version. Builds are
currently marked **Pre-release**. Open the APK on Android and allow installation
from that source if prompted.

Signed release APKs can update previous signed releases in place. A debug build
may require uninstalling before switching to a release build; uninstalling removes
its local app data.

Upgrades migrate the older chat store automatically. Keep the app open during its
first load; do not uninstall or clear data to address lag. The new encrypted chat
database is not readable by older APKs, so downgrading is not a supported rollback.

### 2. Set up your computer once

Install and sign in to your coding-agent CLI first. Then download the bridge:

```powershell
git clone https://github.com/gongpx20069/android-agent-link.git
cd android-agent-link
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e .\bridge
```

Already have a checkout? Use that folder instead of cloning again.
For Conda, uv, and additional installation options, see the
[bridge guide](../bridge/README.md).

### 3. Start the recommended Dev Tunnel connection

Run from the repository folder:

```powershell
.\.venv\Scripts\python.exe .\bridge\run.py start
```

Follow the Dev Tunnels sign-in instructions if prompted. The bridge prepares a
private tunnel for this computer and prints a pairing QR code and link. Keep
this terminal open.

On Windows, the bridge can download the Dev Tunnels CLI if it is missing.
You do not need to register an application or enter a client ID to use the
published AgentLink app.

### 4. Pair your phone

**Scan a QR code**

In AgentLink, open **Machines → Scan QR**, scan the code in the terminal, and
confirm the pairing on your computer. You can also paste the printed pairing
link. Use **Test Connection** on the saved machine to check connectivity.

**Or try account discovery without scanning**

Account discovery is new in `0.0.25`. Use the same provider and account on your
computer and phone. For example, start the bridge with GitHub:

```powershell
.\.venv\Scripts\python.exe .\bridge\run.py start --devtunnel-login github
```

In **Machines**, sign in with GitHub, complete the browser/device-code flow, and
find your computers. Select one, compare the six-digit code shown on your phone
and computer, then enter `y` in the computer terminal to approve first-time access.
Press Enter or enter `n` to decline; you do not need to type the numeric code.
GitHub consent names Microsoft's **Visual Studio Tunnel Service**.

On subsequent starts, omit the login flag to reuse the computer's existing CLI
account.

For Microsoft, use `--devtunnel-login microsoft` on the computer and Microsoft
sign-in on the phone. AgentLink requests delegated Dev Tunnels access, not just
basic sign-in; review the browser's permission prompt before approving.
The explicit permission request fixes the "code expired" failure reproduced with
the earlier request. A real personal-account login, refresh-token issuance, and
tunnel-list API access have now succeeded using AgentLink's own application ID.
No changes to your app registration are required to use the published app.

**Preview limitation:** full physical-phone discovery, pairing, and connection
remain unverified for both providers. Microsoft token refresh and connect-token
issuance still need live verification; receiving a refresh token alone does not
verify renewal. If account discovery does not work, use QR pairing.

### 5. Start your first conversation

Open **Chats → New Chat**, choose your machine and agent, and enter your project's
absolute path **on the computer**, such as `C:\Repos\my-project`. Create the chat
and send a task.

To continue previous work, choose **Existing session** in New Chat and load a
session offered by that agent. When an agent requests approval, respond from
**Approvals**. Available sessions, models, and permission behavior depend on the
installed agent CLI.

Pending requests appear as cards after the latest chat messages. Tap **Review** in
the chat's pending bar to jump to them, or use **Approvals** for all chats; handled
requests are under **History**. Review the machine, workspace and operation, use
**Full details** for the complete target, then choose a one-time option or deny.
Requests are newest first; a new arrival moves the approval list back to the top.
Cards show short previews; **Full details** opens a popup with the full context
and operation. Amber means pending, blue submitting, green approved, red
denied/error, orange expired, and gray unavailable; text labels remain visible.
**Persistent choices** require another confirmation; their scope and duration are
defined by the agent. Questions show an answer form instead of execution approval.

Each new, unexpired request raises a separate phone notification, even while
AgentLink is open. Tapping it opens the matching chat and card. Reconnects do not
repeat known requests; resolved or expired alerts are removed. Enable AgentLink
notifications and the **Approval requests** channel. Android's Do Not Disturb and
battery/background restrictions still apply; force-stopping the app stops
monitoring, and there is no cloud push fallback.

On Android, choose a session or configuration value, then press **Resume** or
**Apply** to confirm. Drafts stay with their chat when you change chats or tabs.
Use **Details** in the chat header for the full project path and connection
diagnostics. **Stop current task** requests cancellation without sending your
draft; already executed actions cannot be undone and queued messages remain.
Wait for the agent's confirmed status rather than assuming the stop request
means it has finished.

Prompts added while the agent is busy appear above the input as compact previews
(up to 80 characters/two lines). Tap a preview to expand or collapse the original
message. Long expanded text and the queue scroll within a bounded area; only the
display is shortened, not the message sent to the agent.

## Chat from your computer too

AgentLink has an optional terminal chat mode of its own, separate from the agent
CLI's native interface. It runs alongside Android through the same bridge.

From the repository folder, install the extra once and start:

```powershell
.\.venv\Scripts\python.exe -m pip install -e ".\bridge[interactive]"
.\.venv\Scripts\python.exe .\bridge\run.py start --interactive
```

Open a chat on Android. When the bridge sees just one chat and your terminal
input is empty, it selects that chat automatically: **just type to continue**.
No Chat ID to find, copy, or share.

For multiple chats, enter `/chats`, then choose a number from the list:

```text
* 1. my-project | copilot-cli | Fix login
  2. my-project | copilot-cli | Update README
Choice > 2
```

The list shows project, agent, phone chat title, status, and full workspace path.
Older phones without title support use an observed message excerpt instead.
Numbers stay stable until the bridge restarts. New phone connections and
background reconnects never switch an already selected terminal chat.

Messages use the same agent session and queue as your phone. The **full-screen
AgentLink interface** keeps your draft in a separate input area; receiving messages
does not take input focus. Other chats raise task/approval notices, and switching
shows their retained live events. This is not a download of earlier session history.

**Tools are collapsed by default**, grouped by task. `/tools` focuses the latest
group. Use `Tab` to switch between input and conversation, Up/Down to navigate,
and Enter to expand/collapse a group or individual tool. Expanded tools show their
input/output and diff data. Failed tool titles remain visible even when collapsed.
Use PgUp/PgDn to scroll, End to follow new messages, and Esc to return to input.
Mouse clicking is also supported. Browsing older content pauses automatic following.
Hold the left mouse button and drag across conversation text to select a portion
without Shift; release and press **Ctrl+Y** to copy the highlighted text. Dragging
does not expand/collapse tools. Click or drag the scrollbar on the right to browse
the retained conversation; End returns to the latest messages.
Clicking the input box restores typing and following; typing or pasting while
focused on the conversation also returns to input without losing the text.
Esc or Tab back to input, and submitting a message, resume the latest view.
Tab into the conversation alone does not pause following.

Type `/` for a command menu; Up/Down selects a completion and Enter inserts it.
`/model` opens the agent's actual model choices: Up/Down selects, Enter applies,
Esc cancels. Changes are confirmed by the agent and synchronized to Android.
Model operations are unavailable while the chat has an active task or approval.
Agents that do not advertise model selection show an explicit unsupported message.

Agent replies render **Markdown**, including headings, emphasis, code and tables.
The view updates in place, including incomplete blocks; it does not duplicate the
reply at completion. Replies longer than 8 Ki characters use source-text pages,
and tool details are paged too: focus them and use Left/Right. Narrow layouts also
fall back to source with a notice. Links/images never open or download resources;
prompts, tool details and approvals remain literal. `NO_COLOR=1` enables monochrome.
The terminal is a bounded live display, not an archive: oversized replies/details
or older evicted entries have explicit notices. Full Android delivery is unchanged.
Use `/copy` for the latest retained reply, or focus a message/tool with Tab and
arrows then press Ctrl+Y to copy that row's retained source, across its display
pages when no text selection is active. A mouse selection copies only highlighted
displayed text, not hidden details or other source pages. Truncation/eviction is
reported. Copy writes to the bridge computer's
clipboard, not to a phone or SSH client's clipboard; failures are explicit.
`/mouse` disables application mouse handling for native terminal selection;
run it again to restore tool clicks. Ctrl+C still clears input, not copies.

On Android, long-press message text, drag the selection handles to choose a portion,
then tap **Copy** in the system menu. Plan steps and expanded tool details support
the same interaction; there are no **Copy all** buttons. Selection applies to the
current page. Code sections retain a copy button; code-copy requests above 128 Ki
UTF-16 code units are refused without replacing the clipboard.

| Terminal command | Action |
| --- | --- |
| `/chats` | Show recognizable chats, then enter a number to choose. Enter cancels. |
| `/use 2` | Switch directly to chat number 2. |
| `/tools` | Focus the latest collapsible tool group. |
| `/copy` | Copy the latest retained agent reply (Markdown source) to this computer's clipboard. |
| `/mouse` | Toggle app mouse handling to use native terminal text selection. |
| `/model` | Select an advertised model for the current shared chat. |
| `/allow-all` | Choose session permission setting, Enter to review, then `y` to apply. |
| `/new copilot-cli C:\Repos\my-project` | Create a shared chat for an installed agent. |
| `/new` | Choose an installed agent and existing workspace by number/path. |
| `/resume` | Choose a saved session for the current Chat; confirm with `y` to restore it in that same Chat. |
| `/approvals` | Review pending approval details. |
| `/approve <approval-id>`, `/deny <approval-id>` | Decide a request; approval requires reviewing it first. |
| `/choose <approval-id> <option-id>`, `/answer <approval-id> <JSON>` | Select the exact permission or answer a question after reviewing `/approvals`. |
| `/pair y`, `/pair n` | Confirm or deny phone pairing after checking the displayed code. |
| `/qrcode`, `/pairing` | Show the pairing QR/link on demand; Esc returns to chat. |
| `/send <text>` | Send text that starts with `/`, rather than treating it as a terminal command. |
| `/help`, `/quit` | Show help, or stop the bridge and disconnect Android. |

Create/open a conversation on Android, or use terminal `/new`.
Android discovers new Chats automatically while open (normally within about five seconds).
Enter cancels a terminal choice without sending text to the agent; `n`/`p` page
through workspaces and saved sessions. `/resume` takes no arguments: it uses the
current Chat's agent/workspace, keeps that Chat's ID and title, and imports the
latest five available message bubbles after a context boundary. Agents without
replay restore only context. Android's same Chat receives the session change.
Use `/new` then `/resume` if you want another Chat. No prompt is sent.

Deleting a Chat on Android asks for shared deletion confirmation and removes it
locally after durably saving the request, even offline or with a stale busy status.
**Pending deletes** shows requests awaiting the original Server and their errors.
Reconnect/reopen the app to continue automatic retries; update an unsupported Bridge.
Server/interactive terminal removal waits for confirmation. Running/queued server
tasks continue and approvals are not answered: use another client to handle them.
Unsent phone-only prompts are discarded. Background retries use Android's existing
bounded monitor, not an indefinite background guarantee.
Native agent history and project files are kept; use Existing Session or `/new` then `/resume`
to open that history with a fresh Chat ID. Both App and Bridge must be updated.

Use `/rename <new name>` on the phone or interactive Server to name the current
Chat. Android's command menu also opens a name editor. Finish active/queued tasks
and session changes first. The confirmed name appears on both ends and in
AgentLink's saved-session pickers, survives restart/reconnect, and is not undone
by an older catalog response. Native Copilot updates the original session name
and confirms it by reading it back; bound Copilot names have a 100-character
provider limit. Qwen's native naming RPC is also reused. ACP-only Copilot and
other current providers use Bridge-owned aliases (their separate vendor UI may
retain its own name). See [provider details](../bridge/README.md#session-renaming).
This feature needs updated **App and Bridge**.

The bridge persists the shared catalog and a bounded
journal; terminal selection and its live display are not restored across restarts.
Interactive mode does not print the QR/link at startup: use `/qrcode` to open
a dedicated view that incoming chat output cannot replace. Ordinary server modes
still print it at startup. The original token expiry is unchanged.
Agent-advertised slash commands also appear in the menu. Unknown commands are
rejected; terminal input never executes a local shell.
`/allow-all` (also `/allow_all`) refreshes the agent's permission
setting, supports On/Off for boolean options and advertised select choices, and
requires a separate `y` confirmation after Enter. `n` returns to selection; Esc
cancels without changing anything. Enabling it may let the agent execute commands
or edit files without asking in this shared session. Existing approvals are not
automatically accepted. Changes are refused while busy and synchronized to Android
only after agent confirmation; unsupported agents are reported explicitly.

This mode displays conversation content rather than bridge event logs, even if
`--log-level debug` is supplied. Runtime errors remain visible. Pairing uses
`/pair y|n` so it does not compete with the chat input reader; ordinary server
mode still uses `[y/N]`. `Ctrl+C` cancels the current input, not the agent task.
`/quit` refuses while tasks are busy; `/quit!` explicitly stops the bridge anyway.
Ctrl+D requests normal `/quit`; closing the terminal/EOF stops the bridge, not a
guaranteed agent cancellation. Already-started configuration calls finish under
their agent timeout during shutdown.
Use a real terminal, not a redirected pipe; the standard-library server is required.

## Coding agents

| Agent | AgentLink integration |
| --- | --- |
| GitHub Copilot CLI | Native SDK transport by default. You can chat once the foreground turn yields while schedules/background tasks continue; completion is reported separately after background work settles. Requires an installed, signed-in CLI; see the [bridge guide](../bridge/README.md#copilot-background-task-lifecycle). |
| Claude Code | Uses `claude-agent-acp` 0.81.2, Node.js 22+, and local Claude authentication. See [setup](../bridge/README.md#claude-code). |
| Kimi Code | Native `kimi acp`, current JavaScript Kimi Code 2.1.1 baseline; local `kimi login`. Supports session recovery and question forms. |
| Qwen Code | Native `qwen --acp`, 0.24.6 baseline; local authentication. Supports session recovery and Qwen question forms. |
| DeepSeek Harness | Native `dsh --profile acp`, pinned 0.1.7-rc.2 preview. Supports context resume, but not historical-message replay. [Setup](../bridge/README.md#deepseek-harness). |
| OpenCode | Native `opencode acp`, 1.18.35 baseline; local provider authentication. Supports history/context recovery, advertised settings and images with a compatible model. [Setup and permission rules](../bridge/README.md#opencode). |

See [Kimi/Qwen setup and limitations](../bridge/README.md#kimi-code-and-qwen-code).
Use Android `/config` or terminal `/config <id>` for advertised mode/reasoning
settings. Other agents are not currently integrated. An installed CLI appearing
in the machine's agent list does not by itself prove successful authentication.

For DeepSeek Harness, saved AgentLink messages are retained; imported external
sessions do not include their old messages. Session changes show a context
boundary. If bridge events have expired, a missing-history warning remains
visible; continuing does not mean those messages were recovered.

OpenCode permits most operations by default. Configure local `permission` rules
to `ask` for actions you want to review; otherwise those actions do not generate
approval cards or notifications. AgentLink shares its managed OpenCode Chat
between phone and terminal, not a separately running native OpenCode TUI.

## Staying connected

Account-paired connections obtain fresh tunnel connect credentials when needed,
provided the account remains authorized. Expired or revoked GitHub credentials
require signing in again.
Microsoft refresh is implemented but has not yet been live-verified.
This is not a promise of a permanent connection or unattended computer login.

- Keep the computer awake and leave the bridge running.
- With QR pairing, expired tunnel credentials may require restarting the bridge and scanning a fresh code.
- If the computer reports an expired Dev Tunnels login, follow the login command in its error message and restart the bridge.
- Android background monitoring is currently limited to one hour; it is not an always-on service.

## Other connection options

Dev Tunnels is the first choice. If you already use Tailscale, you can instead run:

```powershell
.\.venv\Scripts\python.exe .\bridge\run.py start --transport tailscale
```

Both phone and computer need Tailscale installed, connected, and signed in to the
same tailnet. Pair through the bridge's QR code. ZeroTier setup is not automated.
Local transport is for testing and does not make the computer remotely reachable.

## Optional: Mochi integration

On the same phone, connect AgentLink from Mochi's Tools settings, review the caller
and scope in AgentLink, and authorize. Mochi, Android and the terminal use the
bridge's shared workspace/chat/task state; credentials stay in AgentLink and
execution approvals remain human decisions.

Update both Android apps **and the computer bridge**. Enable Mochi's AgentLink
provider/tools and its bundled AgentLink skill. Connect from the provider card;
AgentLink owns resource/capability selection and revocation. Open the exact shared
chat in AgentLink to inspect or approve work. Human messages invalidate stale
Mochi follow-ups; cancelling a Mochi tool wait does not cancel the remote task.

New Mochi-submitted tasks support durable result receipts. Mochi collects these
read-only, keeps result cards locally, and may give a short briefing on the next
“Hi Mochi” rather than speaking unexpectedly. A second wake dismisses that brief
and its unread markers, not the task history or remote execution. Input takes
priority, so unsupported simultaneous speech skips the brief. Collection may be
delayed by Android background limits or an offline computer. “Run ended” is not
a claim that the result was verified. Open the card's original chat to inspect
the answer, approve, continue or cancel.

Workspace creation is disabled unless the bridge owner explicitly permits a root:

```powershell
python .\bridge\run.py start --interactive --workspace-root C:\Repos
```

The root must already exist. Directory creation, existing-directory registration,
HTTPS Git clone, and Git worktree creation are restricted to descendants of allowed
roots. `/new` in the terminal registers a shared chat; refresh Android's shared
chats to discover it. Use the default stdlib server for this integration.

The bridge saves a bounded shared journal and task identities in private local
storage. Restarted unfinished tasks are reported as interrupted, never retried
automatically. Client drafts, folding and scroll position remain local. See the
[bridge guide](../bridge/README.md) for retention and recovery boundaries.

## Need help?

The computer terminal now shows task and tool summaries instead of streamed
message fragments. For more diagnostic metadata, add `--log-level debug` to the
bridge start command. This does not change streaming replies on your phone.

| Problem | What to try |
| --- | --- |
| `android-acp-bridge` is not recognized | Use the explicit `.\.venv\Scripts\python.exe .\bridge\run.py start` command above, from the repository folder. |
| Phone cannot connect | Check that the computer is awake and the bridge is running. For QR connections, refresh an expired QR/tunnel credential. |
| Account discovery shows no computers | Update and restart the bridge. Check that both devices use the same provider and account; GitHub and Microsoft are separate identities. |
| Find shows only one of two computers | Update the Android app: discovery now checks regional details when the global list omits bridge ports. Keep both bridges running with distinct tunnel IDs; do not reuse `--devtunnel-id agentlink` on both. |
| Dev Tunnels reports `Login token expired` | Use the exact CLI login command printed by the bridge, then restart it. Phone sign-in does not renew the computer's login. |
| `ClientSSH ... send window is full` | Dev Tunnels is waiting for SSH channel flow-control credit. Occasional pauses can recover automatically; sustained warnings plus stalled output warrant checking the network and whether the receiving app is consuming data. This message alone does not mean the agent failed. |
| Pairing was cancelled but the computer still waits | Press Enter to dismiss its outstanding confirmation prompt before trying again. |
| Agent is missing or fails to start | Install and sign in to the agent CLI on the computer, and check that its ACP command works there. |
| Copilot reports `SDK supports versions 3-3, but server reports version 4` | Update the Bridge source and migrate to its pinned `microsoft-copilot-sdk` dependency, then restart. Updating the old `github-copilot-sdk` package alone is insufficient; see the [SDK migration steps](../bridge/README.md#copilot-background-task-lifecycle). |

To update the bridge, stop it, run `git pull --ff-only` in your checkout, repeat the
pip install command above, and start it again. Use matching app and bridge versions
for new features. Older installations can retain their fixed tunnel address with
`--devtunnel-id agentlink`; otherwise rediscover or re-pair the new computer tunnel.

For the SDK v4 migration, uninstall `github-copilot-sdk` from the Bridge's virtual
environment **before** reinstalling the updated Bridge. The replacement SDK uses
the same `copilot` import namespace; do not install both distributions together.

For more setup and troubleshooting, see the [bridge guide](../bridge/README.md).
For bugs, include the app version and the error message in a
[GitHub issue](https://github.com/gongpx20069/android-agent-link/issues), but never
include pairing links, login codes, or tokens.

## Contributing

Looking to build or extend AgentLink? Start with the
[technical documentation](README.md) and [contributor instructions](../CLAUDE.md).
