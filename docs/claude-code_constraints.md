# Claude Code constraints

Hard limits of Claude Code that features must be designed around. Measured or documented facts only, each dated.

## Measured (step A's spike, 2026-12-01)

Measured on fe-pro as `agent`, in a scratch folder whose project settings logged every hook's input. Versions: the CLI `claude` 2.1.318; the engine the desktop app runs for an SSH session on fe-pro (`~/.claude/remote/ccd-cli/`) 2.1.330; the desktop app on the G14 (version not recorded). "App session" below means a desktop-app Code session over SSH to fe-pro. A local session on the G14 was used only for the mod test. Re-measure when the versions move far.

### Waking a session: `asyncRewake`
- **Rewake works while the session is idle, in the CLI and in an app session.** A hook that exits 2 starts a new turn with no input; its stderr reaches the model inside a `<task-notification>` with summary "Stop hook feedback". A 90 s rewake and a 30-minute one each woke both the CLI and the app session.
- **The timeout is enforced, and settings set no maximum.** The settings schema takes any positive number of seconds; `timeout: 7200` was accepted. A hook with `timeout: 20` that slept 45 s was killed and woke nothing. The longest wait measured is 30 minutes.
- **A rewake arrives as a `UserPromptSubmit`.** The hook's `prompt` is the `<task-notification>` text, not anything Finn typed, so every `UserPromptSubmit` hook (including the rewake hooks on it) runs again on each rewake. A rewake hook needs a guard against re-arming itself, and "presence from UserPromptSubmit" must ignore prompts that start with `<task-notification>`.

### Resuming a session from outside
- **`claude -p --resume <id>` works on a session that is still open, in the CLI or in the app, but it forks the history.** The headless turn is appended to the same transcript file under the same session id, as a second branch from the same parent message. The open session's process never sees it: asked to quote its previous reply afterwards, the open session (CLI and app alike) quoted its own last reply, not the headless one.
- **The app shows the headless turn only after the app is restarted**, not live and not after switching sessions. Even then the session's process (unchanged across the restart) continues from its own branch.
- **An app session's process on fe-pro outlived quitting and reopening the app** (same PID before and after). Whether a resume continues from the newest branch once that process is gone is not measured.
- A headless resume fires `SessionStart` with `source: "resume"`, then `UserPromptSubmit`, `Stop` and `SessionEnd`, in a process of its own.

### Opening the app from outside
- **`claude://code/new?ssh_host=…&ssh_folder=…&q=…` opens the app's new-session page with the SSH host, folder and prompt filled in** (measured on the G14, Windows). The prompt is not sent until Finn presses send, and reaches the session wrapped in `<pasted_content>` tags. It needs the SSH host as written in the app's saved connection (`fe-pro-agent` here).
- **No link opens an existing session**, and none starts a local (non-SSH) app session; the docs describe none. `claude-cli://open?cwd=…&q=…` opens the CLI in a new terminal window, not the app (documented, not measured).

### Permission prompts
- **A `PermissionRequest` hook runs alongside the local dialog, and whichever answers first wins**, in the CLI and in the app. The dialog shows while the hook waits. When the hook allows, the dialog closes by itself and the tool runs. When Finn answers the dialog first, the tool runs at once, the hook keeps running, and its later answer is ignored.
- A `Notification` of type `permission_prompt` follows about 6 s after the dialog opens, in both.

### Stop hooks
- **`Stop` input carries `stop_hook_active`**: false on a normal stop, true on the stop right after a stop hook blocked. It also carries `last_assistant_message`, `background_tasks` (id, type, status, description, command) and `session_crons`. Blocking with `{"decision": "block", "reason": …}` makes the model continue with the reason, in the CLI, the app and a Remote Control session.
- **`SubagentStop` fires after most turns with `agent_type: ""` and no `SubagentStart`**: Claude Code's own helper agents, not the session's subagents. Anything counting subagents must ignore them.

### Live text: `MessageDisplay`
- **`MessageDisplay` streams the assistant's text as it is written, one completed line per call**: `delta` (the new line(s)), `index`, `final`, `turn_id`, `message_id`. A 25-line reply came as 27 calls over 4 s. Text only: no tool calls, thinking or command output. Fires in the CLI and in app sessions.

