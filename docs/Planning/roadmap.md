# Switchyard — Roadmap

**Status: planning, not a spec.** This is the standing, ordered plan of what gets built next. Each lettered step becomes its own `/flow plan` session and its own `docs/specs/<feature>.md`. Nothing here is implementation-ready as written.

**How this doc works.** It's append-only in spirit: finished steps stay, marked ✅ DONE and pointing at the spec that is authoritative for what actually shipped. New work is added as a new lettered step (continue the letters — they're labels, not an order; the order is the diagram below. Before giving one, check every branch's name too: a branch can hold a letter before this file shows it). Anything measured goes under *Verified facts* with the date it was measured, so a later session can trust it or re-measure it deliberately. Loose ideas that aren't commitments yet live in `feature_ideas.md` beside this file.

**Where the steps came from.** Steps A–N are the first draft from the planning chat (`origin-handoff.md` §9, 2026-11-30), with the design they build in `docs/design.md`. A plan session reads the design sections its step names before designing.

**Sizing rule (Finn's):** a step must be big enough to warrant plan → implement → verify — if writing the spec would be more work than implementing it, it's too small; if it bundles disconnected features, it's too large.

---

## Spec index

What each spec in `docs/specs/` actually covers, and the code it's authoritative for. This table exists so "which spec introduced X?" is a lookup rather than a re-derivation.

**Every new spec gets a row here as it is written** (the Plan phase's second commit). Verify corrects the row if what shipped differs.

| spec | scope | primary code | step |
|---|---|---|---|
| `server-skeleton-B.md` | the SQLite schema for the whole model and its migrations, the read-only API, the fail-closed auth gate, the dev sign-in, the first deploy | `server/app.py`, `server/db.py`, `server/auth.py`, `tools/seed_dev.py`, `deploy/` | B |
| `login-O.md` | the one account and sign-up, sign-in (password + TOTP, emailed code or recovery code; passkeys), the account pages and fresh check, recovery and the reset command, machine tokens and the permission check (B's read routes included), the test notes, mail through SMTP2GO, bounded request bodies, the deploy that turned production's sign-in on | `server/auth.py`, `server/account.py`, `server/signup.py`, `server/mail.py`, `server/pages.py`, `server/reset.py`, `server/forms.py`, `server/static/`, the account half of `server/app.py` and `server/db.py` | O |
| `plugin-skeleton-C.md` | the plugin (one stdlib hook script run by `uv`, the marketplace, the token option, the queue, the opt-out), project identity, `POST /api/events`, session state and presence, in-memory activity and live text | `plugin/`, `.claude-plugin/marketplace.json`, `server/events.py`, the session half of `server/db.py` | C |

---

## Verified facts

Measurements a later session should trust rather than re-derive — each under a dated subsection. Don't trust a number that contradicts one of these without re-measuring it deliberately.

### 2026-12-01 — Claude Code, step A's spike

Measured on fe-pro (CLI 2.1.318; the app's SSH engine 2.1.330) and the G14's desktop app. The detail, and what is still only documented, is in `docs/claude-code_constraints.md` (*Measured*).
1. **asyncRewake:** wakes an idle session in the CLI and in an app session. Its timeout is enforced (a killed hook wakes nothing); settings take any positive value, no maximum. Longest measured: 30 minutes. A rewake arrives as a `UserPromptSubmit` whose prompt is a `<task-notification>`.
2. **Headless resume** (`claude -p --resume <id>`) of an open session works but forks it: the headless turn lands in the same transcript as a second branch, the open session never sees it, and the app shows it only after an app restart.
3. **Opening the app from outside:** `claude://code/new?ssh_host=…&ssh_folder=…&q=…` opens the new-session page with host, folder and prompt filled in (not sent). Nothing opens an existing session or starts a local one.
4. **PermissionRequest:** runs alongside the local dialog; whichever answers first wins. The dialog stays visible.
5. **Mod pane fetch:** works. `$.http.fetch` runs where the engine runs (fe-pro for an SSH session, the laptop for a local one), and both reached fe-pro's tailnet address.
6. **Remote Control** works with a CLI-started session (`claude --remote-control <name>`).
7. **Stop** input carries `stop_hook_active` (true on the stop after a block), plus `background_tasks`.
8. **MessageDisplay** streams the reply's text live, one line per call. Text only.
9. **Background command completion** arrives as a `UserPromptSubmit` carrying a `<task-notification>`; no event of its own.

Step A took 55 minutes of wall time, 2026-12-01 03:21–04:16 UTC, about 15 of them Finn's (the desktop-app, G14 and phone round).

### 2026-12-01 — step B's first deploy

1. **The whole first deploy is one `run-reviewed` script and takes about 20 seconds** (22:24:08–22:24:26 UTC): account, clone, units, Caddy block, `stackctl`, an image build from a cold `python:3.14.4-slim` pull (about 13 s), start, checks and a backup. The first Let's Encrypt certificate for a new `*.fmje.dev` name was ready inside that window.
2. **The suite takes about half a second** (71 tests). A 94-mutant run of `tools/mutate.py` with `-j 4` took 10 seconds.

---

## Order

```
A → B → O → C → D → E → F → G → H → I → J → K → L → M → N
```

**A, B, O and C have landed** (the Claude Code spike; the server skeleton; login and machine tokens, deployed 2026-12-02; the plugin and session hooks, merged 2026-12-08: sessions on the G14, the Mac and fe-pro register themselves and keep their state current). <!-- Verify keeps this line current: "A, B and C have landed — …" -->

The list order is the build order. The reasons behind the less obvious placements:
- **O (login) comes right after B:** production refuses everything but `/health` until it lands, and C's plugin needs O's machine tokens.
- **G (chat bridge) comes early on purpose:** Finn can start using the MCP and accumulate real items before the UI steps.
- **H (timeline) comes before K (main list)** because past roadmaps can fill the timeline immediately, while the main list needs real tasks to test with.
- **J (answer delivery) comes right before K**, when there's finally something to deliver.
- **Until K lands, sessions run in in-chat mode** (`docs/design.md` §5): they ask in chat as today and, where the tools exist, register each task and mark it done themselves, so the server fills with real tasks long before the main list exists.

Whether this diagram is generated from v2 roadmap metadata or dropped (the timeline replaces it) is decided in step F's plan.

---

## A — Spike: verify Claude Code's unknowns ✅ DONE

**Not specced — too small for a spec.** Done in one session (2026-12-01). The answers are under *Verified facts* (2026-12-01) and in `docs/claude-code_constraints.md` (*Measured*), which are authoritative for it. Estimate 1.5–2 h wall, about 30 min of Finn's; actual 55 min wall, about 15 min of Finn's.

A short, time-boxed experiment whose output is answers, not shippable code. Findings go to *Verified facts* above with dates, and correct `docs/claude-code_constraints.md`. Questions:
1. The maximum `timeout` for an `asyncRewake` hook; whether rewake works in desktop-app sessions as well as the CLI.
2. Whether a desktop-app session can be resumed headlessly from outside the app, and whether the result shows in the app afterwards.
3. Whether anything outside the app can open or start a desktop-app session (URL scheme or deep link).
4. Whether a waiting PermissionRequest hook blocks the local dialog or runs alongside it.
5. Whether a mod pane in the desktop app can fetch from fe-pro.
6. Whether Remote Control works with CLI-started sessions.
7. Whether the Stop hook input carries a flag for "a stop hook is already blocking".
8. What a `MessageDisplay` hook actually provides (live text for the bubbles?).
9. Whether a background command's completion can be detected from hooks.

## B — Server skeleton ✅ DONE

**Specced → `docs/specs/server-skeleton-B.md`.** That spec is authoritative; the summary below is the shape, not the detail.
**Time:** estimated 1.5 h implement, 1.5 h verify with 30–40 min of Finn's; took plan 6 h 10 min wall (15:32–21:42 UTC, most of it waiting on answers), implement 18 min (21:42–22:00), verify with the first deploy about 30 min (22:00–22:30); Finn's hands-on time in verify a few minutes (two batches of answers, the DNS record, one `run-reviewed` command), not timed.

The data model (projects, sessions, tasks, actions, answers, tags), the API, SQLite, deployed on fe-pro as a stack (account, backups, health endpoint per docker-fe-pro). Minimal or no UI. Design: `docs/design.md` §3.1 (the model), §4 (one central server, the source of truth).

Already decided at setup (2026-11-30): Python 3.14.4, FastAPI 0.165.0 on uvicorn 0.55.0, one worker (single-process). Production port 45650 on `127.0.0.1`, health endpoint `/health` → 200 with no work done; dev port 45651. Account `switchyard` (2010), created by the bootstrap script `deploy/bootstrap.md` describes. Nightly SQLite backup to `/var/backups/switchyard/` on fe-pro, no pull to the laptop. `deploy/` was written at setup with a provisional entry point (`server.app:app`) and database path (`/data/switchyard.db`); B confirmed both. This step records the **Run** command in CLAUDE.md and registers it in `.claude/launch.json` (Finn said yes at setup).

## O — Login and machine tokens ✅ DONE

**Specced → `docs/specs/login-O.md`** (2026-12-02). That spec is authoritative; the summary below is the shape, not the detail.
**Time:** estimated 1 h implement (5 min of Finn's) and 1.5 h verify with the deploy (30–45 min of Finn's); took implement 1 h 19 min (spec commit 21:01 to last implement commit 22:20 UTC), verify with the deploy about 2 h wall (22:38 UTC to the last production check at 00:35, including a pause for a usage limit; merged 23:12, deployed 23:44). Finn's hands-on time in verify about 20 min: two batches of answers, one `run-reviewed` script and `deploy.sh`, about 5 min setting up the account (TOTP, two passkeys, recovery codes) and about 5 min for the browser round. Verify fixed three gaps (tokens read every project through B's routes; two failures that weren't shown) and 25 tests that could not fail; see the spec's departures. Split out of B (Finn, 2026-12-01): B's gate fails closed, so production serves nothing but `/health` until this lands.

Finn's sign-in to the board, machine tokens for the plugin, and the test write endpoint for checking auth (Finn asked for it in B; it moved here with the principals that can write). Finn wants a full login on purpose, to try out 2FA codes, sending email and passwords before using them elsewhere.

Already decided (Finn, 2026-12-01):
- **Sign-in:** email + password with a second factor (an emailed code, or a TOTP code); the emailed code can be turned off once TOTP is set up. **Passkey** as a second, preferred way in. Passkeys need HTTPS, so they work on `switchyard.fmje.dev`, not on the plain-HTTP dev server.
- **Email** is sent from `fmje.dev`, the domain Finn keeps for his projects' mail.
- **A website sign-in lasts a week**, extended each time it's used.
- **Machine tokens** are made and revoked from a page, and that page sits behind a fresh second-factor check even when already signed in. Stored hashed, shown once.
- **Per-token permissions:** three areas (everything; chosen projects; only what this token created), each none, read or write; a token gets the union. **No token can ever answer a task**, whatever its settings: only Finn's own sign-in can (CLAUDE.md, Hard rules).
- B's dev sign-in stays the dev server's; O adds the real principals (`finn`, `machine`) to B's one resolving function (`docs/specs/server-skeleton-B.md`).

To ask in O's plan (all answered in the spec, 2026-12-02):
- **How the mail is sent.** `fmje.dev` is hosted on Finn's iCloud for now. iCloud's SMTP needs an app-specific password, which opens his whole mailbox (personal and work), and it would sit in the env file of a service that goes public in step G. A send-only provider whose key can only send from `fmje.dev`, or moving `fmje.dev` to a mailbox of its own, limits that. (Raised 2026-12-01, not decided.)
- **Recovery** once the emailed code is off and the authenticator is lost: recovery codes, or a reset command Finn runs on fe-pro (needs root on the box anyway).
- **Whether machine tokens expire**, or live until revoked (with last-used shown).
- Libraries and their versions (password hashing, TOTP, WebAuthn), and how the sign-in pages look before step H's UI exists.

## C — Plugin skeleton and session hooks ✅ DONE

**Specced → `docs/specs/plugin-skeleton-C.md`** (2026-12-06). That spec is authoritative; it records where planning and verify departed from what's below (every hook is a command hook, not an HTTP hook; two more hooks, `PermissionRequest` and `Interrupt`; event times to the millisecond; the session passes the start-up note on, since the desktop app never shows it).
**Time:** estimated 1–1.5 h implement (5 min of Finn's) and 2 h verify with the deploy and three installs (40–50 min of Finn's); took plan 31 min (21:45–22:16 UTC, 2026-12-06), implement 58 min (22:16–23:14), verify about 2 h on the first evening (23:14–01:11: mutation, the fixes, the CLI measurements) plus 40 min for the live round on 2026-12-08 (15:49–16:30, merged at its end). Finn's hands-on time in verify: a few batches of answers, then about 40 min for the round (installing `uv`, the Claude Code CLI on the Mac and the plugin on the G14 and the Mac, and the desktop-app checks). The production deploy and the three machine tokens came after the merge and aren't counted.

The plugin package; session registration (machine, folder, surface; mapping sessions to projects); status from Stop/Notification/SessionEnd; presence from UserPromptSubmit; **async per-tool activity events** (the bubbles' data). Design: `docs/design.md` §4 (clients, where the bubble data comes from).

**From step A (2026-12-01):** a rewake and a finished background command both arrive as `UserPromptSubmit` with a `<task-notification>` prompt, so presence must ignore those. `SubagentStop` fires after most turns for Claude Code's own helpers (`agent_type: ""`). `MessageDisplay` gives live text, line by line (`docs/design.md` §4 calls it unverified), and background-command completion is detectable from that `UserPromptSubmit` (§4 says unknown). An unknown event name in hooks config shows a warning at interactive start, so use only events the oldest Claude Code in use knows.

**From step B (2026-12-01):** every request needs a principal; the plugin authenticates with an O machine token (on dev, the dev secret as a bearer). Project identity and session-to-project mapping are C's: B's `projects` row is only an id and a name, and `sessions.project_id` is nullable. HTTP hooks can send headers from environment variables (documented, not measured: check before relying on it).

Already decided at setup (2026-11-30): Python scripts run by `uv` 0.13.10 with inline dependencies, `mcp` 2.3.0, `httpx` 0.29.0; a hook that only POSTs is an HTTP hook. Each machine (Mac, G14, fe-pro) needs `uv` installed once; none has it yet (checked 2026-11-30 on the G14 and fe-pro). The plugin's server URL is configured per machine (dev vs production).

## D — Task model

**Not specced.** Own `/flow plan` session.

MCP tools for tasks and actions, drafts, dependencies, summaries, continue-to, superseding; tag handling (standard + live extras, lifecycle); the offline queue; **Stop-hook enforcement** of the pause rule, with the escape hatch. Design: `docs/design.md` §3.1, §3.2, §5.

**From step B (2026-12-01), Finn's deletion rule** (replaces `docs/design.md` §3.1's "superseded, not deleted" for these): draft and unstarted tasks may be edited in place or truly deleted; started or completed ones are only superseded or hidden. Deleting a task something depends on or continues to is a hard database error (B's schema), so the agent removes the dependency first. D defines "started" exactly; B's schema floor is that a task with an answer can't be deleted. Sessions and projects are only ever hidden (projects also shelved).

**From step A (2026-12-01):** `stop_hook_active` exists and is true on the stop right after a block, so the enforcement can tell a second refusal from a first; Claude Code ends the turn anyway after eight consecutive blocks (documented).

## E — Flow joins the plugin

**Not specced.** Own `/flow plan` session.

The flow skills move into the plugin and are rewritten for tasks: the task/action guidance (`docs/design.md` §3.1, as purpose plus guidance), in-chat mode and the failure rules (§5). Changes `FinnE145/Repo-setup` (see *Cross-cutting notes*).

## F — Roadmap format v2

**Not specced.** Own `/flow plan` session.

Per-step metadata (status, dependencies, alternative groups, estimates/actuals); a shared parser/validator; the PostToolUse hook and pre-commit hook; server ingestion from git (tolerant: invalid → flagged). Decide the Order diagram's fate: generate it from the metadata, or drop it since the timeline replaces it. Design: `docs/design.md` §4 (*Roadmap data comes from git*); *Cross-cutting notes* below.

## G — Chat bridge

**Not specced.** Own `/flow plan` session.

The public authenticated MCP (narrow scope), chats as timeline items with the "paste this chat's link" task, and the handoff skill for claude.ai (project-level and feature-level). Design: `docs/design.md` §3.7.

This is the step that makes part of Switchyard reachable from the internet, so real authentication is a prerequisite here, not a follow-up (the docker-fe-pro tripwire). Finn has done this once already: tasksmcp (`/srv/fe-pro/services/tasksmcp.md`) is public through a cloudflared tunnel behind Google sign-in limited to his address. Read it before designing this step.

## H — Timeline sidebar

**Not specced.** Own `/flow plan` session.

`docs/design.md` §3.3. The first step with UI: it introduces `web/` (Svelte 5.59.2, Vite 8.4.0, plain CSS), adds a Node build stage to `deploy/Dockerfile`, and needs Node on fe-pro (installed by `agent` in its own home).

## I — Project pages and the shelf

**Not specced.** Own `/flow plan` session.

`docs/design.md` §3.4's project page and shelf page.

## J — Answer delivery

**Not specced.** Own `/flow plan` session.

**From step B (2026-12-01):** the answer path is authenticated through O, and only Finn's own sign-in may answer. Answer attachments (photos, screenshots) were left to this step: in the database or as files, given that the nightly backup copies only the database.

`await_response`, the rewake waiter, passing answers in on resume, headless resume where the spike allows. Design: `docs/design.md` §4 (*How answers get back to a session — three paths*).

**From step A (2026-12-01), correcting §4:** the rewake waiter works in app sessions too, and its timeout has no maximum in settings (30 minutes measured), so re-arming is a choice, not a necessity. The waiter runs on `UserPromptSubmit`-shaped wakes and must not re-arm itself from its own wake. **Headless resume of a session whose process is alive forks it** (the open session never sees the headless turn; the app shows it only after a restart), so the server may resume headlessly only when the process is gone, and whether a resume then continues from the newest branch is not yet measured. The app-session process on fe-pro outlived quitting the app, so "desktop sessions only while the app is open" doesn't hold for SSH sessions. A `PermissionRequest` hook runs alongside the dialog without hiding it, whichever answers first wins (§4 guessed it would hide it).

## K — Main list and status bubbles

**Not specced.** Own `/flow plan` session.

Rows, the popup, the big action button, the action types, filter chips, ordering, the bubbles (their data exists since C/D). Design: `docs/design.md` §3.1 (action types), §3.4.

**From step A (2026-12-01):** the bubbles can show live assistant text from `MessageDisplay` (one line per call) and know when a background command finishes (C's notes).

## L — Phone layout

**Not specced.** Own `/flow plan` session.

Answering on the phone; Remote Control links. Design: `docs/design.md` §3.4 (*Phone*).

**From step A (2026-12-01):** Remote Control works for CLI-started sessions too (`claude --remote-control <name>` prints the `claude.ai/code/session_…` link).

## M — Desktop shell and terminals

**Not specced.** Own `/flow plan` session. Implemented in the laptop checkout (`desktop/`).

Tauri, the terminal page (`docs/design.md` §3.5), SSH targets, predefined directories, start-session handling. Decides how the macOS build is made (the Mac, or CI) and the Rust pty crate. Already decided: `@tauri-apps/cli` 2.13.0, `@xterm/xterm` 6.0.0.

**From step A (2026-12-01):** start-session handling can open the app's new-session page for an SSH session with `claude://code/new?ssh_host=…&ssh_folder=…&q=…` (folder and prompt filled in, Finn presses send), better than `docs/design.md` §4's "copy the prompt and open the app". No link opens an existing session or starts a local one.

## N — Command actions and the run-reviewed rewrite

**Not specced.** Own `/flow plan` session.

`docs/design.md` §3.6: declared effects, risk levels, the second-reader check, numbered expected results with PASS/FAIL, auto-resolving actions. Changes `run-reviewed` on fe-pro (see *Cross-cutting notes*).

<!--
Step section shape. Copy for each new step; the letter is a label, not an order.

## X — Short title

**Not specced.** Own `/flow plan` session.

What it is and why, the decisions already made, anything measured (dated), and the traps already known.

When it lands, Verify rewrites the header and first line as:

## X — Short title ✅ DONE

**Specced → `docs/specs/<feature>-X.md`.** That spec is authoritative; the summary below is the shape, not the detail.
**Time:** estimated <implement / verify>; took <plan / implement / verify, from commit times>, <Finn's hands-on time>.
-->

---

## Cross-cutting notes

Things true across many steps that don't belong to any one of them.

**Changes this project makes outside its own repo** (from the planning chat):
- **The flow skill** (`FinnE145/Repo-setup`) merges into the Switchyard plugin (step E). Finn's install method changes from `git clone` into `~/.claude/skills/flow` to installing the plugin.
- **Roadmap format v2** in the flow templates, plus a validator shared by a PostToolUse hook, a pre-commit hook and the server (step F). `.git/hooks` isn't versioned, so the pre-commit hook lives in the repo (e.g. `.githooks/`) and `/flow setup` sets `core.hooksPath`. Existing repos migrate through `/flow update` once the format lands.
- **The Order diagram** in roadmaps is a hand-drawn copy of what the v2 metadata will hold. Generate it from the metadata, or drop it since the timeline replaces it. Open — ask in step F's plan.
- **run-reviewed** on fe-pro (`/srv/fe-pro/`): rewritten instructions and output format (step N).

**Scope and non-goals** (`docs/design.md` §1) bind every step: Claude sessions only (not Finn's own tasks); all sessions, not just flow repos; no pings or nudges; not a replacement for the Claude app; no auto-merge, auto-push or auto-deploy; never physically block Finn from acting on a blocked or draft task.
