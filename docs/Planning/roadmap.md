# Switchyard — Roadmap

**Status: planning, not a spec.** This is the standing, ordered plan of what gets built next. Each lettered step becomes its own `/flow plan` session and its own `docs/specs/<feature>.md`. Nothing here is implementation-ready as written.

**How this doc works.** It's append-only in spirit: finished steps stay, marked ✅ DONE and pointing at the spec that is authoritative for what actually shipped. New work is added as a new lettered step (continue the letters — they're labels, not an order; the order is the diagram below. Before giving one, check every branch's name too: a branch can hold a letter before this file shows it). Anything measured goes under *Verified facts* with the date it was measured, so a later session can trust it or re-measure it deliberately. Loose ideas that aren't commitments yet live in `feature_ideas.md` beside this file.

**Where the steps came from.** Steps A–N are the first draft from the planning chat (`origin-handoff.md` §9, 2026-11-30), with the design they build in the handoff's sections 4–6. A plan session reads the handoff sections its step names before designing.

**Sizing rule (Finn's):** a step must be big enough to warrant plan → implement → verify — if writing the spec would be more work than implementing it, it's too small; if it bundles disconnected features, it's too large.

---

## Spec index

What each spec in `docs/specs/` actually covers, and the code it's authoritative for. This table exists so "which spec introduced X?" is a lookup rather than a re-derivation.

**Every new spec gets a row here as it is written** (the Plan phase's second commit). Verify corrects the row if what shipped differs.

| spec | scope | primary code | step |
|---|---|---|---|

---

## Verified facts

Measurements a later session should trust rather than re-derive — each under a dated subsection. Don't trust a number that contradicts one of these without re-measuring it deliberately.

Step A's spike lands its answers here. Until then, what is known about Claude Code is documented, not measured: `docs/claude-code_constraints.md`.

---

## Order

```
A → B → C → D → E → F → G → H → I → J → K → L → M → N
```

**Nothing has landed yet.** <!-- Verify keeps this line current: "A, B and C have landed — …" -->

The list order is the build order. The reasons behind the less obvious placements:
- **G (chat bridge) comes early on purpose:** Finn can start using the MCP and accumulate real items before the UI steps.
- **H (timeline) comes before K (main list)** because past roadmaps can fill the timeline immediately, while the main list needs real tasks to test with.
- **J (answer delivery) comes right before K**, when there's finally something to deliver.
- **Until K lands, sessions run in in-chat mode** (`origin-handoff.md` §6): they ask in chat as today and, where the tools exist, register each task and mark it done themselves, so the server fills with real tasks long before the main list exists.

Whether this diagram is generated from v2 roadmap metadata or dropped (the timeline replaces it) is decided in step F's plan.

---

## A — Spike: verify Claude Code's unknowns

**Not specced — too small for a spec.** Plan says so up front and does it in one session (plan's existing small-step path).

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

## B — Server skeleton

**Not specced.** Own `/flow plan` session.

The data model (projects, sessions, tasks, actions, answers, tags), the API, SQLite, deployed on fe-pro as a stack (account, backups, health endpoint per docker-fe-pro). Minimal or no UI. Design: `origin-handoff.md` §4.1 (the model), §5 (one central server, the source of truth).

Already decided at setup (2026-11-30): Python 3.14.4, FastAPI 0.165.0 on uvicorn 0.55.0, one worker (single-process). Production port 45650 on `127.0.0.1`, health endpoint `/health` → 200 with no work done; dev port 45651. Account `switchyard` (2010), created by `deploy/bootstrap.md`. Nightly SQLite backup to `/var/backups/switchyard/` on fe-pro, no pull to the laptop. `deploy/` was written at setup with a provisional entry point (`server.app:app`) and database path (`/data/switchyard.db`); this step confirms or changes them. This step records the **Run** command in CLAUDE.md and registers it in `.claude/launch.json` (Finn said yes at setup).

## C — Plugin skeleton and session hooks

**Not specced.** Own `/flow plan` session.

The plugin package; session registration (machine, folder, surface; mapping sessions to projects); status from Stop/Notification/SessionEnd; presence from UserPromptSubmit; **async per-tool activity events** (the bubbles' data). Design: `origin-handoff.md` §5 (clients, where the bubble data comes from).

Already decided at setup (2026-11-30): Python scripts run by `uv` 0.13.10 with inline dependencies, `mcp` 2.3.0, `httpx` 0.29.0; a hook that only POSTs is an HTTP hook. Each machine (Mac, G14, fe-pro) needs `uv` installed once; none has it yet (checked 2026-11-30 on the G14 and fe-pro). The plugin's server URL is configured per machine (dev vs production).

## D — Task model

**Not specced.** Own `/flow plan` session.

MCP tools for tasks and actions, drafts, dependencies, summaries, continue-to, superseding; tag handling (standard + live extras, lifecycle); the offline queue; **Stop-hook enforcement** of the pause rule, with the escape hatch. Design: `origin-handoff.md` §4.1, §4.2, §6.

## E — Flow joins the plugin

**Not specced.** Own `/flow plan` session.

The flow skills move into the plugin and are rewritten for tasks: the task/action guidance (`origin-handoff.md` §4.1, as purpose plus guidance), in-chat mode and the failure rules (§6). Changes `FinnE145/Repo-setup` (see *Cross-cutting notes*).

## F — Roadmap format v2

**Not specced.** Own `/flow plan` session.

Per-step metadata (status, dependencies, alternative groups, estimates/actuals); a shared parser/validator; the PostToolUse hook and pre-commit hook; server ingestion from git (tolerant: invalid → flagged). Decide the Order diagram's fate: generate it from the metadata, or drop it since the timeline replaces it. Design: `origin-handoff.md` §5 (*Roadmap data comes from git*), §8.

## G — Chat bridge

**Not specced.** Own `/flow plan` session.

The public authenticated MCP (narrow scope), chats as timeline items with the "paste this chat's link" task, and the handoff skill for claude.ai (project-level and feature-level). Design: `origin-handoff.md` §4.7.

This is the step that makes part of Switchyard reachable from the internet, so real authentication is a prerequisite here, not a follow-up (the docker-fe-pro tripwire). Finn has done this once already: tasksmcp (`/srv/fe-pro/services/tasksmcp.md`) is public through a cloudflared tunnel behind Google sign-in limited to his address. Read it before designing this step.

## H — Timeline sidebar

**Not specced.** Own `/flow plan` session.

`origin-handoff.md` §4.3. The first step with UI: it introduces `web/` (Svelte 5.59.2, Vite 8.4.0, plain CSS), adds a Node build stage to `deploy/Dockerfile`, and needs Node on fe-pro (installed by `agent` in its own home).

## I — Project pages and the shelf

**Not specced.** Own `/flow plan` session.

`origin-handoff.md` §4.4's project page and shelf page.

## J — Answer delivery

**Not specced.** Own `/flow plan` session.

`await_response`, the rewake waiter, passing answers in on resume, headless resume where the spike allows. Design: `origin-handoff.md` §5 (*How answers get back to a session — three paths*).

## K — Main list and status bubbles

**Not specced.** Own `/flow plan` session.

Rows, the popup, the big action button, the action types, filter chips, ordering, the bubbles (their data exists since C/D). Design: `origin-handoff.md` §4.1 (action types), §4.4.

## L — Phone layout

**Not specced.** Own `/flow plan` session.

Answering on the phone; Remote Control links. Design: `origin-handoff.md` §4.4 (*Phone*).

## M — Desktop shell and terminals

**Not specced.** Own `/flow plan` session. Implemented in the laptop checkout (`desktop/`).

Tauri, the terminal page (`origin-handoff.md` §4.5), SSH targets, predefined directories, start-session handling. Decides how the macOS build is made (the Mac, or CI) and the Rust pty crate. Already decided: `@tauri-apps/cli` 2.13.0, `@xterm/xterm` 6.0.0.

## N — Command actions and the run-reviewed rewrite

**Not specced.** Own `/flow plan` session.

`origin-handoff.md` §4.6: declared effects, risk levels, the second-reader check, numbered expected results with PASS/FAIL, auto-resolving actions. Changes `run-reviewed` on fe-pro (see *Cross-cutting notes*).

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

**Changes this project makes outside its own repo** (`origin-handoff.md` §8):
- **The flow skill** (`FinnE145/Repo-setup`) merges into the Switchyard plugin (step E). Finn's install method changes from `git clone` into `~/.claude/skills/flow` to installing the plugin.
- **Roadmap format v2** in the flow templates, plus a validator shared by a PostToolUse hook, a pre-commit hook and the server (step F). `.git/hooks` isn't versioned, so the pre-commit hook lives in the repo (e.g. `.githooks/`) and `/flow setup` sets `core.hooksPath`. Existing repos migrate through `/flow update` once the format lands.
- **The Order diagram** in roadmaps is a hand-drawn copy of what the v2 metadata will hold. Generate it from the metadata, or drop it since the timeline replaces it. Open — ask in step F's plan.
- **run-reviewed** on fe-pro (`/srv/fe-pro/`): rewritten instructions and output format (step N).

**Scope and non-goals** (`origin-handoff.md` §2) bind every step: Claude sessions only (not Finn's own tasks); all sessions, not just flow repos; no pings or nudges; not a replacement for the Claude app; no auto-merge, auto-push or auto-deploy; never physically block Finn from acting on a blocked or draft task.