### Background commands
- **A background command's completion reaches hooks as a `UserPromptSubmit`** whose `prompt` is a `<task-notification>` with `<task-id>`, `<status>completed</status>`, the output file and a summary with the exit code. There is no hook event of its own. While it runs, `Stop` input lists it in `background_tasks` with `status: "running"`; the stop after completion has it gone.

### Notifications
- `idle_prompt` fired 60 s after a CLI turn ended. None was seen from the app session in about 10 minutes of it sitting idle.

### Mods
- **A mod's `$.http.fetch` runs where the session's engine runs.** In an app session over SSH, the request came from fe-pro itself; in a local G14 session, from the G14's tailnet address. Both reached a server on fe-pro's tailnet address and drew the answer in a pane. The mod was installed where the engine runs: under `agent`'s `~/.claude` on fe-pro for the SSH session, with `claude plugin install` on the G14 for the local one.

### Remote Control
- **Remote Control works with a CLI-started session**: `claude --remote-control <name>` printed a `claude.ai/code/session_…` link, and a message sent from the phone ran in the CLI session, hooks included.

### Settings
- **An unknown hook event name in a settings file stops an interactive start with a warning dialog** (the CLI 2.1.318 doesn't know `PreSkillShellCommand`); the rest of the file still applies. A plugin must use only events the oldest Claude Code it runs on knows.

## Measured (step C's plan, 2026-12-06)

Measured on fe-pro as `agent` with the CLI 2.1.318, in a scratch folder, against a local logging server whose endpoint could sleep 8 s. The sessions were `claude -p` and an interactive CLI in tmux, started with a clean environment (a `claude` started from inside another session inherits its `CLAUDE_CODE_ENTRYPOINT` and `CLAUDE_CODE_HOST_SESSION_ID`).

### HTTP hooks
- **`async: true` does nothing on an HTTP hook: it still blocks the tool call.** With a PostToolUse HTTP hook on the 8 s endpoint, Bash calls came about 9.5 s apart with `async: true` and without it; against a fast endpoint, 1.3 s apart. The setting is accepted silently.
- **Header interpolation works for the session's own environment**: `"Authorization": "Bearer $SWY_TOKEN"` with `allowedEnvVars: ["SWY_TOKEN"]` arrived filled in.
- **An HTTP hook in a plugin can't send the plugin's sensitive option**: `$CLAUDE_PLUGIN_OPTION_TOKEN` (listed in `allowedEnvVars`) arrived empty, and `${user_config.token}` arrived literally. The desktop app doesn't start sessions from a shell profile, so an HTTP hook has no place to get a secret from.

### Async command hooks
- **An `async: true` command hook doesn't block**: a PostToolUse hook running `curl` to the 8 s endpoint left Bash calls 1.2 s apart, and each POST reached the server about 35 ms after its tool call ended.

### Plugins
- **A plugin installs from a local marketplace folder** (`claude plugin marketplace add <path>`, then `claude plugin install <name>@<marketplace> --scope project|user`). Installing reports options left unset.
- **`userConfig` options** are set with `claude plugin configure <plugin> --values-stdin` (a JSON object on stdin, so a secret never sits on a command line) or `--config key=value` at install. A **`sensitive: true`** value goes to `~/.claude/.credentials.json` under `pluginSecrets` (mode 600; the macOS keychain instead, per the binary's schema text, not measured); others go to the user `settings.json` under the plugin's `options`. Uninstalling removes both.
- **Command hooks get every option as `CLAUDE_PLUGIN_OPTION_<KEY>`**, the sensitive one included, plus `CLAUDE_PLUGIN_ROOT`.

### Sessions
- **`CLAUDE_CODE_ENTRYPOINT`** in a hook's environment is `cli` for an interactive CLI, `sdk-cli` for `claude -p`, and `claude-desktop` in an app session (read from an app session's own environment, not from a hook in one).
- **`/clear` starts a new session id** (`SessionStart` with `source: "clear"`); **`--resume` keeps the id** (`source: "resume"`).
- **A repo's `.claude/settings.json` `env` reaches hook processes** (`"env": {"SWITCHYARD": "off"}` arrived in a SessionStart command hook).
- **SessionStart output:** `systemMessage` shows in the CLI as `SessionStart:startup says: <text>` above the first prompt, and `hookSpecificOutput.additionalContext` reaches the model. Not checked in the desktop app.
- **The session's title is in its transcript** (`transcript_path`), not in any hook input: the app's title as `{"type": "custom-title", "customTitle": …}` (also `agent-name`), the CLI's generated one as `{"type": "ai-title", "aiTitle": …}`. Undocumented format.

## Measured (step C's verify, 2026-12-06)

Measured on fe-pro as `agent` with the Switchyard plugin installed from the checkout, against the dev server. The CLI was 2.1.318 and **updated itself to 2.1.337 partway through** (the queue and opt-out checks ran on 2.1.337).

- **The hook's own run time** (`uv run --script event.py`, `uv` 0.13.10, the event POSTed to the dev server): about 30 ms warm, 60 ms for the first runs; a bare `python -c pass` is 6 ms.
- **The `permission_prompt` Notification fires about 6 s after the permission prompt appears**, not when it appears; until then the session reads as `working`.
- **Escape on a permission prompt interrupts the turn, and nothing fires** (2.1.337, logged for 75 s after): no Stop, PostToolUse, PostToolUseFailure, PermissionDenied, StopFailure or `idle_prompt` Notification. The session keeps `needs_permission` and its running tool until its next event (a prompt, or the end).
- **`PermissionRequest` fires the moment the permission prompt appears** (2.1.337), about 6 s before the `permission_prompt` Notification.
- **Approving a permission prompt fires no hook of its own** (2.1.337): the approved tool's PostToolUse is next, then the turn's Stop. **In auto mode, PermissionRequest doesn't fire** for a call auto mode approves (only PreToolUse and PostToolUse).
- **The hook events 2.1.318 knows**, from its own warning: PreToolUse, PostToolUse, PostToolUseFailure, PostToolBatch, Notification, UserPromptSubmit, UserPromptExpansion, SessionStart, SessionEnd, Stop, StopFailure, SubagentStart, SubagentStop, PreCompact, PostCompact, PreModelSwitch, PostModelSwitch, PermissionRequest, PermissionDenied, Setup, TeammateIdle, TaskCreated, TaskCompleted, Elicitation, ElicitationResult, ConfigChange, WorktreeCreate, WorktreeRemove, InstructionsLoaded, CwdChanged, FileChanged, DirectoryAdded, MessageDisplay. **2.1.337 adds `Interrupt`** (it starts without a warning; 2.1.318 warns "Unknown hook event … was ignored" and carries on).
- **`Interrupt` fires the moment a turn is interrupted** (2.1.337, the CLI, 2026-12-07): on Escape at a permission prompt and on Escape mid-reply, with no Stop after it. Its input carries the common fields plus `prompt_id`, `effort`, `source: "user"`, `reason: "stop"`, `via: "terminal"`. Not checked in the desktop app.
- **A headless `claude -p` session gets no generated title** (no `ai-title` in its transcript); an interactive CLI session got one after its first turn.
- **`systemMessage` from SessionStart shows in the CLI** as `SessionStart:startup says: <text>` (2.1.337 too).

## Measured (step C's verify live round, 2026-12-08)

The plugin installed from each machine's checkout of the branch, against the dev server, in desktop-app sessions: the G14's app (Windows) running sessions on the G14 and on fe-pro over SSH (as `agent`), and the Mac's app. `uv` 0.13.10 everywhere.

- **The hook's own run time on the laptops** (`uv run --script event.py PreToolUse` with `SWITCHYARD=off`, so nothing is sent; first run, then second): the Mac 168 ms then 82 ms (`time`), the G14 191 ms then 172 ms (PowerShell `Measure-Command`). fe-pro's is above.
- **The hook command works on Windows** under the desktop app: the G14's sessions registered, with the `C:\…` folder, and sent their state and live text.
- **A session the app runs over SSH uses the app's own Claude Code, not the machine's CLI**: the app installs it on the remote as `~/.claude/remote/ccd-cli/<version>` (fe-pro's `agent` had 2.1.330, 2.1.334 and 2.1.335), and `claude update` doesn't touch it. The G14's app said it was up to date while its fe-pro sessions ran 2.1.335 and `agent`'s CLI was 2.1.337. So those sessions ignore `Interrupt` until the app ships 2.1.337 or later, and their transcripts recorded no warning about it.
- **PermissionRequest and Interrupt in the desktop app** (the Mac): the prompt read as `needs_permission` 15 ms after the tool started; approving gave `working` then `waiting`; Escape gave `waiting` with the tool cleared. The Mac app's version wasn't read; it fired `Interrupt`, so it is 2.1.337 or later.
- **Whether the desktop app shows SessionStart's `systemMessage` varies**: the G14's app showed nothing for a session on fe-pro (2.1.335), while the Mac's app showed it as a collapsed "Claude Code notice" in the conversation (a session on the Mac, version not read). The transcript records it (`hook_system_message`), and `additionalContext` still reaches the model: told there to say the note at the start of its first reply, the session did.
- **The desktop app on the G14 starts and ends a session in a folder without a prompt** (SessionStart and SessionEnd in the same millisecond, in a folder the app had open), seen once.
- **`claude plugin update` goes by the version in `plugin.json`**: for a plugin installed from a GitHub marketplace, new commits with the version unchanged were skipped as already up to date (the Mac, after `claude plugin marketplace update`). A plugin installed from a local folder is read from that folder, so edits apply at the next session start.
- **`uv run --script` uses an installed python.org Python on the Mac** (`/Library/Frameworks/Python.framework/Versions/3.14`), whose certificate store is empty until its *Install Certificates* step is run: every HTTPS request from it failed with `CERTIFICATE_VERIFY_FAILED` while `curl` to the same URL worked. The plugin now loads macOS's `/etc/ssl/cert.pem` itself.
- **Archiving a session in the app that runs it ends the session** (SessionEnd fires, so it reads `ended`): on the Mac for its own sessions, and in the G14's app for a session it runs on fe-pro over SSH. Archiving one **over Remote Control from another device doesn't**: the session stayed in the Mac's list, kept running and sent nothing until it was archived on the Mac too. **Deleting a session in the G14's app sent nothing** (one try; it stays `waiting`).

## Documented, not yet measured (read in Anthropic's docs, 2026-11-26 to 2026-12-01)

Gathered by the planning chat (`docs/Planning/origin-handoff.md` §11) and the spike. Move each to *Measured*, with its date, once checked.

- **Hooks** fire the same events in the terminal, IDE extensions, the desktop app and cloud sessions. Every hook gets `session_id`, `transcript_path`, `cwd`, `permission_mode`, `hook_event_name`. Default timeouts: 600 s for command, http and mcp_tool hooks (30 s on UserPromptSubmit, 10 s on MessageDisplay); `SessionEnd` gets 1.5 s unless raised. After eight consecutive Stop-hook continuations Claude Code ends the turn anyway (`CLAUDE_CODE_STOP_HOOK_BLOCK_CAP` raises it). (code.claude.com/docs/en/hooks)
- **HTTP hooks** (async and headers measured above, 2026-12-06) POST the hook's JSON to a URL; a non-2xx or connection failure is a non-blocking error unless `onFailure: "block"`. (same)
- **`"async": true`** command hooks (not blocking measured above, 2026-12-06) run in the background, timeout not enforced, output delivered next turn. Under `claude -p`, async hooks still running at teardown are killed. (same)
- **SessionStart** can return `additionalContext` (≤10,000 chars). (same)
- **PreToolUse can answer AskUserQuestion**: `permissionDecision: "allow"` plus `updatedInput` with `answers`. (same)
- **Agent view** (`claude agents`, research preview) lists background sessions; `claude agents --json --all` gives `state` (working/blocked/done/failed/stopped), `status`, `waitingFor`. No documented non-interactive way to send a reply. Background sessions survive closing the terminal and sleep; a reboot stops them; an unattached idle session's process stops after about an hour (pin to keep it). (code.claude.com/docs/en/agent-view)
- **The desktop app's Code sidebar** only lists sessions created in the app; CLI sessions don't appear (GitHub issues #22723, #43786, #58670).
- **Mods** can draw panes and bands with tabs, buttons and text fields, and run with full user permissions, not sandboxed. (code.claude.com/docs/en/plugins/mods/overview)
- **Channels**: an MCP server (stdio subprocess) pushes `notifications/claude/channel` events into a running session; events queue and are processed in order; it can relay permission prompts. Custom channels need `--dangerously-load-development-channels` plus a confirmation during the research preview; the flag is ignored with `-p`. (code.claude.com/docs/en/channels-reference)
