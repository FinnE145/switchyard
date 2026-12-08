# Plugin skeleton and session hooks (C)

Step C of `docs/Planning/roadmap.md`.

**Estimate.** Nothing recorded covers a plugin yet. The server half is about B's size (B's implement took 18 minutes), and the whole is smaller than O (O's implement took 1 h 19 min). Planned 2026-12-06; planning started 21:45 UTC and the spec was written at 22:20.
- Implement: about 1–1.5 h wall, about 5 min of Finn's (questions only).
- Verify, including the deploy and installing on three machines: about 2 h wall, 40–50 min of Finn's: installing `uv` and the plugin on the G14 and the Mac, making three machine tokens, running `deploy.sh`, and opening a session on each surface to see it register.

## What C is

The Switchyard plugin for Claude Code, and the server's first write path: sessions register themselves, keep their state current, record when Finn is present, and stream what they are doing (tool calls and live text) for the status bubbles. After C, every Claude Code session on a machine with the plugin appears on the server under its project, with its state. Nothing here creates tasks (D) or shows anything new in a UI (H, K).

Design read for it: `docs/design.md` §4 (clients, where the bubble data comes from) and §5 (in-chat mode). Measured facts it rests on: `docs/claude-code_constraints.md`, *Measured* (step A, 2026-12-01, and step C's plan, 2026-12-06).

## Where planning departed from the roadmap and earlier decisions
- **Every hook is a command hook, none is an HTTP hook.** The setup decision (CLAUDE.md *Tech Stack*, "a hook that only POSTs to the server is one of Claude Code's HTTP hooks") doesn't survive measurement (2026-12-06): an HTTP hook blocks the tool call even with `async: true`, and an HTTP hook in a plugin cannot send the plugin's sensitive token. Every hook runs one stdlib-only Python script through `uv`. This also lets the script trim each event on the machine, so command text, file contents and tool output never leave it.
- **The roadmap's "HTTP hooks can send headers from environment variables"** is true (measured), but only for the session's own environment, which the desktop app doesn't take from a shell profile; it doesn't help a plugin.
- **`httpx` is not used in C.** The hook script is stdlib only (`urllib`), so `uv` runs it without installing anything. `mcp` and `httpx` arrive with D's MCP server.

## Where the implementation departed (2026-12-06)
Each of these was a choice the spec left open or got wrong; the text below is already changed to match.
- **A time with no zone is refused** (422): it can't be ordered against the others. A zoned time is converted to UTC and kept to the millisecond (Verify, below).
- **An empty `prompt_line` never becomes `first_prompt`**: a prompt with no text must not block the first real one. Empty registration strings (`title`, `surface`, `machine`, `folder`) count as not sent, so an empty `title` can't erase a real one.
- **The project in an event is an object** `{"identity", "name"}`, or null.
- **Status handling in the queue** (the spec covered connection failure, 401/403, 5xx and "other 4xx"): a **3xx is kept and the flush stops**, like a connection failure, since it means the server URL is wrong and the events should survive fixing it. A **401 or 403 deletes that event and stops the flush**; **any other 4xx deletes it and carries on** with the rest.
- **A redirect is never followed**: the token goes to the configured server only.
- **Start-up lines for the statuses the table doesn't name** (any other 4xx or a 3xx) use the 5xx wording, `… server error (<status>).`: no failure is silent.
- **The network limit is enforced from outside the request** (the run does its sending in a thread and gives up when the budget ends), because a DNS lookup ignores socket timeouts. SessionEnd's budget is 1 s (the 1.5 s hook limit leaves no room for more); SessionStart's is 3 s, the rest 5 s. The 2 s connect timeout and 5 s read timeout are as specified.
- **A queue claim left behind by a killed sender returns after 60 s**, so being killed mid-send loses nothing. A queued event's age is the time it was queued (in its file name), not the file's modified time, which moves with each claim. A file in the queue folder that isn't ours ages out at once.
- **A machine that is not set up queues nothing.** There is no server to send to, and the queue would only fill.
- **The title fallback is the reader's**: C stores the first prompt in `first_prompt` and leaves `title` empty until Claude Code has a title; the sidebar (H) and bubbles (K) show `first_prompt` while `title` is null.
- **`activity.background` is 0** until a `stop` reports a count.
- **B's session read test changed**: a session now carries the new keys (all null for one that sent no event).
- **Event times carry milliseconds** (Finn, Verify, 2026-12-07): `at`, and so `state_at`, `last_event_at`, `present_at` and the activity times, are UTC to the millisecond, always three digits (`2026-12-02T12:00:00.123Z`), so they order as strings. Whole seconds let a short turn's prompt and stop share a second, and their async hooks arrive in either order; a tie goes to the later arrival. The times the server stamps itself (`created_at` and the rest) stay whole seconds.
- **Two more hooks, `PermissionRequest` and `Interrupt`** (Finn, Verify, 2026-12-07; measured in `docs/claude-code_constraints.md`). Escape fires no Stop, so an interrupted session kept `needs_permission` or `working` and its tool until its next event; `Interrupt` (new in Claude Code 2.1.337) now sets `waiting` and clears the tool. `PermissionRequest` fires when the prompt appears, about 6 s before the `permission_prompt` Notification, and doesn't fire when auto mode decides. Approving a prompt fires no hook either, so **a `tool_start` or `tool_end` on a session in `needs_permission` sets it back to `working`**.
- **The session passes the start-up note on** (Finn, Verify, 2026-12-08; measured in `docs/claude-code_constraints.md`): the desktop app never shows SessionStart's `systemMessage`, so a failure was silent there. `additionalContext` now carries the same note and tells the session to say it in one line at the start of its first reply, for an opted-out repo too. The failure notes read `Switchyard is on but failed to …`.
- **A Mac trusts its system's roots** (Finn, 2026-12-08, after the production switch): the Mac's plugin read every HTTPS send as unreachable, because `uv` ran it with python.org's Python 3.14, whose certificate store is empty until *Install Certificates* is run. On macOS the script now also loads `/etc/ssl/cert.pem`.

## Not in C
- Tasks, actions, the MCP server, `await_response`, the Stop-hook pause rule and the rewake waiter: **D** (the waiter) and **J** (answer delivery).
- Showing sessions, state or activity in a UI: the bubbles are **K**, the sidebar's sessions **H**. C serves them through the read API only (Finn, 2026-12-06).
- Renaming projects: **I** (project pages).
- Folders outside git get no project. Finn may want that changed later; it is in `feature_ideas.md`.
- Answering anything: no token can, whatever its permissions (O). C's events never answer.

## Decided (Finn, 2026-12-06)
1. **Project identity:** repos whose `origin` remote normalizes to the same address are one project on every machine. A git repo with no `origin` is a project of its own per machine and folder. A folder outside git gets no project (`project_id` null).
2. **Project name:** the repo's name (the remote's last path segment, or the folder's name). Renaming is I's.
3. **Every session registers**, interactive and headless (`claude -p`) alike.
4. **Per-repo opt-out, now:** `"env": {"SWITCHYARD": "off"}` in the repo's `.claude/settings.json` (or `settings.local.json`). An opted-out repo sends nothing at all and queues nothing. At session start it tells both Finn and the session, so the session uses in-chat mode.
5. **Session title:** Claude Code's own title for the session (the app's title, or the CLI's generated one), read from the transcript. Until there is one, the first line of the first real prompt. D's tools will let a session name itself later.
6. **Command text is never sent unless it matches a whitelist**: regexes in the plugin's code, with a copy the server checks too. The list starts with one entry, `run-reviewed` (with or without `-s`) on one script in `/srv/fe-pro/review/`. A command that doesn't match shows as Claude's one-line description of it.
7. **Every tool sends activity**: the tool's name plus a short label (below).
8. **Activity is kept as current state only**, never as a log.
9. **Live text (`MessageDisplay`) is in C.**
10. **The token lives in the plugin's sensitive setting**: `~/.claude/.credentials.json` (mode 600) on Linux and Windows, the keychain on the Mac.
11. **Failures at start are shown once**, to Finn and to the session. Per-tool events that fail later are dropped quietly.
12. **Lasting events are queued** while the server is unreachable and sent once it is back; activity and live text are dropped.
13. **No UI in C.**
14. **Verify installs on fe-pro (as `agent`), the G14 and the Mac.** `uv` is installed once on each; on fe-pro, `agent` installs it in its own home.
15. **Activity and live text live in the server's memory only**, never in the database or its backups. After a restart the bubbles have no activity until the next event.
16. **Install from this repo as a GitHub marketplace**, at user level, updated with `claude plugin update`. During Verify, before the merge, each machine installs from its local checkout of the branch.
17. **A hidden session that gets new events stays hidden.**
18. **New activity in a shelved project unshelves it**, now.
19. **New activity in a hidden project brings the project back** (its hidden sessions stay hidden).
20. **Tokens:** one per machine, with *everything: write*. The "own" area wouldn't let the G14's token add a session to a project fe-pro's token created. Any session on a machine can read that machine's token; it can still never answer.

## The plugin

### Layout and install
- `plugin/` holds the plugin: `.claude-plugin/plugin.json` (name `switchyard`), `hooks/hooks.json`, `hooks/event.py`.
- `.claude-plugin/marketplace.json` at the repo root makes the repo a marketplace named `switchyard`, whose one plugin's source is `./plugin`.
- Install on a machine: `claude plugin marketplace add FinnE145/switchyard` (or the local checkout's path during Verify), then `claude plugin install switchyard@switchyard` (user scope).
- **Options** (`userConfig`):
  - `server_url`: e.g. `https://switchyard.fmje.dev`, or the dev server `http://100.64.132.111:45651`.
  - `token`, **`sensitive: true`**: a machine token (`sy_…`), or on dev the dev sign-in secret.
  - `machine`: the name shown for the machine (`fe-pro`, `G14`, `Mac`); when empty, the hostname.
- Finn sets the token through the `/plugin` configure dialog in Claude Code, or `claude plugin configure switchyard@switchyard --values-stdin` reading from a file, so it never sits on a command line or in shell history.

### Hooks
Only events Claude Code knows: all but `Interrupt` are known to 2.1.318, and `Interrupt` from 2.1.337, so 2.1.337 is the oldest the plugin fully supports (an older one shows a settings warning at start, ignores that hook and carries on). Each runs `uv run --script "${CLAUDE_PLUGIN_ROOT}/hooks/event.py" <event>`; the command must work under Git Bash on Windows as well as bash and zsh.

| event | mode | sends |
|---|---|---|
| `SessionStart` | **synchronous**, hook timeout 5 s, the script's own network budget 3 s | `session_start` (lasting), and prints the start-up lines below |
| `UserPromptSubmit` | async | `prompt` or `wake` (lasting) |
| `Stop` | async | `stop` (lasting) |
| `Notification` | async | `notification` (lasting) |
| `SessionEnd` | synchronous, the default 1.5 s | `session_end` (lasting) |
| `PreToolUse`, `PostToolUse` | async | `tool_start`, `tool_end` (activity) |
| `MessageDisplay` | async | `line` (activity) |
| `PermissionRequest` | async | `permission` (lasting) |
| `Interrupt` | async | `interrupt` (lasting) |

**Hooks never slow a session** (CLAUDE.md Hard rules): every per-tool and per-line hook is `async: true`. The two synchronous ones fail open: the script gives up on the network within its budget, queues the event, and exits 0. SessionEnd writes the event to the queue before it tries to send, so being killed at 1.5 s loses nothing.

### What each event carries
The script builds each event from the hook's input and sends only these fields. **Nothing else from the input leaves the machine**: no `tool_input` beyond the label, no `tool_response`, no prompt text beyond the first line below, no notification message, no `last_assistant_message`.
- **Every event:** `session_id` (Claude Code's), `event`, `at` (the machine's UTC time when the hook ran, to the millisecond).
- **Every lasting event also carries the registration fields**, so a session registers from whichever event reaches the server first: `machine`, `surface` (`CLAUDE_CODE_ENTRYPOINT` as is: `cli`, `claude-desktop`, `sdk-cli`, …), `folder` (the input's `cwd`), `project` (below, or null), and `title` when one is found (below).
- `session_start`: `source` (`startup`, `resume`, `clear`, `compact`).
- `prompt` (a `UserPromptSubmit` whose prompt doesn't start with `<task-notification>`): `prompt_line`, the first non-empty line of the prompt cut to 200 characters. **`wake`** is the same hook when the prompt does start with `<task-notification>` (a rewake or a finished background command, step A): it carries nothing more, and is not presence.
- `stop`: `background` (how many of the input's `background_tasks` have `status: "running"`).
- `notification`: `notification_type` only.
- `session_end`: `reason`.
- `permission`, `interrupt`: nothing more (nothing from `PermissionRequest`'s `tool_input`).
- `tool_start`: `tool` (the tool's name), `label`, and `command` only when it matches the whitelist. `tool_end`: `tool`.
- `line`: `text`, the last non-empty line of `delta`, cut to 300 characters.

**Labels**, cut to 200 characters:
- Read, Edit, Write, NotebookEdit: the file path, relative to `cwd` when it's inside it.
- Grep, Glob: the pattern.
- WebFetch: the URL's host only.
- Bash: the tool input's `description`, or an empty label without one. The command itself goes in `command`, only when whitelisted.
- Agent (Task): its `description`.
- Every other tool, MCP tools and WebSearch included: no label, just the name.

**The command whitelist** is a list of regexes in `event.py`, each matched against the whole command (`fullmatch`). It starts with `run-reviewed( -s)? /srv/fe-pro/review/[A-Za-z0-9._-]+\.sh`. The server holds the same list (below).

### Project identity
Worked out by the script with `git -C <cwd>`, nothing else:
- `remote get-url origin` succeeds → **identity** `git:<host>/<path>`, lowercased, with any scheme, user, port and trailing `.git` or `/` removed, and the scp form (`git@github.com:Owner/Repo.git`) read the same as `https://github.com/Owner/Repo`. Both give `git:github.com/owner/repo`. **Name:** the last path segment as written (`Repo`).
- In a git repo with no `origin` → identity `local:<machine>:<toplevel path>`, name the toplevel folder's name.
- Not in git, or `git` missing → no project.
- Worktrees of one repo share its `origin`, so they are one project.

### Title
On `session_start`, `prompt`, `wake` and `stop` the script reads the last 256 KB of `transcript_path` and takes the **last** `custom-title` entry's `customTitle`, else the last `ai-title` entry's `aiTitle` (measured format, undocumented: `docs/claude-code_constraints.md`). Nothing found, or the file unreadable or unparseable, sends no title; the server keeps what it had. The title is cut to 200 characters.

### Sending, the queue and failures
- **Requests:** `POST <server_url>/api/events` with the token as `Authorization: Bearer`, JSON, a 2 s connect timeout, 5 s overall (3 s in SessionStart).
- **HTTPS** uses Python's default checks (certificate and hostname). On macOS the script also trusts the system's roots, `/etc/ssl/cert.pem`, when that file exists: python.org's Python there trusts nothing until its *Install Certificates* step is run, and `uv` picks that Python when it is installed. A failed check reads as unreachable.
- **Lasting events** (`session_start`, `prompt`, `wake`, `stop`, `notification`, `session_end`, `permission`, `interrupt`) are written to the queue first: one file per event, written whole and then renamed into place, in a `switchyard-queue` folder under the user's Claude config directory (`~/.claude/`). The script then sends the queue oldest first, deleting each file once the server has taken it. A sender claims a file by renaming it before sending, so two hooks running at once never send the same event twice. It stops at the first failure.
- **What happens to a failed send:**
  - Connection failure, timeout or 5xx: the event stays queued.
  - 401 or 403: the event is deleted, since it would never succeed. The next session start says why.
  - Any other 4xx: the event is deleted.
- **The queue is bounded:** events older than 7 days are deleted unsent, and beyond 1,000 files the oldest go first.
- **Activity events** (`tool_start`, `tool_end`, `line`) are sent once and dropped on any failure; they never touch the queue.
- **Opted out** (`SWITCHYARD=off` in the hook's environment): every hook exits 0 at once, sending and queuing nothing. SessionStart still prints its lines.
- **The script never prints the token**, and never writes it to the queue, a log or an error message.

### Start-up lines (SessionStart's output)
SessionStart prints `systemMessage` (shown to Finn in the CLI) and `additionalContext` (for the session), only when something is wrong. When everything works it prints nothing. Both carry the same note; `additionalContext` adds ` Tell the user this in one line at the start of your first reply, and use in-chat mode.`, because the desktop app never shows `systemMessage`, so there the session saying it is the only way Finn hears of it. The notes, terse:

| case | note |
|---|---|
| opted out | `Switchyard is off for this repo.` |
| no `server_url` or no `token` | `Switchyard is on but failed to start: this machine has no server URL or token set.` |
| unreachable (connection failure, timeout) | `Switchyard is on but failed to reach the server; events are queued.` |
| 401 | `Switchyard is on but failed to sign in: the server refused this machine's token.` |
| 403 | `Switchyard is on but failed to register this session: this machine's token can't write sessions.` |
| 5xx | `Switchyard is on but failed to register this session: server error (<status>).` |

If `uv` is missing, the hook command fails, and Claude Code shows its own hook error at start, which is visible too.

## The server

### Schema (migration 3)
- **projects** gains `identity` (text, unique where not null, through a unique index) and `created_by_token_id` → machine_tokens (nullable).
- **sessions** gains:
  - `state`: null, or one of `working`, `waiting`, `needs_permission`, `ended`, by CHECK.
  - `state_at`: the client time of the event that set the state.
  - `last_event_at`: the latest client time of any lasting event.
  - `present_at`: the latest `prompt` event's time.
  - `first_prompt`: set once, never overwritten.
  - `created_by_token_id` → machine_tokens (nullable).
- B's `machine`, `folder`, `surface` and `title` columns are filled by C.
- Nothing about activity or live text is stored.

### `POST /api/events`
One endpoint for every event, behind the existing gate (a bearer request, so the origin check doesn't apply). The body is read with `forms.read_json`'s 64 KB bound. 204 on success, also when an event is ignored on purpose (below). Invalid → 422 `{"error": "invalid request"}`, and nothing is written.

**Validation:**
- `event` must be one of the eleven names.
- `session_id` must be 1–100 characters of `[A-Za-z0-9-]`.
- `at` must be an ISO timestamp with a zone, kept in UTC to the millisecond (`…T12:00:00.123Z`, always three digits). A time more than 5 minutes ahead of the server's clock is clamped to now.
- Each text field is a string within its limit: label, title and prompt line 200; line 300; folder 1,024; identity 512; name 200; machine and surface 100.
- `command` that doesn't `fullmatch` the server's copy of the whitelist is **dropped, not stored and not echoed**. The event itself still succeeds. The server's list and the plugin's must be identical (a test checks it).

**Lasting events:**
1. Find the session by (`claude_code`, `session_id`). If there is none, find or create the project:
   - `project` null → no project.
   - Existing identity → reuse that project, whatever its name.
   - New identity → create it with the given name and `created_by_token_id` = the token.
   Then create the session with the registration fields and the creator token.
2. **Permissions** (`auth.allowed`, write):
   - Creating a project needs `allowed_anywhere(write)`.
   - Adding a session to an existing project needs write on that project (its id and creator).
   - Writing to an existing session needs write on its project, or for a project-less session, its creator.
   - A refusal is 403 `{"error": "forbidden"}`, with nothing written.
3. An existing session keeps its project, machine and folder. Later events update `surface` and `title` when sent.
4. **State**, applied only when the event's `at` ≥ `state_at` (events can arrive out of order after a queue flush):

   | event | state |
   |---|---|
   | `session_start` | `waiting` |
   | `prompt`, `wake` | `working` |
   | `stop` | `waiting` |
   | `notification`, type `permission_prompt` | `needs_permission` |
   | `notification`, other types | no change |
   | `session_end` | `ended` |
   | `permission` | `needs_permission` |
   | `interrupt` | `waiting` |

   A `tool_start` or `tool_end` on a session in `needs_permission` sets `working` (same `at` ≥ `state_at` rule): approving a prompt fires no hook, and the tool's own events are the first sign of it. From no other state, so a late tool event after a `stop` changes nothing. These are activity events and never queued: one lost while the server is down is corrected by the turn's `stop`.

5. `prompt` also sets `present_at` (if later than what's there) and, when `first_prompt` is null, `first_prompt` = `prompt_line`. `last_event_at` takes the latest time of any lasting event.
6. **Shelved and hidden projects:**
   - `session_start`, `prompt` and `wake` clear the project's `shelved_at` and `hidden_at`.
   - `stop`, `notification`, `session_end`, `permission` and `interrupt` don't, so an old session closing doesn't bring back a project Finn put away.
   - The project's hidden sessions stay hidden. A hidden session never comes back by itself.

**Activity events** (`tool_start`, `tool_end`, `line`):
- They need the same write permission on the session.
- For a session the server doesn't know they are **ignored** (204): they carry no registration fields and never create a session.
- They update an in-memory map, session id → current activity (`server/events.py`). It is never written to the database, a log or a backup, and is lost on restart:
  - `tool_start` sets `tool` = {name, label, command if kept, started_at}.
  - `tool_end` clears `tool`, if the names match.
  - `line` sets `line` = {text, at}.
- **The lasting events clear parts of it:**
  - `stop` sets `background` to its count and clears `tool`.
  - `interrupt` clears `tool`.
  - `prompt` and `wake` clear `line`.
  - `session_end` removes the session's entry.
- The single uvicorn worker (CLAUDE.md Hard rules) is what makes one in-memory map correct.

### Reads
B's `GET /api/projects/{id}` sessions and `GET /api/sessions/{id}` add `state`, `state_at`, `last_event_at`, `present_at`, `first_prompt` and `activity`. `activity` is the in-memory entry (`tool`, `line`, `background`) or null. Permissions are unchanged (`login-O.md`).

## Modules
- `plugin/hooks/event.py`: the hook script. Stdlib only, a PEP 723 header with no dependencies. **Sends nothing but the fields above; never prints or stores the token.**
- `server/events.py`: validating and applying events, the in-memory activity map, the whitelist copy. **Runs no SQL** (it calls `db.py`).
- `server/db.py`: migration 3 and the session and project queries. Still the only module that runs SQL.
- `server/app.py`: the route.
- `tools/seed_dev.py`: gives a few seeded sessions a state and a project identity.

## Verify's live round
- **On dev:** each machine's plugin is installed from its local checkout of the branch and pointed at the dev server with the dev secret. Open a session in the CLI and in the desktop app on fe-pro, and in the app on the G14 and the Mac. Each appears in `GET /api/projects/{id}` with the right machine, surface, project (the Switchyard checkouts on fe-pro and the G14 share one) and title. Its state follows prompt → `working` → `waiting`. A permission prompt shows as `needs_permission`. `activity` shows the running tool and live text. Stopping the dev server mid-session queues lasting events, which arrive on restart. An opted-out scratch repo sends nothing and shows its line. A wrong token shows its line.
- **Also on dev:** the `uv run` hook's own run time is measured once on each machine and written into the constraints doc. If one run takes longer than about 300 ms on any machine, stop and ask: `MessageDisplay` runs it once per line.
- **The desktop app's display of `systemMessage`** is checked (only the CLI's is measured), and written into the constraints doc.
- **`Interrupt` and `PermissionRequest` in the desktop app** (only the CLI's are measured): Escape on a permission prompt leaves the session `waiting`, and a prompt shows `needs_permission` at once.
- **After the merge and Finn's deploy:** Finn makes three machine tokens (*everything: write*), and each machine is switched to the GitHub marketplace and production.

## Tests
- **Nothing leaves the machine but the listed fields.** For a Bash call whose command holds a fake secret and doesn't match the whitelist, the serialized payload doesn't contain the secret or the command. A matching `run-reviewed -s /srv/fe-pro/review/x.sh` is sent as `command`. A Write's `content`, any `tool_response`, a notification's `message` and `last_assistant_message` never appear in a payload.
- **Labels per tool**: the path relative to `cwd`; the pattern; the host only (not the path or query of a WebFetch URL); the Bash description; no label for an MCP tool or WebSearch.
- **The server's whitelist copy equals the plugin's**, and the server drops a non-matching `command` while still accepting the event.
- **A `<task-notification>` prompt is a `wake`, not presence.** This replaces the plain rule that every `UserPromptSubmit` is presence: a `wake` leaves `present_at` unchanged and sets `working`.
- **Opted out:** no request is made and no queue file is written, for every event; SessionStart prints both lines.
- **Queue:** a lasting event is queued on connection failure and sent (then deleted) on the next successful run; an activity event is never queued; a 401 deletes the event instead of keeping it; two concurrent flushes send each event once; files past 7 days or past 1,000 go.
- **Project identity:** the scp and https forms of one remote give the same identity; no `origin` gives `local:<machine>:<path>`; outside git gives no project.
- **Title:** the last `custom-title` wins over an `ai-title`; a later entry wins over an earlier one; an unreadable transcript sends no title and the server keeps the old one.
- **Start-up lines:** each failure row of the table gives its own text, and success prints nothing.
- **hooks.json:** every event name is known to 2.1.337, and all but `Interrupt` to 2.1.318; every per-tool and `MessageDisplay` hook is `async: true`; SessionStart's timeout is at most 5 s.
- **Registration:** the first lasting event creates the session and its project with the creator token; a second machine's event with the same identity reuses the project; an activity event for an unknown session creates nothing.
- **Permissions:** a token with only the "own" area gets 403 on a project another token created, and nothing is written; *everything: write* succeeds; a token with no write anywhere can't create a project.
- **Order:** an older `stop` arriving after a newer `prompt` leaves `working`; `first_prompt` keeps the first line through later prompts.
- **Shelved and hidden:** `session_start` unshelves a shelved project and brings back a hidden one; `session_end` does neither; a hidden session stays hidden after new events.
- **Memory only:** after `tool_start` and `line`, no database table holds the label or the line text; `GET /api/sessions/{id}` shows them in `activity`; `tool_end` clears the tool; `session_end` clears the entry.
- **Validation:** an over-long field, an unknown event or a malformed `session_id` is 422 and writes nothing; a future `at` is clamped.
