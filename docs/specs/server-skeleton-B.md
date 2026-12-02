# Server skeleton (B)

Step B of `docs/Planning/roadmap.md`.

**Estimate** (from step A's 55 minutes, the only recorded step, and none of it code, so a guess; planning started 2026-12-01 15:32 UTC):
- Implement: about 1.5 h wall, about 5 min of Finn's.
- Verify, including the first production deploy: about 1.5 h wall, 30–40 min of Finn's (the Cloudflare DNS record, one `run-reviewed` script, clone, env file and `compose up` as `finne`, a browser check on dev and production).

## Where the implementation departed (2026-12-01)
- **The secret file's contents are stripped of surrounding whitespace**, and an empty file refuses to start (an empty secret would let an empty bearer through).
- **Config is read at startup, not at import.** `create_app(Config)` takes it for tests; `server.app:app` reads the environment in its lifespan. Before startup has finished the gate has no auth config and refuses everything but `/health`.
- **A wrong `POST /dev-login` answers 401** (with the form and "Wrong secret.").
- **Task JSON** has `place` and `continue_to` in place of `place_tag_id` and `continue_to_task_id`, a `draft` boolean, and a `superseded` boolean next to `superseded_at` (also on actions); `hidden_at` is never emitted. The session endpoint adds `project_id` to the session's fields.
- **Projects sort by name case-insensitively**, then id.
- **`tools/seed_dev.py` inserts through `db.insert`**, so `server/db.py` stays the only module that runs SQL. It refuses a database that already has projects.
- **`httpx==0.29.0` is added to `requirements-dev.txt`** (the pin CLAUDE.md already names for the plugin): FastAPI's `TestClient` needs it. It prints a deprecation notice suggesting `httpx2`; harmless, left alone.
- **The test tools moved to `requirements-dev.txt`** (Finn, Verify): it includes `requirements.txt`, which now holds only the server's packages, so the production image no longer carries pytest, pytest-cov or httpx.
- **The bootstrap script does the whole first deploy** (Finn, Verify): besides the privileged parts it clones the repo and writes the env file as `finne`, starts the stack, adds `switchyard` to `stackctl`, and runs the production checks itself. Finn's only other step is the DNS record. Caddy is reloaded, not restarted.
- **Every error body is `{"error": ...}`** (Finn, Verify): FastAPI's own errors are reshaped too, so an unknown path once signed in answers `{"error": "not found"}`, a wrong method `{"error": "method not allowed"}` (405, with `Allow`), and a non-integer id `{"error": "invalid request"}` (422).
- **A session of a hidden project is still served by id.** The spec hides only a hidden session; what hiding a project does to its sessions is left to the step that writes it.

## What this step is

The Switchyard server: the SQLite schema for the whole model (projects, sessions, tasks, actions, answers, tags), a storage module that creates and upgrades it, a **read-only** JSON API over it, an auth gate in front of every route that **fails closed**, a simple dev sign-in, and the first production deploy on fe-pro. Design read for it: `docs/design.md` §3.1, §3.2, §4.

After this step, production answers `/health` and refuses everything else (there is no production sign-in until step O). The dev server is usable through the dev sign-in.

### Where the roadmap's scope went (Finn, 2026-12-01)
- **Write endpoints** arrive with their clients, each with its auth: sessions in C, tasks and actions in D, answers in J. B writes nothing through the API.
- **Real login and machine tokens** are their own step, **O**, planned right after B and before C. That includes the test write endpoint Finn asked for to exercise auth: it belongs where the principals that can write exist.
- **The tag lifecycle** (which extra tags the LLM and the filter chips see) is D's. B stores tags; it serves no tag endpoint.
- **Answer attachments** (photos, screenshots) are J's: whether they live in the database or as files is a real decision there, because the nightly backup copies only the database.
- **Project identity** (what makes two folders the same project) and session-to-project mapping are C's. B's project is an id and a name.

## Behaviour

### Modes
- The server runs in **production mode** unless `SWITCHYARD_DEV_LOGIN_FILE` is set. Production mode has no way to sign in at all in this step: every route except `/health` returns 401.
- **Dev mode** is `SWITCHYARD_DEV_LOGIN_FILE` set to a file path. Nothing under `deploy/` sets or mentions it (a test holds this). The server logs one line at startup naming its mode and database path (never the secret).

### Health
`GET /health` → 200, body `{"ok": true}`. It does no work: it never opens the database and makes no outbound request. It needs no credentials.

### The auth gate (fails closed)
- Every route needs a principal, except an explicit allowlist: `/health`, and in dev mode `/dev-login` (GET and POST). The gate is one middleware over the whole app, **not** a per-route dependency (route dependencies never run for an unmatched path, which would answer 404 to an unauthenticated caller), so a route added later is gated without anyone remembering to.
- No principal → 401 with `{"error": "unauthenticated"}`. Unknown paths still return 401 before 404 (an unauthenticated caller learns nothing about which routes exist).
- B has one principal kind, `dev`. The gate resolves a request to a principal through one function, so O adds its kinds (`finn`, `machine`) there without touching routes. The rule O inherits from the hard rules: only a `finn` principal will ever be able to answer a task.

### Dev sign-in
- The secret is the contents of `SWITCHYARD_DEV_LOGIN_FILE`. If the file doesn't exist at startup, the server creates it with 32 random bytes from `secrets` (hex), mode 600, and its parent directory if missing. An existing file is reused, so the secret survives restarts and `--reload`.
- **API callers** (agents, curl) send `Authorization: Bearer <secret>`.
- **Browsers** use `/dev-login`: a plain form for the secret. A correct POST sets the cookie `switchyard_dev`, whose value is the hex HMAC-SHA256 of a fixed label keyed by the secret (deterministic, so it survives restarts; changing the secret file signs everyone out). Cookie: `HttpOnly`, `SameSite=Strict`, `Path=/`, `Max-Age` 7 days. Not `Secure`: the dev server is plain HTTP on the tailnet. A wrong secret re-shows the form with "Wrong secret." and no cookie. `POST /dev-login` with `action=signout` clears the cookie.
- Every comparison is constant-time (`hmac.compare_digest`).
- Page copy is terse (CLAUDE.md *Frontend*): title "Switchyard dev sign-in", field "Secret", button "Sign in"; when signed in, "Signed in (dev)." and a "Sign out" button. Server-rendered HTML, no script, no styling beyond the browser's.
- Agents read the secret from the file; Finn gets it pasted into chat when he needs to sign in from a browser (it's a scratch database's secret).

### Read API
All JSON, all behind the gate. Timestamps are ISO 8601 UTC with a `Z`. Hidden things are invisible: never listed, and 404 by id, exactly as if they didn't exist.

- `GET /api/whoami` → `{"kind": "dev"}`.
- `GET /api/projects` → `{"projects": [...]}`, every project not hidden (since step O, only those the caller may read: `login-O.md`), each `{id, name, created_at, shelved}` (`shelved` is a boolean), ordered by name.
- `GET /api/projects/{id}` → the project plus `sessions`: its sessions that aren't hidden, newest first, each `{id, kind, external_id, machine, folder, surface, title, created_at}`.
- `GET /api/sessions/{id}` → the session plus `tasks`, in `position` order. Hidden tasks are left out; superseded ones are included with `superseded: true` (the board shows them as history, "2 superseded"). Each task carries every task column, `place` (the tag name or null), `conditions` (tag names), `depends_on` (task ids), `continue_to` (task id or null), and `actions` in `position` order, each with its `answers` in time order. A hidden session → 404 even though its tasks exist.

### What "deleted" means (Finn, 2026-12-01)
This **replaces `docs/design.md` §3.1's "superseded, not deleted"** for draft and unstarted tasks.
- **Projects** are never removed. They can be **shelved**, and a "delete" from the shelf only **hides** them.
- **Sessions** are never removed. They can be **hidden**; nothing may show or link to a hidden session.
- **Started or completed tasks** are never removed or edited in place. They can be **superseded** or **hidden**.
- **Draft and unstarted tasks** may be **edited in place or truly deleted** (they're plan, not record; the agent that owns them can regenerate them, and they churn). Deleting a task that another task depends on, or continues to, is a **hard error from the database**, never a check a code path could skip: the agent removes or retargets the dependency first.
- B has no write endpoints, so B enforces this in the schema only (below). D's write endpoints implement it and define "started" exactly; the schema's floor is that a task with any answer can't be deleted.

## Data model

SQLite through the standard library's `sqlite3`. One file: `SWITCHYARD_DB` (production `/data/switchyard.db`, dev `.dev/switchyard-dev.db`). Every connection sets `PRAGMA foreign_keys = ON` (SQLite's default is off, which would silently disable every rule above) and `busy_timeout` 5000 ms; the database runs in WAL mode (`deploy/backup.sh` already assumes it).

**Migrations:** an ordered list of SQL scripts in `server/db.py`; `PRAGMA user_version` holds how many have run. At startup the server applies the missing ones in order, each in its own transaction with its `user_version` bump. A database whose `user_version` is higher than the list refuses to start (an older build must never write a newer schema). Later steps change the schema only by appending a migration, never by editing one that shipped.

Tables (B's migration 1). `id` columns are `INTEGER PRIMARY KEY`; times are `TEXT` in the format above; flags-as-times are null when unset.

- **projects**: `id`, `name` NOT NULL, `created_at`, `shelved_at`, `hidden_at`.
- **sessions**: `id`, `project_id` → projects (nullable: a session C can't map yet), `kind` NOT NULL CHECK in (`claude_code`, `chat`), `external_id` (Claude Code's session id, or the chat's URL), `machine`, `folder`, `surface`, `title`, `created_at`, `hidden_at`. UNIQUE (`kind`, `external_id`). State and presence columns are C's.
- **tags**: `id`, `kind` NOT NULL CHECK in (`place`, `condition`), `name` NOT NULL, `standard` (0/1: on Finn's curated list), `created_at`. UNIQUE (`kind`, `name`).
- **tasks**: `id`, `session_id` → sessions NOT NULL, `position` NOT NULL, `name`, `description`, `scope`, `hands_on_minutes`, `background_minutes`, `place_tag_id` → tags, `draft` NOT NULL (0/1), `continue_to_task_id` → tasks **ON DELETE RESTRICT**, `links` (JSON array, default `[]`), `created_at`, `updated_at`, `done_at`, `superseded_at`, `hidden_at`. Draft tasks may leave fields null; D validates the rest.
- **task_conditions**: (`task_id` → tasks ON DELETE CASCADE, `tag_id` → tags), primary key both.
- **task_dependencies**: (`task_id` → tasks **ON DELETE CASCADE**, `depends_on_task_id` → tasks **ON DELETE RESTRICT**), primary key both, CHECK the two differ. Deleting a task drops the edges *from* it; deleting a task something depends *on* fails.
- **actions**: `id`, `task_id` → tasks **ON DELETE CASCADE**, `position` NOT NULL, `type` NOT NULL CHECK in (`command`, `question`, `gate`, `check`, `open`, `start_session`, `open_chat`), `payload` (JSON object, the type's fields; D defines each shape), `links` (JSON array), `created_at`, `updated_at`, `superseded_at`.
- **answers**: `id`, `action_id` → actions **ON DELETE RESTRICT**, `payload` (JSON object), `created_at`. Who answered, and attachments, are O's and J's columns. Because of RESTRICT, a task whose actions have any answer can't be deleted: the cascade to its actions is refused.

## Module layout and invariants
- `server/app.py` — the FastAPI app: routes, startup (config from the environment, migrations), the gate wired in. Created with `docs_url=None, redoc_url=None, openapi_url=None` (Finn: no API docs page; the API is documented in this spec and its successors).
- `server/db.py` — connections, migrations and every query. **The only module that runs SQL.** Never commits secrets or principals into the database in B.
- `server/auth.py` — resolving a request to a principal, the gate's allowlist, the dev sign-in (secret file, cookie, form). **Never touches the database** in B.
- `tools/seed_dev.py` — fills a database with a small, varied sample (projects shelved and hidden, sessions hidden, tasks draft, superseded, hidden and with dependencies, actions of several types, an answer) so the read API can be seen working on dev. It writes through `server/db.py`'s migrations and plain inserts, and **refuses any database path not under the checkout's `.dev/`**, so it can never touch production data.
- Each gets its Codebase Map bullet in CLAUDE.md with these invariants (`tests/test_codebase_map.py` requires the bullets).

## Dev server
- **Run:** `SWITCHYARD_DB=.dev/switchyard-dev.db SWITCHYARD_DEV_LOGIN_FILE=.dev/login-secret .venv/bin/python -m uvicorn server.app:app --host 100.64.132.111 --port 45651 --reload`. Recorded in CLAUDE.md *Commands* and registered in `.claude/launch.json`.
- It binds fe-pro's **tailnet address** (Finn: so his browser can reach it; the dev sign-in is the gate), never `0.0.0.0`.
- `.dev/` is added to `.gitignore` and `.dockerignore`. The secret file and the dev database live there.
- Not kept up: a session that starts it stops it (CLAUDE.md *Commands*).

## Deploy (Verify's finish-up)
- **Confirmed:** the entry point `server.app:app` and `SWITCHYARD_DB=/data/switchyard.db`; the provisional comments saying "provisional" in `deploy/Dockerfile` and `deploy/switchyard.env.example` are rewritten as settled.
- **Container hardening** in `deploy/docker-compose.yml`: `read_only: true`, `tmpfs: [/tmp]`, `cap_drop: [ALL]`, `security_opt: ["no-new-privileges:true"]`. The image runs as 2010 already; `/data` is the only writable path.
- **The first deploy** is one `run-reviewed` script, `/srv/fe-pro/review/switchyard-bootstrap.sh`, written and tested by the agent in Verify: the `switchyard` account (2010), `/srv/stacks/switchyard` with the clone (as `finne`), `data/` and the env file, `/var/backups/switchyard`, the backup units, the Caddy site block (validated, then Caddy reloaded), `switchyard` in `stackctl`, `compose up` as `finne`, and the checks below (idempotent: a second run changes nothing). `deploy/bootstrap.md` is rewritten to match: Finn's DNS record, the script and what it does, the check from a tailnet device.
- **Checks on production:** `https://switchyard.fmje.dev/health` → 200 from a tailnet device; `https://switchyard.fmje.dev/api/projects` → 401 (fail-closed; there is no production sign-in until O); `ss -ltn` shows 45650 on `127.0.0.1` only; the backup service is run once and writes a non-empty file in `/var/backups/switchyard/`.
- **fe-pro docs:** `/srv/fe-pro/services/switchyard.md` (what's on the box: paths, account, port, Caddy, backups, "no sign-in until step O"), its row in SERVER.md's index, the `switchyard` row in *Accounts* (next uid 2011), committed in `/srv/fe-pro`.

## Tests
- **The gate fails closed, by enumeration:** every route in `app.routes` other than the allowlist returns 401 without credentials, so a new ungated route fails the suite. A path that doesn't exist returns 401, not 404.
- **Production mode refuses the dev secret:** with `SWITCHYARD_DEV_LOGIN_FILE` unset, a request carrying the would-be secret as a bearer token or the dev cookie gets 401, and `/dev-login` is not served.
- **Dev sign-in:** the right bearer and the right cookie get through; a wrong secret, a wrong cookie and an empty bearer get 401; a wrong POST to `/dev-login` sets no cookie; sign-out clears it. The secret file is created with mode 600 when missing and reused unchanged when present.
- **`/health` does no work:** 200 with the database path pointing somewhere unopenable.
- **Migrations:** a fresh database ends at the list's length; a second startup runs nothing and changes nothing; a database ahead of the list refuses to start.
- **Foreign keys are on and the deletion rules hold.** These replace §3.1's "never deleted", so the fixture must be able to tell the difference:
  - deleting an unstarted task really removes its row, its actions, its conditions and its own dependency edges (the old rule would have kept the row);
  - deleting a task another task depends on fails, and so does deleting one another task continues to;
  - deleting a task whose action has an answer fails.
- **Hidden means invisible, shelved doesn't:** a hidden project is absent from `/api/projects` and 404 by id; a shelved one is listed with `shelved: true`; a hidden session is absent from its project and 404 by id; a hidden task is absent from its session; a superseded task is present with `superseded: true`; tasks and actions come back in `position` order, answers in time order.
- **The read API's shape:** each field the endpoints promise is read by a test against seeded values (a field no test reads is the defect CLAUDE.md *Tests* warns about), including `depends_on`, `continue_to`, `place`, `conditions` and timestamps ending in `Z`.
- **Nothing under `deploy/` mentions `SWITCHYARD_DEV_LOGIN_FILE`.**
- **`tools/seed_dev.py` refuses a path outside `.dev/`.**
