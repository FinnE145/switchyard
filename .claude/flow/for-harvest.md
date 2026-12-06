# For the next `/flow harvest`

Not a phase file: notes for the flow skill (`FinnE145/Repo-setup`), raised at the next `/flow harvest`, settled with Finn there and then moved into the skill. Harvest clears each item once it has landed or been turned down.

What goes here: anything learned in this repo that other repos should start with (a rule, a trap, a better way to run a phase or a kind of work), and anything Finn asks to have raised at the next harvest. Strip nothing yet; harvest does that. Facts about this project stay in the repo's own docs.

Each note goes under a dated heading saying where it came from (the step and phase, or "Finn"), with a proposed home in the skill if one is obvious.

## 2026-12-01 — Finn, Implement (step B), model check
When a phase stops because the model isn't the one it wants (Plan and Verify want Opus, Implement wants Sonnet), end the turn with `mcp__ccd_turn__wrap_up` instead of "reply *switched*": `ask` names the model found and the one wanted, `blocked: true`, and two reply buttons whose labels are sent to the chat as Finn's message: **"Switched to Sonnet"** (or "Switched to Opus"), first, and **"Stay on Opus"** (or "Stay on Sonnet"), meaning carry on with the current model and never ask again this session. Not `AskUserQuestion`: that one is for mid-turn multiple-choice questions, can take several, doesn't put the answer in the chat, and offers "Other". `wrap_up` is the one with exactly one prompt and two buttons that send their text as a message. Proposed home: the *First action: check the model* section of `phases/plan.md`, `implement.md` and `verify.md`, replacing the "ask him to reply switched" sentence.

## 2026-12-01 — Finn, Verify (step B), backups of changed files
Root scripts on fe-pro kept the old copy of each file they changed beside it (`stackctl.bak-…`, `Caddyfile.bak-…`, `docker-compose.yml.bak-p2`) and never removed it: about 30 by 2026-12-01, and one in `/etc/dnsmasq.d/` was loaded by dnsmasq as a second config. SERVER.md's *Backups of changed files* is now the rule: the copy goes straight into `/var/backups/retired/<original path>/`, named `<name>.bak-<YYYY-MM-DD>-<project>-<step>`, no more readable than the original, and deleted by the session that made it once the change is verified. Proposed home: the `fe-pro` module's notes (and its script template, if it has one), so every repo's deploy scripts start with it.

## 2026-12-02 — Implement (step O), two traps found by self-review, and a mutation-runner trap
1. A `Referrer-Policy: no-referrer` header makes browsers send `Origin: null` on same-site form posts, so an origin check on every unsafe request then refuses the app's own forms. Use `same-origin`. Proposed home: a web-app lessons file in the skill, next to anything about CSRF checks.
2. A middleware that refreshes a session cookie on every response overrides the response that was clearing it (sign-out): the refresh must skip a response that already sets that cookie. A test that signs out and then reads the cookie jar is what finds it.
3. Mutation runs with real password hashing (Argon2id) took the box to load ~20 with 6 workers. Give the suite a cheap-hashing fixture (autouse, opt out by marker for the one test that needs the real cost) before running mutation; the suite went from ~13 s to ~5 s. Proposed home: `lessons/testing.md`.
4. A `while pgrep -f "<script>"` wait loop matches its own command line and never ends. Use `ps -eo args | grep -q "[s]cript"`, or wait on the PID. Proposed home: the Implement phase's long-work notes.

## 2026-12-03 — Verify (step O), a test client that follows redirects hides a gate
Five fresh-check tests asserted `client.get("/account/tokens").status_code == 200` after renewing the check. Starlette's TestClient (like httpx and requests) follows redirects by default, and the gate's redirect target (`/account/fresh`) is itself a 200 page, so the assertions passed whether or not the check had been renewed; only mutation (dropping the line that marks the sign-in fresh) showed it. A status assertion on anything behind a redirecting gate needs `follow_redirects=False`, or an assertion on the page's own content. Proposed home: `lessons/testing.md`, next to "a test can be neither kind and still be green".

## 2026-12-06 — Finn, Plan (step C), two-machine specs and the opening reminder
1. **Implement on a spec split across two machines** (a laptop part and a server part, or any other two-machine split) asks which part to work on only when it genuinely can't tell. A session that knows where it is (the laptop checkout or the server one) does its own part without stopping to ask. Proposed home: `phases/implement.md`, and the `two-checkouts` module's Implement notes.
2. **Every Plan session opens by writing out what the step is**: the step's roadmap entry and the relevant facts from other sources (verified facts, earlier steps' notes), as a reminder for Finn before the first questions. Proposed home: `phases/plan.md`, before *How to ask*.
