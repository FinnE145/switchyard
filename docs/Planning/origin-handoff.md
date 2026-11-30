# Switchyard — project handoff for `/flow setup`

**What this is.** The output of a planning chat (claude.ai, 26–30 Nov 2026) that took Switchyard from "my coding sessions waste my time" through problems → solutions → features → architecture → a first roadmap. It is written for the `/flow setup` session that creates the repo, and it tries to answer as much of setup's question batch as the chat settled (section 1). Everything after section 1 is source material: setup should land each part in the repo (CLAUDE.md, roadmap, feature ideas, a reference doc) and show Finn where each item went.

**Suggested home for this file in the repo:** `docs/Planning/origin-handoff.md`, kept whole as the record of why things are the way they are. The roadmap steps in section 9 should be copied into `docs/Planning/roadmap.md` as lettered sections, not just pointed at.

**Origin chat:** https://claude.ai/chat/291fb9c5-85b0-45e2-ae04-cfe2b5dca826

**Words used here.** *Task* is something a session needs from Finn; an *action* is one step inside a task. *Ask* was the chat's earlier word for task. *Session* is a Claude Code session (or a registered claude.ai chat). *Step* is a lettered roadmap step. *The board* is Switchyard's web UI. *In-chat mode* is defined in section 6.

---

## 1. Answers to `/flow setup`'s question batch

1. **Full or lite?** Full. It's a multi-month project with a roadmap already drafted (section 9).
2. **Name and purpose.** **Switchyard** — an orchestration dashboard for all of Finn's Claude Code sessions across projects and machines. Overview: Claude Code sessions work on their own and record what they need from Finn as structured tasks; Switchyard collects those tasks from every session into one queue Finn clears in bursts, shows each project's roadmap as a timeline, and lets him act on a task (answer, approve, run a command, start the next session) without hunting for the session. It sits beside the Claude app and points into it; it does not replace it.
3. **Solo or shared?** Solo.
4. **Stack.** Partly decided, the rest open — setup must ask, with exact versions:
   - Decided: **SQLite** for storage. **Tauri** for the desktop shell (Finn: "I don't want it hogging all my RAM"). xterm.js in the page plus a Rust pty crate (ConPTY on Windows) for terminals. The server deploys to fe-pro as a Docker stack.
   - Open: the server's language and framework (Finn's other services are Python/Flask; nothing forces that), the language of the plugin's MCP server and hooks (the MCP SDK exists for Python and TypeScript), and the web UI framework.
