## Overview
Switchyard — an orchestration dashboard for all of Finn's Claude Code sessions across projects and machines.

Claude Code sessions work on their own and record what they need from Finn as structured tasks; Switchyard collects those tasks from every session into one queue Finn clears in bursts, shows each project's roadmap as a timeline, and lets him act on a task (answer, approve, run a command, start the next session) without hunting for the session. It sits beside the Claude app and points into it; it does not replace it. The design and the reasoning behind it is `docs/design.md`.

**Two copies of the data, one of them real.** Once deployed, the server's database on fe-pro is the source of truth; a dev server's database is scratch. There is no dev → production direction.

## Hard rules
These are Switchyard's equivalent of "never corrupt the data": it steers sessions that hold agent permissions and puts commands in front of a root-equivalent terminal. They are security rules, so KISS doesn't apply to them.
- **The server is the source of truth.** Never design anything that only works while a session process is alive.
- **Finn decides; Switchyard only routes.** Nothing merges, pushes, deploys or runs a command without his action. Dependencies warn; they never block him.
- **Anything that can answer a task can steer a session with that session's permissions.** Every answer path is authenticated; the public claude.ai endpoint can register chats, write handoffs and read state, never answer tasks or trigger commands.
- **The fe-pro run button only runs `run-reviewed` on reviewed scripts.** Never pipe agent-written text into a root-equivalent shell.
- **Hooks never slow a session:** per-tool hooks are fire-and-forget; anything synchronous has a short timeout and fails open.
- **The plugin degrades to in-chat mode**; no failure is silent.
- **The UI stays tailnet-only**; only the claude.ai MCP endpoint is public, and only behind real auth.
- **No new notifications.** Switchyard is pull, not push. The one exception is security email about the account (a password changed, a second factor removed, a token made: step O's list), which is rare and must reach Finn; nothing about tasks is ever sent.
- **Colour never carries meaning alone** (deuteranomaly): shape, fill, icon or label too.
- **Roadmap files are validated** (step F) — an invalid roadmap is flagged on its project page, never crashes the timeline.
- **The production server is single-process** (one uvicorn worker): it holds long-polls for waiting sessions and live-update connections for the UI in memory.

## Tech Stack
- **Server:** Python 3.14.4 (fe-pro's system Python; the Docker image pins `python:3.14.4-slim`), FastAPI 0.165.0 on uvicorn 0.55.0, one worker. Environment: a `.venv` on the system interpreter plus `requirements-dev.txt` (the server's `requirements.txt` and the test tools; the image installs `requirements.txt` only). A distro upgrade that changes the system Python leaves every venv on it without its packages: rebuild them.
- **Storage:** SQLite, through the standard library's `sqlite3`.
- **Plugin** (installed at user level on the Mac, the G14 and fe-pro): Python scripts run by `uv` 0.13.10, each declaring its own dependencies inline (PEP 723), so a machine needs only `uv`. MCP SDK `mcp` 2.3.0, `httpx` 0.29.0 (from step D; C's hook script is stdlib only). **Every hook is a command hook running that script, never an HTTP hook:** an HTTP hook blocks the tool call even with `async: true`, and can't send the plugin's sensitive token (measured 2026-12-06, `docs/claude-code_constraints.md`). The flow skill merges into the plugin in step E.
- **Web UI:** Svelte 5.59.2 with Vite 8.4.0 (`@sveltejs/vite-plugin-svelte` 7.3.2), plain CSS, no CSS framework. Built to static files the server serves. Node is needed only to build it (the laptop has Node 24.14.1; on fe-pro, `agent` installs one in its own home when a step first needs it).
- **Desktop shell:** Tauri (`@tauri-apps/cli` 2.13.0), wrapping the same web UI, built for macOS and Windows; terminals are `@xterm/xterm` 6.0.0 plus a Rust pty crate (ConPTY on Windows), chosen in step M.
- **Tests:** pytest 9.2.0, pytest-cov 7.1.0.
- Fill in remaining choices as features are specced. Never assume an unstated version or library.

## Codebase Map
- `docs/` — specs and reference. Feature specs at `docs/specs/<feature>.md`; per-feature extra files (sub-specs, notes, verification reports) in `docs/<feature>/`; planning docs in `docs/Planning/`.
- **"The roadmap" always means `docs/Planning/roadmap.md`** — the standing, ordered plan of what gets built next. Each lettered step becomes its own `/flow plan` session and its own spec; landed steps stay, marked ✅ DONE and pointing at the spec that is authoritative for what actually shipped (read that spec, never the roadmap summary, before touching landed work). It also carries dated measurements that shouldn't be re-derived. Its sibling `docs/Planning/feature_ideas.md` is the loose backlog the roadmap draws from — ideas, not commitments.
- `docs/design.md` — the design reference: the problem, the solutions, the design of each part (tasks and actions, tags, timeline, main page, terminal page, command safety, chat bridge), the architecture, and in-chat mode, with the reasoning behind each. A plan session reads the sections its step touches before designing. **It only shrinks:** when a step's spec lands, Verify deletes the sections (or parts) that spec now covers and leaves a one-line pointer to the spec in their place. Never edit a section to match a spec; the spec is the only copy of anything that has landed.
- `docs/Planning/origin-handoff.md` — the planning chat's handoff (claude.ai, 26–30 Nov 2026), kept whole as history: why things are the way they are. Background reading only; everything a session needs from it has been copied into its home (the roadmap, `docs/design.md`, this file, the constraints doc, feature ideas).
- `docs/claude-code_constraints.md` — Claude Code's hard limits (hooks, timeouts, what the desktop app exposes), each dated, measured or documented.
- `.claude/flow.json` — which workflow mode, modules and template version this repo was set up with (`/flow update` reads it). `.claude/flow/<phase>.md`, where present, holds this repo's additions to a phase.
- **`.claude/flow/for-harvest.md` is where notes for the flow skill go.** When a session learns something other repos should start with (a rule, a trap, a better way to run a phase or a kind of work), or I ask to have something raised at the next `/flow harvest`, add it there under a dated heading. Not anywhere else: not the roadmap, not a doc of its own.
- `deploy/` — the fe-pro Docker stack (`Dockerfile`, `docker-compose.yml`, `deploy.sh`, `bootstrap.md`, the nightly SQLite backup units). The container publishes to `127.0.0.1` only, never `0.0.0.0`: Tailscale is the boundary for the UI and API. **Tripwire:** anything that makes the app reachable from outside the tailnet makes real authentication a prerequisite, its own roadmap step, not a follow-up (step G's public endpoint is that step).
- `desktop/` — the Tauri desktop shell. **Owned by the laptop checkout** (*Git Workflow*); its own `CLAUDE.md` carries the laptop's rules and commands.
- `tests/` — the suite. `test_conventions.py` enforces the one-line source comment on every test; `test_codebase_map.py` checks this map against the Python modules under `server/`, `plugin/` and `tools/`.
- `server/app.py` — the FastAPI app: routes, startup (config from the environment, migrations), the auth gate wired in. The gate is one middleware over the whole app, never a per-route dependency, so a new route is gated by default and an unknown path answers 401 before 404. No API docs page. What it writes through the API: the account routes (`finn` only), the plugin's `POST /api/events` and the scratch test notes (checked by `auth.allowed`; the notes go in step D).
- `server/db.py` — connections, migrations and every query. **The only module that runs SQL.** Every connection turns foreign keys on. Stores credentials only in forms that are useless if read (Argon2id hashes, SHA-256 of every random token, code and link, the TOTP secret encrypted by a key that is never in the database); a raw token, code, password or secret never reaches a query. Every use-once and try-limit is one UPDATE whose row count says who won.
- `server/auth.py` — resolving a request to a principal (the one function step O extends), the gate's allowlist, the dev sign-in (secret file, cookie, form). Also the cookie rules, the origin check, `allowed` and `can_answer` (only `finn` can answer a task). **Never runs SQL** (it calls db.py).
- `server/account.py` — the account's logic behind the routes: passwords, second factors, recovery codes, passkeys, sign-ins, the fresh check, throttling, machine tokens. Runs no SQL and renders nothing; no refusal is silent.
- `server/signup.py` — **the only place an account is created**; serves nothing once one exists.
- `server/mail.py` — **the only module that sends mail**; never logs a code, link, key or body.
- `server/events.py` — the plugin's session events: validating them and applying them (registration, state, presence), and the in-memory activity map. **Runs no SQL** (it calls db.py). **Activity (the running tool, the live text) is kept in memory only, never passed to db.py, logged or backed up.** Holds the server's copy of the command whitelist, which a test keeps identical to the plugin's.
- `server/pages.py` — the HTML (server-rendered, escaped); never decides who someone is. `server/static/` holds `style.css` and `passkey.js`, the only script.
- `server/forms.py` — reads a request body with a size bound, while it streams in.
- `server/reset.py` — the reset command Finn runs on fe-pro; **run only as a command, never imported by the app**, and `stackctl` must never gain an `exec` verb for this stack.
- `plugin/hooks/event.py` — the one script behind every Claude Code hook the plugin installs (the plugin's files are `plugin/.claude-plugin/plugin.json` and `plugin/hooks/hooks.json`; the repo root's `.claude-plugin/marketplace.json` makes the repo a marketplace). Stdlib only, run by `uv`. **Sends only the fields the spec lists** (no command text but the whitelist, no tool input or output, no prompt beyond one line), **never prints, queues or logs the token, and always exits 0.** Its queue lives in `~/.claude/switchyard-queue/`. **Any change under `plugin/` bumps `version` in `plugin/.claude-plugin/plugin.json`**: `claude plugin update` skips a GitHub install whose version hasn't changed.
- `tools/seed_dev.py` — fills a dev database with a varied sample through `server/db.py`. **Refuses any path not under the checkout's `.dev/`**, so it can never touch production data.
- `tools/mutate.py` — the mutation runner Verify uses: works on private copies, never edits the real tree.
- (Rest TBD — update this map as directories are created.)

## Keep It Simple
- KISS. The goal is code that is **done, understandable, and works** — not production-grade or clever. AI tends to overdo complexity; don't. Reach for the simplest thing that fully solves the problem.
- **Security is the one exception to KISS — never do the bare minimum here.** Everything security-related must be done *fully and properly*, not just "right": secure coding practice (never leak tokens/secrets) **and** the implementation of things like login, auth, and session handling. Do those thoroughly. Here that includes every *Hard rule* above.
- Beyond security, favor simplicity over robustness — the rest just needs to be done right.

## Code Hygiene
- **Comments explain *why*, not *what*** — most of the valuable ones record a failure that actually happened. Never strip them to "clean up"; a refactor should leave comment density where it was or higher.
- **Module invariants are stated, and kept.** What a module never touches, what it alone writes, what it never commits — written in the Codebase Map. Moving code between modules is exactly what violates one by accident, so check them when you do.
- **Placeholders for personal identifiers in docs** — contact/sender names, Wi-Fi SSIDs, MAC addresses and the like. The repo, and anyone reading it, doesn't need them to understand anything.
- **TODOs stay rare** (aim for none), with zero `FIXME`/`HACK`/`XXX` and no commented-out code.

## Commands
Commands below are for the fe-pro checkout (Linux). The laptop checkout's are in `desktop/CLAUDE.md`.
- **Run (dev):** `SWITCHYARD_DB=.dev/switchyard-dev.db SWITCHYARD_DEV_LOGIN_FILE=.dev/login-secret SWITCHYARD_ORIGIN=http://100.64.132.111:45651 SWITCHYARD_SECRET_KEY_FILE=.dev/secret-key SWITCHYARD_MAIL_OUTBOX=.dev/outbox .venv/bin/python -m uvicorn server.app:app --host 100.64.132.111 --port 45651 --reload`. It binds fe-pro's tailnet address, never `0.0.0.0`; the dev sign-in (`/dev-login`, or `Authorization: Bearer <contents of .dev/login-secret>`) is the gate, and the real sign-up and login work too (mail lands as files in `.dev/outbox/`, never sent). Registered in `.claude/launch.json`.
- **Seed the dev database:** `.venv/bin/python tools/seed_dev.py` (writes `.dev/switchyard-dev.db`; refuses anything outside `.dev/`).
- **Dev port:** 45651 (production is 45650 on the same box; Finn keeps services on 456x0, with 456x1 for a second port).
- If the dev port is occupied, it's usually another chat's server — **stop and ask me to free it** rather than picking another port or skipping the verification.
- **Stray processes:** a session stops what it started (a dev server, anything in the background). Stop things by PID, never `pkill -f`: run through the shell tool, its pattern matches the tool's own shell and kills it (exit 144, no output).
- **Test:** `.venv/bin/python -m pytest` (`-m` pins the venv interpreter rather than relying on a shim). About 7 seconds (569 tests, 2026-12-08). `/flow implement` runs it before handing off and `/flow verify` gates the finish-up on it. If a full run can outlast a tool call's 2-minute default, give the call a longer timeout or run it in the background: a run killed mid-way skips its teardown.
- **Coverage:** `.venv/bin/python -m pytest --cov=<module>`, one `--cov` per module touched.
- Lint / format: none
- **Deploy:** `deploy/deploy.sh` — Finn runs it on fe-pro as himself (`/srv/stacks/switchyard/repo/deploy/deploy.sh`) after a branch is merged to `main` and pushed. One-time server setup is `deploy/bootstrap.md`.
- **Slow commands carry a measured time.** Any command here that takes more than a few seconds (the suite, a mutation run, a build, a flash) says how long it took and when that was measured, e.g. "about 3 minutes (2026-10-14)". Time it the first time it runs, or after it changes a lot, and write it here.

## Tests
The suite's whole value is whether a test can **fail**. A green test that a broken implementation would also satisfy is the most common defect there is — it turned up in every session of the test-health pass these rules come from, without exception. Two questions, always: *of each test*, what would a wrong implementation have produced here? *Of each module*, what does it produce — a stored column, a returned key, a branch — that no test reads at all? The second is not a refinement of the first, and the first cannot reach it. **Mutation is the only instrument that finds either**; coverage is structurally blind to the second, since code producing an unread value executes exactly as if it were read. `/flow implement` carries the rules for writing them and `/flow verify` for checking them.

## Time Estimates
- **Estimate from measurements, never from how long a person would take.** Your sense of time comes from people working by hand, and you can't see how long your own turns take. Build an estimate from what's recorded: the measured times in *Commands*, and the actual durations of past steps in the roadmap (each landed step records its own). Give two numbers: wall time, and my hands-on time (approvals, sudo, watching a device). Where nothing recorded covers the work yet, run `date` when you start and when you estimate, so you can see how far off you are and say so. I use estimates to judge whether something fits in this session, how long I need to be at hand, and sometimes how a whole step fits around my quota.

## The Workflow: Plan → Implement → Verify
Work moves through three phases, each in its own chat, each **question-driven**. Every phase's specific rules live in the `flow` skill — invoke it at the start of the chat:
- **Plan** → `/flow plan <brain-dump>` — question-driven spec authoring; output is a committed `docs/specs/<feature>.md`.
- **Implement** → `/flow implement [spec]` — build from that spec, asking live.
- **Verify** → `/flow verify` — review the diff against the spec, run the app, finish up.

If I'm clearly in one phase but didn't invoke it, infer and load that **one** phase (never all three; if the phase is ambiguous, ask which one). The phases are self-contained — this file holds only what's true across all three.

## No Assumptions & the Stop-and-Ask Rule
- Never assume behavior, versions, libraries, or intent I haven't stated. If something is undefined, ask.
- **Stop-and-ask (token reduction):** the moment you're unsure or catch yourself weighing alternatives, stop right there and ask — do not keep reasoning through the options first. Ask immediately, get my answer, then continue the train of thought.
- **One try, then ask.** If an approach doesn't work on the first attempt, stop and ask for direction. Do not try a second approach, and never layer hacky fixes (overrides, workarounds) to force something through. Surface the problem instead of digging deeper.
- Prefer asking me over reading large, token-expensive docs. Only open those if I point you to them or say broader context is needed.
- **What not to ask.** These are decided, so do them and say so in a line:
  - **The branch and its name** at the start of a phase (*Git Workflow* 2).
  - **Anything the repo, a command or a measurement can answer.** Look it up instead.
  - **Fixing what is plainly wrong or minor**: a test written wrong, a stale line in a doc that the code and its comment contradict, a typo. Fix it and list it in the report. Ask only when two things conflict and it isn't obvious which is right.

## When Asking Questions
- Always **number** questions (use sub-letters when nesting, e.g. 1, 2a, 2b) so I can reply item-by-item. This applies to any list I'll respond to point-by-point; plain prose replies don't need identifiers. Numbers run consecutively with no gaps: the app renders markdown lists sequentially, so a list numbered 40, 42, 43 shows up as 40, 41, 42 and my answers land on the wrong items. Re-asked leftovers get fresh consecutive numbers, never their old ones; sub-items stay letters inside a line, not a nested list.
- **Brief first, then ballot.** Findings, reasoning and recommendations go in prose *above* the numbered list; each numbered item is the decision itself, ideally one line. A question carrying its own justification inline is hard to scan and hard to answer item-by-item — the identical list, re-asked with the rationale lifted out, reads far more clearly.
- **Compressing a question moves its "why" up, never deletes it.** If a fact matters enough to state, it stays on the page — just above the list rather than inside it. This is a rule about placement, not about asking less: never drop a real consideration to make a list look tidy.
- **Mid-run questions go through the question tool.** When you stop partway through a run for one or two questions, ask them with the question tool so I get a notification — I'm often away while a phase runs. Long question batches (the start of a Plan session, setup) stay as a numbered list in chat; they're too long for the tool.
- **Commands go in the chat, never only in a doc.** I don't read specs, READMEs or tests, only the chat. Anything I have to run goes in the reply as the exact command, real paths filled in, one per fenced block, saying where to run it if it needs a TTY or my password. Docs still get updated, but they are never the delivery.
- **Text written beside the task list, the question tool or the wrap-up box never reaches me.** The desktop app draws those tools as their own interface and drops any text in the same message, with no way to open it. For the question tool and the wrap-up box, put the context in the tool itself (the question's own text, the recap); otherwise put it in a message of its own with no tool call. This is about where text goes, not when: say a thing when it's relevant, never hold it back for the end.

<!-- flow:modules — module sections are inserted here (frontend, external constraints, deploy, …) -->

## Frontend
- **Looks matter here.** The board's layout and the timeline's look and animations were designed before the repo existed (`docs/design.md` §3, the timeline in §3.3); no other design direction has been set yet. Keep new UI consistent with what's already there rather than inventing a fresh style per page; ask before introducing a new visual pattern.
- **UI copy must not read as AI-written.** Labels are terse and plain. No conversational notes, no em dashes. No loose hint text lying around the page: an explanation goes in an info popup next to its field or section, or in a defined help slot of the page's structure. Most things need no explanation at all: write one only for what the user couldn't tell from the page itself. A page titled "Settings" with a column of toggles needs no line, or popup, saying it is where settings are changed or that dangerous actions are red.
- **Never let red vs green alone carry meaning.** I'm red-green colourblind (deuteranomaly), so a red/green pair reads as one colour to me. Pair colour with an icon, label, shape or position, and prefer palettes that separate on blue/orange or on lightness.
- **Any count that can exceed 999 renders with thousands separators**, on both halves of the path — where it's rendered server-side and wherever script updates it live. Getting only one half is the failure mode to watch for: it silently strips or adds commas on the first live update, and it has happened in both directions.
- **A count in prose is rendered from the data, or it isn't stated.** A page once claimed "the 36 playlists" while the table held 37 — wrong silently, and nothing could have caught it. Either render the number or write the sentence without one.
- **Animations are checked in both webviews.** The desktop shell runs WebKit on macOS and WebView2 on Windows, and the phone uses its own browser; an animation that works in one is not assumed to work in the others.

## Claude Code Constraints
- Before proposing anything that relies on Claude Code's behaviour (hooks and their timeouts, MCP, resuming sessions, what the desktop app and Remote Control expose), check `docs/claude-code_constraints.md` for hard limits. Don't design features Claude Code can't support — flag the limit and ask. Facts under "Documented, not yet measured" are likely, not settled; step A's measured facts are dated and say which versions they hold for.

## fe-pro
- **`~/SERVER.md` on `fe-pro` is authoritative for the machine.** Read it before adding, moving, starting or stopping anything on the box, or before designing anything that touches this repo's stack, Caddy, a public tunnel (step G) or `run-reviewed` and `/srv/fe-pro/review/` (step N). Read `/srv/fe-pro/services/switchyard.md` before touching this repo's deployment. `.claude/settings.json` allows reading these without a prompt.
- **Anything this repo changes on the machine** — a new service, unit, stack, bind, user/group, package — **updates `/srv/fe-pro/` in the same piece of work** (the service's file, and `SERVER.md`'s index or *Accounts* when those change), committed there. Write the current state only; history goes in `git log` or `history.md`. Facts about this repo itself go in the repo, with at most a pointer from the service's file.
- The clock is **UTC** (the machine is in Ontario; `TZ=America/Toronto date` for local). Dates and deadlines Finn gives are his local time: compare them against the local date, never `date` alone.
- **Which account runs it:** a service never runs as `finne` (1000, root-equivalent), `agent` or root. Switchyard runs as its own account, **`switchyard` (2010)** (Finn, 2026-11-30): it becomes reachable from the internet in step G, and whatever holds its answers can steer sessions. The account exists (made by the first deploy, `deploy/bootstrap.md`) and has its row in SERVER.md's *Accounts*. Agent sessions reach the production container with `sudo stackctl switchyard ps|logs|restart`.
- **Privileged work is Finn's.** Sessions on fe-pro run as `agent`: containers and desk units go through `sudo stackctl`, and anything else that needs root is a script in `/srv/fe-pro/review/` that Finn runs with `run-reviewed` (output in `/srv/fe-pro/sudo-logs/`). Deploys that pull new code are Finn's too: push, then give him the exact command — the raw command as run in his own shell on the server, no `ssh` wrapper.
- **Never stop or restart another service** to free a port, memory or anything else — ask. (Minecraft in particular needs its long stop timeout or the world corrupts.)
- **On the laptop checkout** this section and *Commands* don't apply; see `desktop/CLAUDE.md`.

## Git Workflow
<!-- flow:git -->
Solo repo, two checkouts (no worktrees): `/home/agent/switchyard` on fe-pro for everything but `desktop/`, and `C:\Users\finne\Projects\switchyard` on Finn's laptop (the G14) for `desktop/`. Work moves between them only through GitHub (`FinnE145/switchyard`, public): **pull the branch before starting a phase**. Branch prefixes: **`feat/`** features, **`chore/`** tooling/docs, **`fix/`** fixes. A feature branch carries both the spec (its first commit) and the implementation commits stacked on top.

These are **always-on tripwires** — warn *before* acting, then do whatever I decide. Never silently proceed past one; never refuse once I've answered.
1. **No committing to `main`.** Before any commit, check `git branch --show-current`; if it's `main` and this isn't a tiny main-level fix, stop and flag it — the work belongs on a branch.
2. **Set the branch before new work.** A fresh session inherits whatever branch was last checked out, which is likely wrong for new work. Setting the branch is the *first* action of any new phase, before reading code: pull, check `git branch --show-current`, then cut the fresh branch off up-to-date `main` under the usual name (or switch to the right existing one) and say which in one line. **Don't ask me about the branch or its name**; ask only when it is genuinely unclear which existing branch the work belongs on.
3. **No premature merge/push.** Merging a branch into `main` and pushing happen only in the Verify finish-up — never during Plan or Implement. **The one exception: a step implemented on the laptop pushes its feature branch at the end of Plan** (asking first, the same way Verify does), so the other machine can pull it; later pushes of that branch happen when I say. Merging into `main` stays Verify's.
4. **Pull before saying something is missing.** If a spec or branch you were pointed at isn't there, `git fetch --all` and pull the branch, in this checkout, before telling me it's missing: it is usually on the other machine's push. The same before creating a spec or a branch, so its letter is checked against what's really taken.

Commits: commit only when I ask, in logical units — one for the spec, a few for implementation as needed, optionally one or more from verify. **Logical units are decided at the file level, never by splitting a single file's hunks across commits** — commit whole files together (`git add <file>`, not `git add -p`). A normal plan/implement/verify session's diff is one coherent piece of work even when a "logical" grouping would put different hunks of the same file in different commits; splitting hunks costs time, tokens, and is an easy way to stage the wrong thing. The one exception is a real mistake — edits for a genuinely separate concern that shouldn't have landed in this session/branch at all — where untangling by hunk is the correct fix, not a workflow shortcut. Commit in my name only — no Claude/AI co-author or attribution line. Just leave it out, don't mention that you did; say so only if you deviate. **Don't push without being asked.** The sanctioned merge+push is the Verify finish-up: a **`git merge --ff-only`** into `main` (keeps history linear, no merge-commit clutter) then push. This repo is solo, so `--force-with-lease` is safe when a rewrite is the agreed fix, but only for a branch the other checkout hasn't pulled; if it has, ask first.

**Letters:** before giving a step, spec or branch a letter, check the other checkout's local branches too (from the laptop: `ssh fe-pro-agent 'cd ~/switchyard && git branch'`; from fe-pro, ask me for the laptop's), since each checkout has local branches the other has never seen.
<!-- /flow:git -->
