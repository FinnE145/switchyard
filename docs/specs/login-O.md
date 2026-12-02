# Login and machine tokens (O)

Step O of `docs/Planning/roadmap.md`.

**Estimate** (from step B, whose implement took 18 minutes against an estimate of 1.5 h, and whose verify with the first deploy took about 30; O is roughly four times B's code, and has the first real browser round on production). Planned 2026-12-02, finished 20:55 UTC.
- Implement: about 1 h wall, about 5 min of Finn's (questions).
- Verify, including the deploy: about 1.5 h wall, 30–45 min of Finn's: one `run-reviewed` script that asks for the SMTP2GO key, the redeploy, then signing up, setting up TOTP, adding a passkey on the phone and on a laptop, receiving real email, making a machine token, and the browser checks.

## Where the implementation departed (2026-12-02)
- **A request with an `Authorization` header is decided by it alone, never by a cookie.** The origin check exempts bearer requests, so a bearer request must not also be able to use the browser's sign-in (B let a bad bearer fall through to the dev cookie).
- **`Config`** gains `origin`, `secret_key_file`, `smtp2go_key` (kept out of its repr), `mail_from` and `mail_outbox`, and `Config.check()` refuses to start on a missing or malformed origin, a missing key file, production without the SMTP2GO key, an outbox in production, and dev without an outbox. B's test fixtures changed with it (`dev_config`, `prod_config`, a default `Origin` header on the clients) and four B tests now take those fixtures; their assertions stand.
- **`server/forms.py`** (not in the module list) reads request bodies with a size bound while they stream in (8 KB forms, 64 KB JSON). B's `/dev-login` keeps its own 4 KB check.
- **`GET /api/whoami` for a machine** answers `{"kind": "machine", "token": <name>, "permissions": {"everything", "projects", "project_ids", "own"}}`, each level `none`, `read` or `write`.
- **`auth.allowed_anywhere(principal, need)`** (not in the spec) carries "without a project it needs write in any area" for creating a thing that goes into no project; `allowed` is unchanged. A token with only the chosen-projects area can create a project-less note but not read it back.
- **`/forgot` sends in the background and answers the same for every address**, including when the send fails (that is logged, not shown: showing it would reveal the address was the account's). It is capped at 5 links an hour, which the spec did not say: the endpoint needs no sign-in, so it must not fill Finn's inbox or SMTP2GO's daily limit.
- **A pending TOTP secret** is held encrypted in `account.totp_pending_enc` until a current code confirms it.
- **A sign-in lasts "7 days from its last use" inclusively**: a use exactly 7 days later still counts.
- **The throttle** counts only tries that were checked: a try refused for the wait is not a further failure.
- **A state-changing request that arrives without a fresh check** (a form posted after the 10 minutes ran out) goes to the fresh page and back to `/account`, not to the form it came from, so the typed values are lost; the pages that take input (password, authenticator, passkey, token) are themselves behind the check, so Finn meets it before typing.
- **Recovery codes after the first TOTP setup** are offered as the account page's "Make new recovery codes" section (showing "0 left"), not as a forced step.
- **Responses carry** `Cache-Control: no-store`, `X-Content-Type-Options`, `Referrer-Policy: same-origin` (`no-referrer` would make browsers send `Origin: null` on form posts, which the origin check refuses) and, on pages, a Content-Security-Policy that allows only the site's own script and style.
- **Toronto time** falls back to a UTC label when the image has no time zone data.
- **The library enforces more than the spec on sign counts**: py_webauthn also refuses an equal non-zero count (a replay), not only a lower one.
- **B's read routes go through `auth.allowed`** (Verify): `GET /api/projects` lists only the projects a token can read, and `/api/projects/{id}` and `/api/sessions/{id}` answer 404 for one it can't, exactly like one that doesn't exist. B's rows record no creator, so the own area reaches none of them, and a session in no project is reached only through "everything". As built, a token with no permissions could read every project and session.
- **A TOTP secret the key can't open** (the key file lost or replaced) is refused with "The authenticator app can't be checked. Use another way." (503, not counted as a wrong try) and logged, rather than failing with a server error; emailed and recovery codes still work (Verify).

**Why this exists (Finn, 2026-12-02).** The board is tailnet-only, so a PIN would keep it private. Other people's devices share the tailnet, and one left open or stolen shouldn't reach it. Beyond that, the full login is **deliberate practice** for projects that will need one, so it is built the way a public site's would be, and Finn's everyday account is an ordinary account, not a special case.

## What this step is

The account (exactly one), sign-up while none exists, sign-in with password and a second factor or with a passkey, the account pages, recovery, machine tokens with per-token permissions, the permission check later write endpoints call, a scratch write endpoint to exercise it, outgoing mail through SMTP2GO, and the deploy that turns production's sign-in on.

After this step production is usable: Finn signs up once, then signs in from any tailnet browser; plugins (step C) authenticate with machine tokens.

### Where the roadmap's scope went
Everything the roadmap lists for O is here. Its open questions were settled as follows (Finn, 2026-12-02):
- **Mail** goes through **SMTP2GO**'s HTTP API from `switchyard@fmje.dev`, not iCloud. Mail *to* `fmje.dev` still lands in Finn's iCloud.
- **Recovery:** recovery codes, then a reset command run on fe-pro as the last step ("contacting support").
- **Machine tokens** take an optional expiry chosen when made.
- **Libraries:** Finn left them to the plan (below).
- **The sign-in pages' look before step H:** server-rendered HTML, one small stylesheet, script only for passkeys.

Not in O: **multiple accounts.** Finn: if Switchyard ever had more than one user, each would get their own instance (projects, sessions, everything), not permissions inside a shared one. The schema allows one account, full stop. **G's OAuth** for the claude.ai connector is G's; O only keeps principals resolvable in one function so G can add its kind.

## Principals

The gate still resolves every request through `auth.resolve_principal` (B). Kinds after O:
- **`finn`**: a signed-in browser (the sign-in cookie). Full read and write, and the **only kind that can ever answer a task** (CLAUDE.md, Hard rules). O has no answer endpoint (J does), but it adds `auth.can_answer(principal)`, true only for `finn`, which J must call.
- **`machine`**: a machine token as `Authorization: Bearer sy_…`. Reads and writes what its permissions allow; never answers, whatever its permissions; never reaches an account page.
- **`dev`**: unchanged from B (dev mode only). Full read and write, never answers (J decides otherwise if it needs to).

`GET /api/whoami` → `{"kind": "finn"}`, `{"kind": "dev"}`, or `{"kind": "machine", "token": <name>, "permissions": {...}}` (the shape below).

## The gate after O

- **Allowed without a principal:** `/health`; `/login` and its sub-paths; `/forgot`; `/reset/<token>`; `/static/…` (the stylesheet and the passkey script); `/signup` **only while no account exists**; `/dev-login` in dev mode. Everything else still needs a principal, and an unknown path still answers like a known one.
- **No principal:** a `GET` that isn't under `/api/` and whose `Accept` includes `text/html` gets **303 to `/login?next=<path>`**, for a known and an unknown path alike (so a redirect reveals nothing). Everything else gets B's 401 `{"error": "unauthenticated"}`.
- **`next`** is followed only if it is a local path: it starts with `/` and not `//` or `/\`. Anything else goes to `/account`.
- **Account pages** (`/account…`) need a `finn` principal. A `machine` or `dev` principal gets 403 `{"error": "forbidden"}`.
- **`/`** redirects to `/account` until step H puts the board there.
- **Cross-site requests:** every request with a method other than GET/HEAD/OPTIONS, signed in or not, must carry an `Origin` equal to the configured origin, or failing that `Sec-Fetch-Site: same-origin`; otherwise 403. Bearer-token requests are exempt (no ambient credential to abuse). This is the CSRF defence, including against login CSRF; `SameSite=Lax` is the second layer.

## The account and sign-up

- **One account**, enforced by the schema (a single-row table, `CHECK (id = 1)`), so two racing sign-ups can't both succeed. It holds the email address, the password hash, the encrypted TOTP secret (or none), whether emailed codes are on, and its timestamps.
- **Sign-up lives in its own module** (`server/signup.py`) and is reachable **only while no account exists**. Once one does, the gate no longer allows `/signup` and its routes answer 404 to a signed-in caller. Finn chose this over an allowlist of addresses: the whole page goes away, so nothing in the normal sign-in path carries sign-up logic, and if this were ever public, bots would find no page to burn the mail quota on. **The window is accepted** (Finn): between a deploy with an empty database and Finn's sign-up, anyone on the tailnet could take the account. He'd notice, since sign-up would already be closed.
- **Flow:** email + password + password again → an emailed 6-digit code → the code entered → the account exists with emailed codes on, and that browser is signed in. Until the code is entered nothing is created except a pending sign-up (expires with its code, 10 minutes). A newer pending sign-up replaces an older one.
- **Passwords:** at least 12 characters, at most 1024 (the hash's cost is bounded), no composition rules. **Argon2id** (`argon2-cffi`'s `PasswordHasher` defaults); a hash whose parameters are out of date is rehashed on the next successful sign-in.

## Signing in

- **Password, then a second factor.** `/login` takes email and password. A right pair (wrong email and wrong password get the same message and the same work, so neither is revealed) starts a **pending sign-in**: a random token in its own short cookie, a database row, 10 minutes, not a principal. The second-factor page then accepts one of:
  - a **TOTP** code, if TOTP is set up (shown first);
  - an **emailed code**, if emailed codes are on. It is sent automatically when TOTP isn't set up, otherwise on "Email me a code";
  - a **recovery code** (always offered, behind a "Use a recovery code" link).
- **A passkey signs in on its own** (Finn: device plus the site's own origin plus the device's unlock). `/login` offers "Sign in with a passkey" when the page is on HTTPS; the button is absent on the plain-HTTP dev server, where browsers refuse WebAuthn.
- **A sign-in** is a random 256-bit token in the cookie; the database stores only its SHA-256. It lasts **7 days from its last use**, extended on use (the stored last-use time is updated at most once a minute). An expired or revoked sign-in is refused like none at all.
- **The cookie:** `HttpOnly`, `SameSite=Lax` (Strict would sign Finn out on every link into the board from the Claude app or a chat), `Path=/`, `Max-Age` 7 days refreshed with the last-use time. On HTTPS it is `Secure` and named `__Host-switchyard`; on the plain-HTTP dev server it can't be `Secure`, so it is named `switchyard_session`. The pending-sign-in cookie follows the same rules with its own name and a 10-minute `Max-Age`.
- **Sign out** ends this sign-in. B's dev sign-in is unchanged and separate.

### Second factors
- **TOTP:** `pyotp`, SHA-1, 6 digits, 30-second steps (what every authenticator app supports), one step of drift either way. **A code is never accepted twice:** the last accepted step is stored, and any step at or before it is refused. Setting up shows a QR code (`segno`, inline SVG) and the secret as text, and is confirmed by entering a current code. The secret is stored **encrypted** (AES-GCM, `cryptography`) with a key that never enters the database, so a copy of the database (a nightly backup) can't produce codes. The key is `SWITCHYARD_SECRET_KEY_FILE`: 32 random bytes as hex, created mode 600 when missing (like B's dev secret), production `/data/secret-key`, dev `.dev/secret-key`. Losing the key only means TOTP must be set up again after the reset command.
- **Emailed codes:** 6 digits, valid 10 minutes, at most 5 tries each, single use; a new code voids the previous one. Stored hashed. **Emailed codes can be turned off only while TOTP is set up**; removing TOTP turns them back on.
- **Recovery codes:** 10, each 16 random base32 characters shown as `xxxx-xxxx-xxxx-xxxx`, stored as SHA-256, single use. Shown once, when made. Made from the account page ("Make new recovery codes", which voids the old set) and offered right after TOTP is first set up. The account page shows how many are left. A recovery code works as a second factor at sign-in, not for the fresh check (it would burn one).

### Throttling
No hard lockout: Finn must never be locked out of his own board by someone guessing.
- Failed passwords and failed second-factor codes each have a counter stored in the database (so a restart doesn't reset it). From the 3rd consecutive failure, the next try is refused unchecked until `2^(n-3)` seconds have passed, capped at 5 minutes, with "Too many tries. Wait N seconds." A success resets that counter.
- Emailed codes (sign-up, sign-in, fresh check) are capped at **5 sends per hour** across all purposes, under SMTP2GO's 200 a day.

## The account pages

All under `/account`, `finn` only. One page with sections, plus the token page:
- **Password:** change it (current password + new one twice).
- **Two-factor:** TOTP set up or removed; the emailed-code switch.
- **Passkeys:** add (named, e.g. "Phone"); list with name, created and last used; remove. Several allowed. Hidden on plain HTTP.
- **Recovery codes:** how many are left; make new ones.
- **Sign-ins:** every active one with a coarse device label from its User-Agent (browser and OS), created, last used, and "this one" marked; sign out any one; **sign out everywhere** (this one included).
- **Machine tokens:** `/account/tokens` (below).

**The fresh check.** Changing the password, setting up or removing TOTP, turning emailed codes on or off, adding or removing a passkey, making recovery codes, and opening the token page (so making a token) need a **second factor entered in the last 10 minutes** on this sign-in: a TOTP code, an emailed code or a passkey. Without one, the page asks for it first and then continues to where Finn was going. Signing in counts as a fresh check. **Revoking a token or signing out a sign-in needs none**: making things safer is never made harder.

**Changing the password** (here, through "forgot password" or after the reset command) **signs out every other sign-in** and voids any outstanding reset link.

## Recovery, in order
1. **Forgot password** (`/forgot`): the email address → an emailed link (`/reset/<token>`, 30 minutes, single use, stored hashed). The page answers the same whether or not the address is the account's. The link sets a new password; **the second factor is still needed afterwards** to sign in.
2. **Recovery codes** when the authenticator is lost and emailed codes are off.
3. **The reset command** (`server/reset.py`), run by Finn on fe-pro, never through the web and never by an agent:
   `docker compose -f /srv/stacks/switchyard/repo/deploy/docker-compose.yml exec switchyard python -m server.reset`
   It removes the password, TOTP, every passkey and every recovery code, turns emailed codes back on, signs out every sign-in, keeps machine tokens (revoke them from the page if a machine was lost), sends the security email, and prints a link (`/reset/<token>`, **15 minutes**, single use) that sets a new password. With no account it says so and changes nothing. **`stackctl` must never gain an `exec` verb for this stack**: that would put the reset in an agent's reach.

## Machine tokens

- **Made on `/account/tokens`** (behind the fresh check): a name, the permissions, and an expiry (never, 30, 90 or 365 days). The token, `sy_` followed by 43 base64url characters (256 bits), is **shown once**, on the page that made it; the `sy_` prefix makes a leaked one easy to search for. The database stores only its SHA-256.
- **Listed** with name, permissions, created, expires, last used (updated at most once a minute) and a **Revoke** button. Revoked and expired tokens are refused like an unknown one. Tokens are **never edited**: to change one, make a new one and revoke the old, so a token's access never widens after it is made.
- **Permissions:** three areas, each **none, read or write** (write includes read):
  - **everything**;
  - **chosen projects** (a set of project ids, picked from the projects not hidden);
  - **only what this token created**, which also allows creating new things.

  A token may do something if **any** area allows it (the union). Nothing in any area allows answering a task.
- **`auth.allowed(principal, need, project_id, created_by_token_id)`** is the one check every later endpoint calls (`need` is read or write; `project_id` and the creator are those of the thing touched, or of the project a new thing goes into). `finn` and `dev` pass every check. Rows a token creates record its id (`created_by_token_id`) from O on; the steps that add tables (C, D) add that column to theirs.
- On production, the projects to choose from appear in step C; until then "chosen projects" offers none.

## Test write endpoint

Scratch notes that exercise the check end to end (Finn, 2026-12-02: kept until D's real writes exist, then removed in D; whether one should stay as a diagnostic is decided then).
- `POST /api/test-notes` `{"body": str, "project_id": int | null}` → 201 with the note. With a project, it needs write on that project (everything or chosen projects); without one, write in any area. The note records its creator token. A `project_id` that doesn't exist or is hidden → 404.
- `GET /api/test-notes` → `{"notes": [...]}`: the notes this principal can read (everything; in its chosen projects; or ones it created), each `{id, body, project_id, created_by_token, created_at}` (`created_by_token` is the token's name, or null for `finn`/`dev`).
- `DELETE /api/test-notes/{id}` → 204 with write on that note, 404 if it can't be read, 403 if it can be read but not written.
- `body` at most 10,000 characters.

## Mail

- **`server/mail.py` is the only module that sends mail**, and it never logs a code, a link or a key.
- **Production:** SMTP2GO's API, `POST https://api.smtp2go.com/v3/email/send`, the key in the `X-Smtp2go-Api-Key` header, plain text body, from `Switchyard <switchyard@fmje.dev>` (`SWITCHYARD_MAIL_FROM`), to the account's address, `httpx` with a 10-second timeout. **SMTP2GO answers 200 even when the send failed**: success is a 200 whose `data.succeeded` is 1 and `data.failed` is 0; anything else is a failure. The key is `SWITCHYARD_SMTP2GO_KEY` in `switchyard.env`.
- **Dev mode:** messages are written as files to `SWITCHYARD_MAIL_OUTBOX` (`.dev/outbox/`, one file per message, mode 600), so sessions can read codes without Finn. Dev never sends real mail; the one real send is checked on production in Verify.
- **Startup refuses** production mode without a key, and an outbox outside dev mode. Nothing under `deploy/` mentions the outbox.
- **A failed send is never silent:** the page says "Couldn't send the email." and the server logs the failure (status and SMTP2GO's error code, no content).
- **Security emails** (Finn, 2026-12-02: rare and important, unlike task reminders, which stay banned by CLAUDE.md's *No new notifications*): the password changed (any route), TOTP set up or removed, emailed codes turned off or on, a passkey added or removed, a recovery code used, recovery codes made, a machine token made, the reset command run. One line each saying what happened and when (Toronto time), plus "If this wasn't you, run the reset command on fe-pro." The action never waits on or fails because of this email; a failed security email is logged and shown on the page.
- **Copy** (terse, no em dashes): code mail subject "Switchyard code", body "Your code is 123456. It expires in 10 minutes."; link mail subject "Switchyard password reset".

## Passkeys

- `webauthn` (Duo's py_webauthn). Relying party id: the host of `SWITCHYARD_ORIGIN` (`switchyard.fmje.dev`); expected origin: `SWITCHYARD_ORIGIN` exactly.
- **Discoverable credentials** (`residentKey: required`) and **`userVerification: required`**, so a passkey alone is enough and no email is typed first.
- Challenges are stored server-side (5 minutes, single use) and bound to the ceremony that asked for them. The stored credential keeps its id, public key, sign count, name, created and last used. A sign count that goes backwards (when not both zero) is refused.
- The browser side is `server/static/passkey.js`, the only script the pages carry: it fetches options from the server, calls `navigator.credentials`, and posts the result back.
- **Tested in the suite with a software authenticator** (a P-256 key from `cryptography` building real attestation-`none` and assertion responses) and **in Verify on production** with Finn's phone and a laptop (Finn, 2026-12-02: no HTTPS name for dev).

## Pages

Server-rendered HTML (Finn, 2026-12-02), one stylesheet at `/static/style.css`, small and plain: readable widths, the system font, clear buttons. Not a design direction for the board; step H sets that. **No script except `passkey.js`.** Copy is terse (CLAUDE.md *Frontend*): titles like "Sign in", "Sign up", "Account", "Machine tokens"; errors in one short sentence. Every error and status that matters carries text, never colour alone.

## Configuration

| variable | production | dev |
|---|---|---|
| `SWITCHYARD_ORIGIN` | `https://switchyard.fmje.dev` (required) | `http://100.64.132.111:45651` |
| `SWITCHYARD_SECRET_KEY_FILE` | `/data/secret-key` | `.dev/secret-key` |
| `SWITCHYARD_SMTP2GO_KEY` | in `switchyard.env` (required) | unset |
| `SWITCHYARD_MAIL_FROM` | `Switchyard <switchyard@fmje.dev>` | same |
| `SWITCHYARD_MAIL_OUTBOX` | never set | `.dev/outbox` |

The startup log line still names the mode and database, plus the origin, and never a secret. CLAUDE.md's dev **Run** command and `.claude/launch.json` gain the dev values.

## Data model (migration 2)

Appended to `server/db.py`'s list; migration 1 is untouched. Times as in B. The implementer names columns; what must hold:
- **account**: one row at most (`CHECK (id = 1)`): email, password hash (nullable: null after the reset command), encrypted TOTP secret and its last accepted step, emailed-codes flag, created and updated.
- **sign_ins**: token hash (unique), user agent, created, last used, last fresh check, revoked.
- **pending_logins**: the half-way state between password and second factor (token hash, expiry).
- **pending_signup**: at most one, its email, password hash, expiry.
- **email_codes**: purpose (sign-up, sign-in, fresh check), code hash, expiry, tries, used; plus the send times for the hourly cap.
- **reset_links**: token hash, purpose (forgot, reset command), expiry, used.
- **recovery_codes**: hash, used.
- **passkeys**: credential id (unique), public key, sign count, name, created, last used.
- **webauthn_challenges**: challenge, ceremony, expiry, used.
- **throttle**: kind (password, code), consecutive failures, last failure.
- **machine_tokens**: token hash (unique), name, the three area levels, expiry, created, last used, revoked; **machine_token_projects** (token → project).
- **test_notes**: body, `project_id` → projects (nullable), `created_by_token_id` → machine_tokens (nullable), created.

**Nothing secret is stored in a form that works if read:** passwords as Argon2id, every token, code and link as SHA-256 (they are random and high-entropy, so a slow hash adds nothing; emailed codes are low-entropy but live 10 minutes and allow 5 tries), the TOTP secret encrypted. Answers get no "who answered" column: only `finn` can answer, so it would always say the same thing.

## Module layout and invariants

Each module below gets (or keeps) its Codebase Map bullet in CLAUDE.md with its invariant.
- `server/db.py` — still **the only module that runs SQL**. The "never stores secrets or principals" line from B is replaced by: it stores credentials only in the forms above, never a raw token, code, password or TOTP secret.
- `server/auth.py` — principals (`resolve_principal`), the gate's allowlist, the cookie rules, the origin check, `allowed` and `can_answer`. **Never runs SQL** (it calls `db.py`); this replaces B's "never touches the database".
- `server/account.py` — passwords, second factors, recovery codes, passkeys, sign-ins, the fresh check, throttling, tokens: the account's logic, behind the routes.
- `server/signup.py` — **the only place an account is created**; serves nothing once one exists.
- `server/mail.py` — **the only module that sends mail**; never logs content.
- `server/pages.py` — the HTML; never decides who someone is.
- `server/reset.py` — the reset command; **run only as a command, never imported by the app**.
- `server/static/` — `style.css` and `passkey.js`, served as files.
- `server/app.py` — routes and startup as before; B's "writes nothing through the API" line is replaced by the account routes and the test notes.

## Requirements

`requirements.txt` gains, pinned (PyPI's latest on 2026-12-02): `argon2-cffi==25.1.0`, `pyotp==2.12.3`, `webauthn==3.0.1`, `segno==1.6.6`, `cryptography==51.0.0`, and `httpx==0.29.0` moves there from `requirements-dev.txt` (the server now sends mail with it). If `webauthn` pins a different `cryptography`, follow its pin and note it in the spec's departures. Form parsing stays as B's (`parse_qs`, bounded body), not `python-multipart`, unless a page needs file upload (none does).

## Deploy (Verify's finish-up)

- **One `run-reviewed` script**, `/srv/fe-pro/review/switchyard-O-login.sh`, written and tested by the agent: it **prompts for the SMTP2GO key without echoing it** (`read -s`; `run-reviewed` keeps the terminal on stdin and logs only stdout and stderr, so the key never reaches the log), writes `SWITCHYARD_SMTP2GO_KEY`, `SWITCHYARD_ORIGIN`, `SWITCHYARD_SECRET_KEY_FILE` and `SWITCHYARD_MAIL_FROM` into `switchyard.env` (keeping it `finne`, 600; backed up first to `/var/backups/retired`, named for the project and step, per the flow notes), and checks the file parses. The redeploy itself stays Finn's `deploy/deploy.sh`.
- **The SMTP2GO key already exists** (Finn, 2026-12-02): limited to `/email/send`, with a per-key limit of **100 a day**, half the account's 200, so a bug that burns through it leaves room to raise the limit and retry the same day. The account's sender restriction already allows only `switchyard@fmje.dev`. **Recorded for later:** that restriction is account-wide, so when other services (satura, symr) get senders on the same account, this key can send as them too; SMTP2GO's subaccounts would separate them.
- **Checks on production:** sign up (the real code arrives), sign out and back in with the emailed code, set up TOTP and sign in with it, add a passkey on the phone and one on a laptop and sign in with each, make and revoke a machine token and see `whoami` and a test note with it, `/signup` gone once the account exists, a security email received, `https://switchyard.fmje.dev/api/projects` → 401 without credentials and 200 signed in.
- **fe-pro docs:** `/srv/fe-pro/services/switchyard.md` (sign-in exists; `switchyard.env` now holds the mail key; `/data/secret-key`; the reset command; SMTP2GO and its account-wide sender list), SERVER.md's index row ("tailnet, login"), committed in `/srv/fe-pro`.
- `deploy/switchyard.env.example` gains the production variables (a placeholder for the key).

## Tests

Each names the rule it replaces where there was one.
- **The gate, by enumeration (replaces B's "production mode has no way to sign in, every route 401"):** every route not on O's allowlist answers 401 without credentials (or 303 to `/login` for an HTML GET), an unknown path answers exactly as a known one, and the allowlist is exactly the one above. `/signup` is allowed with no account and **not** allowed once one exists (unauthenticated → 401/303; signed in → 404), and a sign-up completed after the account exists (a stale pending sign-up with a valid code) creates nothing.
- **One account, from the database:** inserting a second account row fails.
- **No token can answer:** `can_answer` is false for a `machine` principal with every permission combination (all 27), and for `dev`; true for `finn`. A machine token gets 403 on every `/account` path, the token page included.
- **The union, through the test notes:** for each area alone (and none), read and write are allowed exactly where that area says, and a token with two areas gets the union; a project token can't touch another project's note; an own-only token can't read a note it didn't create.
- **Tokens:** the raw token is nowhere in the database and the list page doesn't show it after creation; a revoked or expired token is refused; last-used is updated; the token page needs the fresh check but revoking doesn't.
- **Sign-ins:** the cookie's flags on HTTPS (`__Host-` name, `Secure`, `HttpOnly`, `SameSite=Lax`, `Path=/`) and over HTTP (not `Secure`, the other name); 7 days from last use is accepted, a moment past is refused, and use extends it; a revoked sign-in is refused; sign out everywhere ends them all; changing the password ends every other one.
- **Second factors:** a TOTP code is refused the second time and for a step at or before the last accepted one, accepted one step off; the stored TOTP secret is not the base32 secret nor contains it; emailed codes expire, die after 5 tries, are voided by a newer code, and are capped at 5 sends an hour; emailed codes can't be turned off without TOTP and come back on when TOTP is removed; a recovery code works once and making new ones voids the old set.
- **The fresh check:** each listed action is refused without one, allowed within 10 minutes of one, refused after; signing in counts.
- **Throttling:** the 3rd consecutive failure delays the next try, the delay grows and caps at 5 minutes, a success resets it, and a throttled right password is still refused until the wait is over.
- **Cross-site:** a form POST with a foreign `Origin` (and with no `Origin` and no `Sec-Fetch-Site: same-origin`) is refused, signed in or not; the same with a bearer token is not.
- **`next`:** `//evil`, `/\evil`, `https://evil` and the like go to `/account`.
- **Forgot password and reset:** the link works once and not after its expiry; `/forgot` answers the same for an unknown address; after a reset the second factor is still needed; the reset command clears the password, TOTP, passkeys and recovery codes, turns emailed codes on, ends every sign-in, keeps machine tokens, and its link lasts 15 minutes.
- **Passkeys (software authenticator):** registration and sign-in work; a wrong origin, a reused challenge and a backwards sign count are refused; removing a passkey stops it signing in.
- **Mail:** a 200 with `failed: 1` counts as a failure and the page says so (a fake transport); each security event writes its email (dev outbox); production mode refuses to start without the key and with an outbox set; nothing under `deploy/` mentions `SWITCHYARD_MAIL_OUTBOX` or `SWITCHYARD_DEV_LOGIN_FILE`.
- **B's dev sign-in still works and is still dev-only** (B's tests stand).