5. **OS.** All three: macOS (the Mac), Windows (the G14), Linux (fe-pro). The plugin runs on all three; the server runs on fe-pro; the desktop shell is built for macOS and Windows. **Open:** where the checkout(s) live — e.g. one checkout on fe-pro for the server plus one on a laptop for Tauri builds (`two-checkouts`), or something else. Ask.
6. **UI?** Yes, and **looks matter** — Finn designed the timeline down to its animations (section 4). Setup should still ask for any design direction or framework; none was chosen. Finn has deuteranomaly; the frontend module's red/green rule applies, and the timeline's colour scheme (section 4.3) was chosen with that in mind.
7. **Anything it must never corrupt; external APIs with hard limits?**
   - Nothing hand-made lives in Switchyard's own database the way Symr's does. But it **steers sessions that hold agent permissions** and **puts commands in front of a root-equivalent terminal**, so its hard rules are security rules (section 7), which KISS already exempts.
   - External "API" with hard limits: **Claude Code itself** (hook timeouts, research-preview features, what the desktop app does and doesn't expose). Suggest the `protected-data` module's constraints-doc part only: `docs/claude-code_constraints.md`, seeded from section 10.
8. **Dev server.** Unknown until the stack is chosen. Note for setup: hooks on every machine POST to the server, so the dev server's port and URL will be configured into the plugin — ask whether the dev port should be fixed.
9. **Tests.** None yet.
10. **Deploy.** Docker on fe-pro → `fe-pro` + `docker-fe-pro` modules. Answers for docker-fe-pro's questions where the chat settled them:
    - **Service name:** `switchyard` (→ `/srv/stacks/switchyard/`, `switchyard.fmje.dev` on the tailnet).
    - **Account:** SERVER.md's rule says to propose a new account when a service is reachable from the internet. Step G exposes a public, authenticated MCP endpoint for claude.ai, so **propose a dedicated account**; Finn decides.
    - **SQLite worth backing up:** yes (task, answer and session history).
    - **Single-process:** yes — the server holds long-polls for waiting sessions and live-update connections for the UI. Say so in the Codebase Map.
    - **Container port, health endpoint:** open.
    - **Exposure:** the UI and API stay tailnet-only. Only the claude.ai MCP endpoint goes public, with real auth, in step G (the docker-fe-pro tripwire applies: auth is a prerequisite, not a follow-up). Finn has done this once already, for his Google Tasks MCP.
11. **Always true** — see section 7. Put those in CLAUDE.md.

**Modules to propose (Finn confirms):** `frontend` (looks matter), `dev-server`, `fe-pro`, `docker-fe-pro`, `laptop` (the shell is built and run on the G14), `protected-data` (constraints doc only), plus `python` if the server is Python, and `two-checkouts` depending on question 5.

---

## 2. The problem

Finn's flow (Plan → Implement → Verify) works, but the time around it doesn't. A verify round goes: he sends a change, implementation takes ~5 min, then the suite and mutation runs take ~20 min. Meanwhile he drifts (a show, Instagram, chores) and comes back an hour later to a prompt "from 30 minutes ago". His own estimate: about 10% him, 10% Claude, 30% suite, 50% idle. He's bad at task switching — "I just have too much mental momentum and am not present enough to reliably switch tasks back and forth" — so either he doesn't leave and the wait is wasted, or he leaves and is gone 1–2 hours instead of 30 minutes. Notifications don't fix it: he already gets them and misses them (busy in another window, away from screens, or too absorbed to notice).

The model Finn chose: **work proceeds on its own and batches what it needs from him; when he sits down, he clears several projects' tasks back to back.** Five projects make a little progress across three sittings, instead of one project dragging through one long evening. A verify spanning two days is fine.

### Problem list (as agreed)
**A. Noticing and coming back**
- A1. Sessions finish or stop while he's away; he only gets phone notifications for the question tool.
- A2. Coming back to a stale prompt means rebuilding context: which commands, what to look at, what it's waiting for.
- A3. No idea how long until he's needed next, so he can't plan the gap.
- A4. Each project holds him in a one-project loop. (Reframed from "comes back too late".)
- A5. Getting back into a session after hours or days costs him a lot.

**B. Process friction**
- B1. Verify doesn't know what implement already tested; live testing happens in either phase.
- B2. Every requested change in verify reruns the full suite and mutation (~20 min).
- B3. His hands-on checks are interleaved with long autonomous runs, so one feature has many waits on him.
- B4. Privileged commands: find the session, copy the command, open a terminal, SSH in, paste.

**C. Things falling through the cracks**
- C1. A verify put off until forgotten. C2. A verify half done. C3. Deployed, changes requested, never redeployed. C4. A branch finished but never pushed or merged. C5. Unfinished roadmap steps across about a dozen projects, with no single view. C6. Several features open in one repo that he switches between.

**D. Finding and acting**
- D1. The desktop app's sidebar is crowded (some projects have hundreds of sessions). D2. Any action, even "yep commit", means finding and opening the session. D3. Repo-less sessions (e.g. a standing "my computer" debugging session) need tracking too.

**E. Planning visibility**
- E1. No per-project timeline (done, waiting, next, branches of what could come next). E2. Unexplored ideas with no estimates. E3. Hard to choose what to do given time, place and attention.

**F. Chat ↔ Claude Code**
- F1. Moving a brain dump from a claude.ai chat into Claude Code by hand. F2. Hunting for the original chat later.

**Requirements**
- R1. Finn keeps every decision; nothing pushes, merges or deploys on its own unless he set that up.
- R2. Hands-on or hands-off per session or feature, without rewriting the skills.
- R3. The system comes to him (works even when he doesn't remember to check).
- R4. Works across the Mac, the G14 and fe-pro; work sometimes involves his desk dashboard and phone shortcuts.
- R5. Work goes ahead without him and saves up what it needs; he clears several projects in a burst.

### Scope and non-goals
- **Claude sessions only.** Finn's own tasks (homework, chores, Google Tasks) are out. His rule of thumb: an all-in-one productivity hub takes longer to build than it saves.
- **All sessions**, not just flow repos: lite repos, one-off sessions, repo-less standing sessions.
- **No pings or nudges.** No new notifications at all, by design.
- **Not a replacement for the Claude app**, not a transcript viewer or chat client.
- **No auto-merge, auto-push or auto-deploy.**
- **Never physically block Finn** from acting on a blocked or draft task — warn at most. He may disagree with an LLM-declared dependency ("test X before building Y") and do Y anyway.
- Quota (Pro plan) was considered: parallel work makes usage burstier, but Finn judged it no worse than today and not fixable here.
- Claude Duet (Finn is on the waitlist) isn't relied on: its research preview is US-only, and it targets email/calendar-style connectors, not local coding sessions.

---

## 3. Solutions (problem → solution)

- **S1. Self-contained tasks** (A2, A5, D2): each task can be read cold: what's needed and why, what changed since he last looked, where he must be, minutes, the exact action.
- **S2. Batch before asking** (B3, R5): a session does everything it can first, then registers its tasks together and parks; anything not blocked keeps running.
- **S3. Explicit state with estimates** (A3, C1, C2): every unit of work is working (ETA) / waiting on Finn (tasks, minutes, place) / parked (why) / done.
- **S4. A record of what's been proven** (B1, B2): what was checked at which commit; reruns only what changed; one full suite + mutation at the end. *(A flow-skill improvement; see feature ideas.)*
- **S5. Deploy state** (C3): deployed vs merged vs requested; unaddressed change requests mean not done.
- **S6. Unfinished-work sweep** (C1, C2, C4, C5): everything not done stays visible with its age.
- **S7. One place for all sessions** (D1, D3), grouped by project and state; standing sessions pinned and named.
- **S8. Act without opening the session** (D2, B4): answer, approve, run commands from the board.
- **S9. Timeline per project from the roadmap** (E1).
- **S10. "What can I do now"** (E3): filter by time and place.
- **S11. Ideas visible** (E2), with sizes.
- **S12. Chat handoff, linked both ways** (F1, F2).
- **S13. Several features per repo** (C6): each tracked on its own. Linear history stays: a feature that finds `main` moved rebases at finish-up and reruns the suite gate before the ff-merge.

---

## 4. The design

### 4.1 Tasks and actions (the core model)
- A **session** has zero or more **tasks**; a task has an ordered list of **actions**.
- Task fields include: name, description, scope, estimate (**hands-on minutes** and **background minutes** = how long Claude and its tooling keep working on their own after Finn acts), place, conditions, dependencies on other tasks, draft flag, actions, an optional **continue-to** task, links.
- **Drafts.** A session may write later tasks as drafts (they can skip required fields), e.g. a verify session that knows it will need "initial questions", "live checks" and "deploy" but can only fully define the first.
- **Rule before pausing** (ending its turn, or waiting on Finn): the earliest task must be fully defined and must not depend on a draft — or there are no pending tasks and everything is marked done. Enforced mechanically by the Stop hook (step D), with an escape hatch.
- **Task or action?** Split by what happens *between* steps, not by time alone:
  - Separate actions in one task when nothing happens between them beyond a quick look or filling in a value Finn just gave. Guidance: gaps where Claude works without Finn ≲ 45 s; gaps that are just a command running ≲ 2 min.
  - Separate tasks when Claude must do real work in between (edit code, rerun suites, reason over output), or a step runs long enough that Finn would walk away.
  - The limits apply only to gaps without Finn. A part he's involved in (watching a long command, a multi-minute check) can be any length.
  - A run of one-item check actions with Claude switching the dev server between them is one task.
- **Live-updating actions are allowed.** A session can register one check, see the answer, add the next ("keep going until it fails"). But it **plans the task's full scope and estimate from the start**. If the actions outgrow the estimate while scope stays the same, it revises the task; a minor scope change is also a revision; a **major scope addition becomes a new task**, even if it would fit the gap limits.
- **Scopes narrow by phase.** Implement creates a task scoped "verify"; verify creates tasks like initial questions, approving fixes, live checks, deploy; live checks may split per device. The skill should explain the purpose (Claude works while Finn's away; what it needs is batched) and give these numbers as guidance, not rigid rules, so models don't misuse the system.
- **Superseded, not deleted.** Scrapped or revised tasks and actions stay in the record, marked superseded, visible in the session's popup history ("2 superseded"), never on the timeline.
- **Dependencies only warn.** Finn can act on a blocked or draft task anyway.

**Action types**
- **command** — machine, user, directory, the command; a high-level blurb (what it does and why, e.g. "clones the repo to its deploy location, starts the container on a tailnet-only port", never line-by-line) with numbered expected results, declared effects and a risk level (section 4.6).
- **question** — multiple choice and/or free text.
- **gate** — "go ahead", with an alternative action if Finn wants to cancel.
- **check** — a "you should see" list; Finn marks each item pass/fail with an optional note.
- **open** — needs the session itself: a long read, pictures, or anything that isn't a clean question.
- **start session** — e.g. the end of plan: start `/flow implement R` (fallback: copy the prompt and open the app).
- **open chat** — for registered claude.ai chats.
- Every response can carry **attachments** (a photo of a device, a screenshot); every action can carry **links** (preview URL, spec, page).
- **Continue to** is a task field, not an action: once the real actions are done, the big button becomes "Continue to: <next task>". It never blocks completion. Use it only when nothing major happens between the tasks, so Finn would naturally carry on; never when he'd be left waiting or could have done something else in between.
- There is **always** a separate "open session" link.
- Getting a command's output back is **the agent's job**: run-reviewed logs, a simple "I ran them" confirmation, or checking success independently. Finn's existing rule: agents never make him copy output back.

### 4.2 Tags
- **Time** is numbers, not tags: hands-on minutes and background minutes.
- **Place** is an open list: a standard list (curated by Finn in settings) plus live extras. The LLM sees both, matches an existing one when it fits, and may add a new one (e.g. "makerspace") when nothing does.
- **Conditions** are **exception-only**: unusual conditions a task needs (e.g. "bluetooth disconnected" for testing a reconnect service). Tasks assume everything normally available at their place is available; the LLM never lists routine requirements (network, server up, …). When Finn's Bluetooth drops, he sees the "bluetooth disconnected" chip and clicks it.
- **Lifecycle:** the LLM always gets the standard list plus current extras; it decides to reuse or create (1–2 words, a maximum length). An extra tag stays on its tasks forever but **drops off the filter chips and the LLM's list once no unresolved task uses it**. No manual tag management, no accept/merge flow.
- Conditions also explain on the timeline **why something isn't done** (see 4.3).

### 4.3 Timeline
- **Right sidebar on the main page.** Vertical, git-tree-like columns, one per **ongoing, non-shelved project** — a week/month-scale view of what's going on in general, not "what to do now". The number of columns adapts to how many projects are active.
- Columns centre on the yellow dots. Past steps fade out downward, future ones fade out upward (dots shrinking as they scroll out and growing as they scroll in — so **dot size is reserved for this animation**, not for meaning). Scrollable into past and future.
- **Hover** a column: its branches expand, fading and pushing the other columns aside; on mouse-out everything floats back, spacing evens out, branches collapse.
- **Column selectors:** auto (default), pinned, or soft-pinned (a chosen project that auto can still swap out if another takes priority). **Drag and drop** to reorder. **Right-click** to shelve.
- **Dots:**
  - **Full yellow:** an unlocked, unfinished task; its fill shows whether Finn is working on it and its progress.
  - **Muted yellow:** a task locked behind a dependency, or a draft.
  - **Light green:** a finished task in the current session. **Medium green:** a finished session in the current step. **Dark green:** a finished step. (The darkening greens double as a fading-out cue.)
  - **Grey:** future roadmap steps, branching where there are alternatives.
  - Claude's own work is **not** on the timeline (the status bubbles cover it).
- Placement: the current session is expanded into its tasks, earlier sessions of the current step show as session dots, older steps as step dots; click to expand any. **The app does the grouping**; the LLM writes the one-line "what was accomplished" summary for each collapsed dot.
- **Why it's stuck:** each unfinished dot can show waiting on Finn / waiting on a condition / blocked by another step.
- Hovering a dot shows its session and task name; clicking opens the same popup as the main list.
- Shape and fill carry state alongside colour (deuteranomaly).

### 4.4 Main page
- **Main list** — the live "what to do now" list, **rows not cards**. A row shows: project (e.g. "Desk Dashboard"), session (e.g. "Implement R"), short task name (e.g. "Test widget layout"), exact time estimate (filter chips use ranges), and if space allows place/conditions (otherwise chips, colour or similar). A **large button** performs the default action — the first unfinished action, or continue-to. Clicking the row opens a **popup** with the rest (description, what changed, place, conditions, minutes, background minutes unblocked, the action list, links, open session).
- **Filter chips:** duration ranges ("under 15 mins", "1+ hrs"), places ("at home", "on the go"), and live condition tags ("bluetooth disconnected", "wifi down").
- **Order:** momentum first — anything Finn touched within 24 hours, in the current session or a previous one; then shortest first; ties broken by background minutes unblocked (a 2-min gate freeing 40 min of autonomous work goes first). Age is visible on each row but doesn't drive the order. Oldest-first was rejected: some things are old on purpose.
- **Status bubbles** in a corner, one per active session; colour, icon and animation change with what's happening (running a command, waiting on a background command, Claude thinking/writing). Clicking one expands it into a bar about a quarter of a 14" laptop screen wide (more fit on bigger screens), with a progress bar, one line of live preview if possible, and elapsed time.
- **Left sidebar:** menu items at the top; below them a session search box, recent pending sessions (completed ones hidden) and pinned standing sessions; "more" opens a full sessions page with search and filters.
- **Project page:** the timeline stays on the right, expanded (branches open, a small label pointing at each dot with its hover info). Main area: features in flight with their states, deploy state, branch health (unpushed, unmerged, behind main), the project's ideas, handoffs and origin chats, sessions.
- **Shelf page:** lists shelved projects and unshelves them. Shelving is a right-click wherever projects appear; **any new activity unshelves a project automatically**; shelved projects appear nowhere else.
- **Phone:** the same web app laid out for a small screen; answers question and text tasks directly; anything else gets a Remote Control link to the session in the mobile Claude app.

### 4.5 Terminal page (desktop shell)
- **Left:** a terminal with **tabs across the top** and a **vertical device bar** on the side: the current device plus every SSH target in settings.
- **SSH targets are plain strings** that work with the device's own SSH and Tailscale: `finne@<ip>`, `agent@<tailnet name>`, `fe-pro` (Tailscale SSH), `fe-pro-finne` (a saved ssh-config host). The app holds no keys and manages no SSH itself.
- **Predefined directories** (global, or tied to a project) are **permanent tabs** for their machine; opening the terminal page for a project or task shows them. A **+** tab is tied to that session only and won't be there next time.
- **Lazy:** no terminal or SSH connection exists until its tab is clicked on that device's view. The terminal inside a tab is disposable: it reconnects fresh when SSH drops, and is fresh per session. No tmux: commands are copied and output goes to log files, so a lost terminal loses nothing (sessions prefix commands with a `cd` anyway).
- **Right half:** the current project and its sessions and tasks, or the specific task's details, e.g. its pending commands, each expandable with a run button and the blurb, effects and expected results.
- A command action **types into the matching visible tab** (machine, user, directory); everything that runs is on screen.

### 4.6 Command safety and the run-reviewed rewrite
Finn's stance, in his words: he already rubber-stamps — "reading a bash script is honestly one of the hardest ways to understand what it does" — and has to assume the agent isn't malicious, since it knows more bash than he does. Letting agents run privileged commands themselves would be worse: the most-used account would have broad access. The current restricted-`agent` + run-reviewed flow stays, because things only run when he runs them, so if something breaks he knows when and what. The realistic failure modes are **the script not doing what the agent intended**, or **the agent not doing what Finn intended**. So:
- A **high-level blurb** beside the run button (not "renamed this file, printed that").
- **Declared effects** in a fixed list: services started or restarted, paths written outside the stack, packages installed, ports or exposure changed, whether it can be undone.
- A **second-reader check**: a separate small model pass reads the script against its declared effects and flags mismatches ("blurb says tailnet-only, script binds 0.0.0.0").
- **Risk levels:** read-only and reversible = one click; touching another service or destructive = a second confirm with the full declared effects.
- **Numbered expected results** in the blurb; the script prints a matching labelled line for each (`[2/3] container listening on 127.0.0.1:5000: OK`) and ends with one PASS/FAIL line. Finn checks the numbers line up and the summary says PASS.
- Output still goes to `/srv/fe-pro/sudo-logs/`; the session reads it and the action resolves itself.
- The fe-pro button only ever runs `run-reviewed <script>` on scripts in `/srv/fe-pro/review/`; the board never pipes arbitrary agent-written text into a root-equivalent shell. Local commands on the Mac or G14 are lower stakes.
- The run-reviewed command's instructions get rewritten so its output ties directly to the expected results in the blurb.

### 4.7 Chat bridge
- A **public, authenticated MCP endpoint** for claude.ai (same pattern as Finn's Google Tasks MCP). **Narrow scope:** register a chat, write handoffs, read project state. It **cannot answer tasks or trigger commands** — anything that can answer a task can steer a session with that session's permissions.
- Chats are **timeline items**: a modified step/session whose only action is "open chat".
- A claude.ai chat can't reliably see its own URL, so registering one creates a 10-second task: "paste this chat's link".
- A **handoff skill** (uploaded to claude.ai) produces handoffs in two sizes: project-level (chat → new repo through `/flow setup`; this file is the first) and feature-level (chat → `/flow plan`). Each handoff carries the origin chat link.
- The reverse direction: a new brainstorm chat can read a project's current state through the MCP.

---

## 5. Architecture

**One central server; everything else is a client.** The Switchyard server on fe-pro (one API, one SQLite database) is the **source of truth** for projects, sessions, tasks, actions, answers and tags. Nothing depends on a session's process still being alive; a live process is just a faster path.

**Clients**
1. **The Claude Code plugin** — installed once at user level on each machine. **The flow skill merges into it** (Finn's call): one install carries the flow skills, the hooks, the MCP server, and later optionally a mod. Hooks fire the same way in the terminal, IDE extensions and the desktop app.
   - **SessionStart:** registers the session (id, folder, machine, surface); on resume, passes in answers that arrived while the process was gone.
   - **Stop:** validates the task list (refuses to stop if broken, with an escape hatch) and arms the rewake waiter.
   - **Notification, SessionEnd:** keep session state current.
   - **UserPromptSubmit:** records that Finn is present (the 24-hour momentum signal).
   - **Per-tool activity (PreToolUse/PostToolUse)** for the status bubbles: these **must be async fire-and-forget**. A synchronous HTTP hook on every tool call adds a round trip to fe-pro on every call, and when fe-pro is unreachable every call waits for a connection timeout.
   - **MCP tools:** create/edit tasks and actions, drafts, dependencies, summaries, `await_response`; an **offline queue** when the server is unreachable.
2. **The web UI**, served from fe-pro on the tailnet (main list, timeline, project pages, sessions); the phone uses it too.
3. **The desktop shell (Tauri)** wraps the same web UI and adds what a browser can't: the terminal page, opening the Claude app or copying a prompt for start-session actions. The webview differs per OS (WebKit on macOS, WebView2 on Windows), so animations need checking on both.
4. **The public claude.ai MCP endpoint** (step G).
5. Later: the desk dashboard over MQTT (feature idea).

**Point into the Claude app, don't replace it.** Switchyard handles the structured interactions; anything conversational sends Finn into the app.

**Where the bubble data comes from** (decided this lets the bubbles ship with the main list):
- Running a command: PreToolUse/PostToolUse on Bash (command, description, start and end).
- Claude thinking/writing: inferred from the gap after UserPromptSubmit or a PostToolUse and before the next tool call or Stop.
- Waiting on Finn: Notification, Stop, plus task state.
- Elapsed time: event timestamps. Progress bar: elapsed vs the task's estimated background minutes.
- One-line preview: the command's description or the last assistant message; a `MessageDisplay` hook may give live text (unverified). Streaming command output isn't available from hooks.
- Background-command completion: unknown (spike).

**How answers get back to a session — three paths**
1. **Finn is present → block without ending the turn.** An `await_response(task, max ~5 min)` MCP tool holds the turn open, like the question tool. Fits rapid loops (one-item checks while Claude switches the dev server). Kept short; it returns "no answer yet" when it runs out, the session ends its turn, and path 2 takes over.
2. **Turn ended, process alive → wake it.** The Stop hook starts an `asyncRewake` background waiter that long-polls the server; when Finn answers it prints the answer and exits 2, which wakes Claude immediately even when idle. Its timeout is enforced (default 600 s, raisable; the maximum isn't documented). On timeout it can wake Claude just to end its turn again, re-arming the waiter at the cost of one cheap turn per cycle. **Channels** (MCP servers that push events into a running session, with remote permission relay) are the fallback; custom ones currently need a development flag and a confirmation at every launch.
3. **Process gone** (app closed, reboot, idle cleanup — background CLI sessions are stopped after about an hour unattended unless pinned) → the answer waits on the server and the SessionStart hook passes it in on resume. Resuming happens by Finn opening the session (app or Remote Control), the terminal page running `claude --resume <id>`, or the server resuming headlessly for purely autonomous continuation.
- **Timeouts exist at every level** (blocking MCP calls, rewake hooks, background-session idle stop, desktop sessions only while the app is open, sleep). That's why the server is the source of truth and every path falls back to path 3.
- **Permission prompts and the question tool:** a PermissionRequest hook can allow/deny, and a PreToolUse hook can answer AskUserQuestion (allow + `updatedInput` with answers), but the hook would have to block while waiting, probably hiding the local dialog. Decision: the skills use Switchyard's own tools; the question tool stays for in-session use. (Answering it from the board is a feature idea.)

**Session visibility in the desktop app.** CLI-started sessions don't appear in the desktop app's Code sidebar (a long-standing known issue; an undocumented index-file workaround exists but is fragile). Mods run in both the CLI and the desktop app's Code tab and can draw panes with buttons, so a mod could show a session's tasks inside the app — but can't fix the sidebar. Start-session actions fall back to copying the prompt and opening the app.

**Roadmap data comes from git** (Finn's call): the server reads each repo's `roadmap.md`. That needs a **v2 roadmap format** with machine-readable per-step metadata (status, dependencies, **alternative groups** for either/or branches, estimates and actuals) — step F.

---

## 6. When Switchyard isn't available (goes into the skills)

**In-chat mode** (Finn's name for it; "shadow mode" was rejected). One mode for three cases: before the main list exists (steps A–J), when the server is unreachable, and on a checkout or machine without the plugin. The session asks in chat as today (the question tool for mid-run questions). Where the tools are available, it also registers each task and marks it done itself once Finn has answered in chat. This fills the server with real tasks long before the main list exists.

Failure handling, for the skill text:
1. **Server unreachable** (fe-pro down, off the tailnet): the plugin queues writes locally and returns "queued". The session keeps registering tasks. Nothing can wake it while offline, so **before stopping it writes its pending task into its final chat message** with one line saying Switchyard is offline.
2. **Tool calls failing** (wrong arguments, rejected task list): keep trying to use the right tool the right way, **up to about 3–5 attempts, using judgement about the cause**. If something keeps preventing it, **stop and tell Finn** rather than carrying on quietly. Repeated failures may mean he set something up wrong, and he wants to know. (This deliberately differs from the one-retry rule for code approaches.)
3. **Plugin missing** (new machine, cloud session, `team` repo): in-chat mode; say once at the start that Switchyard isn't available. Repos using the `team` module turn Switchyard off explicitly.
4. **Stop hook keeps blocking** (e.g. a validator bug): the hook's escape hatch lets the session stop after a couple of blocked attempts, and the session reports why. (The Stop hook input reportedly flags that a stop hook is already active — confirm in the spike.)
5. **Resuming after a gap:** first check for answers that arrived while the process was gone (passed in by SessionStart), before anything else.

Every case ends in one of two places: the work continues, or Finn is told in chat.

---

## 7. Always true (for CLAUDE.md)
- **The server is the source of truth.** Never design anything that only works while a session process is alive.
- **Finn decides; Switchyard only routes.** Nothing merges, pushes, deploys or runs a command without his action. Dependencies warn; they never block him.
- **Anything that can answer a task can steer a session with that session's permissions.** Every answer path is authenticated; the public claude.ai endpoint can register chats, write handoffs and read state, never answer tasks or trigger commands.
- **The fe-pro run button only runs `run-reviewed` on reviewed scripts.** Never pipe agent-written text into a root-equivalent shell.
- **Hooks never slow a session:** per-tool hooks are fire-and-forget; anything synchronous has a short timeout and fails open.
- **The plugin degrades to in-chat mode**; no failure is silent.
- **The UI stays tailnet-only**; only the claude.ai MCP endpoint is public, and only behind real auth.
- **No new notifications.** Switchyard is pull, not push.
- **Colour never carries meaning alone** (deuteranomaly): shape, fill, icon or label too.
- **Roadmap files are validated** (step F) — an invalid roadmap is flagged on its project page, never crashes the timeline.

---

## 8. Changes this project makes outside its own repo
- **The flow skill** (`FinnE145/Repo-setup`) merges into the Switchyard plugin (step E). Finn's install method changes from `git clone` into `~/.claude/skills/flow` to installing the plugin.
- **Roadmap format v2** in the flow templates, plus a validator shared by a PostToolUse hook, a pre-commit hook and the server (step F). `.git/hooks` isn't versioned, so the pre-commit hook lives in the repo (e.g. `.githooks/`) and `/flow setup` sets `core.hooksPath`. Existing repos migrate through `/flow update` once the format lands.
- **The Order diagram** in roadmaps is a hand-drawn copy of what the v2 metadata will hold. Generate it from the metadata, or drop it since the timeline replaces it. **Open — ask in step F's plan.**
- **run-reviewed** on fe-pro (`/srv/fe-pro/`): rewritten instructions and output format (step N).

---

## 9. Roadmap (first draft)
Letters are labels; this list order is the build order. Sizing rule (Finn's): a step must be big enough to warrant plan → implement → verify — if writing the spec would be more work than implementing it, it's too small; if it bundles disconnected features, it's too large.

**A. Spike: verify Claude Code's unknowns.** A short, time-boxed experiment whose output is answers, not shippable code. Too small for a spec, so plan says so up front and does it in one session (plan's existing small-step path). Findings go to the roadmap's *Verified facts* with dates. Questions:
1. The maximum `timeout` for an `asyncRewake` hook; whether rewake works in desktop-app sessions as well as the CLI.
2. Whether a desktop-app session can be resumed headlessly from outside the app, and whether the result shows in the app afterwards.
3. Whether anything outside the app can open or start a desktop-app session (URL scheme or deep link).
4. Whether a waiting PermissionRequest hook blocks the local dialog or runs alongside it.
5. Whether a mod pane in the desktop app can fetch from fe-pro.
6. Whether Remote Control works with CLI-started sessions.
7. Whether the Stop hook input carries a flag for "a stop hook is already blocking".
8. What a `MessageDisplay` hook actually provides (live text for the bubbles?).
9. Whether a background command's completion can be detected from hooks.

**B. Server skeleton.** The data model (projects, sessions, tasks, actions, answers, tags), the API, SQLite, deployed on fe-pro as a stack (account, backups, health endpoint per docker-fe-pro). Minimal or no UI.

**C. Plugin skeleton and session hooks.** The plugin package; session registration (machine, folder, surface; mapping sessions to projects); status from Stop/Notification/SessionEnd; presence from UserPromptSubmit; **async per-tool activity events** (the bubbles' data).

**D. Task model.** MCP tools for tasks and actions, drafts, dependencies, summaries, continue-to, superseding; tag handling (standard + live extras, lifecycle); the offline queue; **Stop-hook enforcement** of the pause rule, with the escape hatch.

**E. Flow joins the plugin.** The flow skills move into the plugin and are rewritten for tasks: the task/action guidance (section 4.1, as purpose plus guidance), in-chat mode and the failure rules (section 6).

**F. Roadmap format v2.** Per-step metadata (status, dependencies, alternative groups, estimates/actuals); a shared parser/validator; the PostToolUse hook and pre-commit hook; server ingestion from git (tolerant: invalid → flagged). Decide the Order diagram's fate.

**G. Chat bridge.** The public authenticated MCP (narrow scope), chats as timeline items with the "paste this chat's link" task, and the handoff skill for claude.ai (project-level and feature-level). Comes early on purpose: Finn can start using the MCP and accumulate real items before the UI steps.

**H. Timeline sidebar.** Section 4.3. Comes before the main list because past roadmaps can fill it immediately, while the main list needs real tasks to test with.

**I. Project pages and the shelf.** Section 4.4's project page and shelf page.

**J. Answer delivery.** `await_response`, the rewake waiter, passing answers in on resume, headless resume where the spike allows. Built right before the main list, when there's finally something to deliver.

**K. Main list and status bubbles.** Rows, the popup, the big action button, the action types, filter chips, ordering, the bubbles (their data exists since C/D).

**L. Phone layout.** Answering on the phone; Remote Control links.

**M. Desktop shell and terminals.** Tauri, the terminal page (section 4.5), SSH targets, predefined directories, start-session handling.

**N. Command actions and the run-reviewed rewrite.** Section 4.6: declared effects, risk levels, the second-reader check, numbered expected results with PASS/FAIL, auto-resolving actions.

---

## 10. Feature ideas (not steps yet)
- **A mod pane** in each session showing its tasks, with action buttons (mods work in the desktop app's Code tab; they're not sandboxed).
- **Channels** as a fallback for waking sessions (path 2).
- **Answering the question tool from the board** (PreToolUse + `updatedInput`).
- **A GitHub Action check** on roadmap files.
- **MQTT summary topic + desk dashboard widget** — e.g. "4 waiting · ~25 min · 2 at desk", glance only, no interaction (the desk dashboard's glance-not-triage rule). The widget belongs to the desk dashboard project; this repo would only publish the topic. Possibly a roadmap step later, depending on how much this repo must change.
- **Flow-side verify improvements** from the first answer of the chat, not yet decided: a per-feature record of what's been proven at which commit (S4), verify reordered (all autonomous work first, one batched human round, one fix pass with targeted tests, one full suite + mutation run at the end), batching requested changes into one fix pass. Probably belongs to the flow skill (inside the plugin), possibly folded into E.
- **Fresh session per verify round** from S4's record instead of resuming the old one. Finn chose to resume for now (contexts stay below ~30%, so the cache miss is acceptable) and wants to try real sessions before deciding.
- **"Sitting mode"** (walk through filtered tasks one after another) was proposed and **dropped by Finn** — the filtered list is enough. Recorded so it isn't re-proposed.

---

## 11. Facts gathered from Anthropic's docs (26–30 Nov 2026) — seed for `docs/claude-code_constraints.md`
Documented, not yet measured; the spike (A) confirms or corrects them.
- Hooks fire the same events in the terminal, IDE extensions, the desktop app and cloud sessions. Events include SessionStart/End, UserPromptSubmit, Stop, StopFailure, PreToolUse, PostToolUse, PostToolBatch, Notification, PermissionRequest, MessageDisplay. Every hook gets `session_id`, `transcript_path`, `cwd`, `permission_mode`. Notification types include `permission_prompt`, `idle_prompt`, `agent_needs_input`, `agent_completed`. Stop gets `last_assistant_message` and can block (`decision: "block"`, or exit 2). (code.claude.com/docs/en/hooks)
- HTTP hooks POST the hook's JSON to a URL; default timeout 600 s; a non-2xx or connection failure is a non-blocking error unless `onFailure: "block"`. (same)
- `"async": true` command hooks run in the background (timeout not enforced; output delivered next turn). `"asyncRewake": true` wakes Claude on exit 2 **even when the session is idle**; its timeout **is** enforced. (same)
- SessionStart can return `additionalContext` (≤10,000 chars) and runs again on resume (`source: "resume"`). (same)
- PreToolUse can answer AskUserQuestion: `permissionDecision: "allow"` plus `updatedInput` with `answers`. PermissionRequest hooks can return allow/deny. (same)
- Agent view (`claude agents`, research preview) lists background sessions; `claude agents --json --all` gives `state` (working/blocked/done/failed/stopped), `status`, `waitingFor`. No documented non-interactive way to send a reply. Background sessions survive closing the terminal and sleep; a reboot stops them; an unattached idle session's process stops after about an hour (pin to keep it). (code.claude.com/docs/en/agent-view)
- The desktop app's Code sidebar only lists sessions created in the app; CLI sessions don't appear (GitHub issues #22723, #43786, #58670).
- Mods work in the CLI and the desktop app's Code tab, and can draw panes and bands with tabs, buttons and text fields; they run with full user permissions, not sandboxed. (code.claude.com/docs/en/plugins/mods/overview)
- Channels: an MCP server (stdio subprocess) pushes `notifications/claude/channel` events into a running session; events queue and are processed in order; it can relay permission prompts. Custom channels need `--dangerously-load-development-channels` plus a confirmation during the research preview; the flag is ignored with `-p`. (code.claude.com/docs/en/channels-reference)
- Remote Control lets you continue local sessions from another device; they still run on your machine. (code.claude.com/docs/en/remote-control)
