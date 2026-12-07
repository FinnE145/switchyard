"""The database: connections, migrations and every query.

Invariant: this is the only module that runs SQL. app.py and auth.py never
see a cursor, and tools/seed_dev.py writes through `insert` below. It stores
credentials only in forms that are useless if read: Argon2id password hashes,
SHA-256 of every random token, code and link, the TOTP secret encrypted by a
key that is never in the database. A raw token, code, password or secret never
reaches a query. Every "use once" and "at most N tries" is one UPDATE whose row
count says who won, because the routes run in a thread pool.
"""

import json
import os
import sqlite3
from datetime import datetime, timedelta, timezone

#: Ordered SQL scripts; PRAGMA user_version holds how many have run. A later
#: step changes the schema only by appending one, never by editing one that
#: shipped: a deployed database has already run the old text.
MIGRATIONS = [
    # 1: the whole model (docs/specs/server-skeleton-B.md, "Data model").
    # RESTRICT is spelled out where a delete must fail from the database
    # itself: a code path that forgot a check can't skip a foreign key.
    """
    CREATE TABLE projects (
        id INTEGER PRIMARY KEY,
        name TEXT NOT NULL,
        created_at TEXT NOT NULL,
        shelved_at TEXT,
        hidden_at TEXT
    );
    CREATE TABLE sessions (
        id INTEGER PRIMARY KEY,
        project_id INTEGER REFERENCES projects(id),
        kind TEXT NOT NULL CHECK (kind IN ('claude_code', 'chat')),
        external_id TEXT,
        machine TEXT,
        folder TEXT,
        surface TEXT,
        title TEXT,
        created_at TEXT NOT NULL,
        hidden_at TEXT,
        UNIQUE (kind, external_id)
    );
    CREATE TABLE tags (
        id INTEGER PRIMARY KEY,
        kind TEXT NOT NULL CHECK (kind IN ('place', 'condition')),
        name TEXT NOT NULL,
        standard INTEGER NOT NULL DEFAULT 0 CHECK (standard IN (0, 1)),
        created_at TEXT NOT NULL,
        UNIQUE (kind, name)
    );
    CREATE TABLE tasks (
        id INTEGER PRIMARY KEY,
        session_id INTEGER NOT NULL REFERENCES sessions(id),
        position INTEGER NOT NULL,
        name TEXT,
        description TEXT,
        scope TEXT,
        hands_on_minutes INTEGER,
        background_minutes INTEGER,
        place_tag_id INTEGER REFERENCES tags(id),
        draft INTEGER NOT NULL DEFAULT 0 CHECK (draft IN (0, 1)),
        continue_to_task_id INTEGER REFERENCES tasks(id) ON DELETE RESTRICT,
        links TEXT NOT NULL DEFAULT '[]',
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        done_at TEXT,
        superseded_at TEXT,
        hidden_at TEXT
    );
    CREATE TABLE task_conditions (
        task_id INTEGER NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
        tag_id INTEGER NOT NULL REFERENCES tags(id),
        PRIMARY KEY (task_id, tag_id)
    );
    CREATE TABLE task_dependencies (
        task_id INTEGER NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
        depends_on_task_id INTEGER NOT NULL REFERENCES tasks(id) ON DELETE RESTRICT,
        PRIMARY KEY (task_id, depends_on_task_id),
        CHECK (task_id <> depends_on_task_id)
    );
    CREATE TABLE actions (
        id INTEGER PRIMARY KEY,
        task_id INTEGER NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
        position INTEGER NOT NULL,
        type TEXT NOT NULL CHECK (type IN
            ('command', 'question', 'gate', 'check', 'open', 'start_session', 'open_chat')),
        payload TEXT,
        links TEXT NOT NULL DEFAULT '[]',
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        superseded_at TEXT
    );
    CREATE TABLE answers (
        id INTEGER PRIMARY KEY,
        action_id INTEGER NOT NULL REFERENCES actions(id) ON DELETE RESTRICT,
        payload TEXT,
        created_at TEXT NOT NULL
    );
    """,
    # 2: login and machine tokens (docs/specs/login-O.md, "Data model").
    """
    CREATE TABLE account (
        id INTEGER PRIMARY KEY CHECK (id = 1),
        email TEXT NOT NULL,
        password_hash TEXT,
        totp_secret_enc TEXT,
        totp_pending_enc TEXT,
        totp_last_step INTEGER,
        emailed_codes INTEGER NOT NULL DEFAULT 1 CHECK (emailed_codes IN (0, 1)),
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    );
    CREATE TABLE sign_ins (
        id INTEGER PRIMARY KEY,
        token_hash TEXT NOT NULL UNIQUE,
        user_agent TEXT,
        created_at TEXT NOT NULL,
        last_used_at TEXT NOT NULL,
        last_fresh_at TEXT,
        revoked_at TEXT
    );
    CREATE TABLE pending_logins (
        token_hash TEXT PRIMARY KEY,
        created_at TEXT NOT NULL,
        expires_at TEXT NOT NULL
    );
    CREATE TABLE pending_signup (
        id INTEGER PRIMARY KEY CHECK (id = 1),
        email TEXT NOT NULL,
        password_hash TEXT NOT NULL,
        expires_at TEXT NOT NULL
    );
    CREATE TABLE email_codes (
        id INTEGER PRIMARY KEY,
        purpose TEXT NOT NULL CHECK (purpose IN ('sign_up', 'sign_in', 'fresh')),
        code_hash TEXT NOT NULL,
        created_at TEXT NOT NULL,
        expires_at TEXT NOT NULL,
        tries INTEGER NOT NULL DEFAULT 0,
        used_at TEXT
    );
    CREATE TABLE reset_links (
        id INTEGER PRIMARY KEY,
        token_hash TEXT NOT NULL UNIQUE,
        purpose TEXT NOT NULL CHECK (purpose IN ('forgot', 'command')),
        created_at TEXT NOT NULL,
        expires_at TEXT NOT NULL,
        used_at TEXT
    );
    CREATE TABLE recovery_codes (
        id INTEGER PRIMARY KEY,
        code_hash TEXT NOT NULL UNIQUE,
        created_at TEXT NOT NULL,
        used_at TEXT
    );
    CREATE TABLE passkeys (
        id INTEGER PRIMARY KEY,
        credential_id BLOB NOT NULL UNIQUE,
        public_key BLOB NOT NULL,
        sign_count INTEGER NOT NULL,
        name TEXT NOT NULL,
        created_at TEXT NOT NULL,
        last_used_at TEXT
    );
    CREATE TABLE webauthn_challenges (
        id INTEGER PRIMARY KEY,
        challenge BLOB NOT NULL UNIQUE,
        ceremony TEXT NOT NULL CHECK (ceremony IN ('register', 'login', 'fresh')),
        sign_in_id INTEGER REFERENCES sign_ins(id) ON DELETE CASCADE,
        expires_at TEXT NOT NULL,
        used_at TEXT
    );
    CREATE TABLE throttle (
        kind TEXT PRIMARY KEY CHECK (kind IN ('password', 'code')),
        failures INTEGER NOT NULL,
        last_failure_at TEXT NOT NULL
    );
    CREATE TABLE machine_tokens (
        id INTEGER PRIMARY KEY,
        token_hash TEXT NOT NULL UNIQUE,
        name TEXT NOT NULL,
        level_everything TEXT NOT NULL CHECK (level_everything IN ('none', 'read', 'write')),
        level_projects TEXT NOT NULL CHECK (level_projects IN ('none', 'read', 'write')),
        level_own TEXT NOT NULL CHECK (level_own IN ('none', 'read', 'write')),
        expires_at TEXT,
        created_at TEXT NOT NULL,
        last_used_at TEXT,
        revoked_at TEXT
    );
    CREATE TABLE machine_token_projects (
        token_id INTEGER NOT NULL REFERENCES machine_tokens(id) ON DELETE CASCADE,
        project_id INTEGER NOT NULL REFERENCES projects(id),
        PRIMARY KEY (token_id, project_id)
    );
    CREATE TABLE test_notes (
        id INTEGER PRIMARY KEY,
        body TEXT NOT NULL,
        project_id INTEGER REFERENCES projects(id),
        created_by_token_id INTEGER REFERENCES machine_tokens(id),
        created_at TEXT NOT NULL
    );
    """,
    # 3: sessions register themselves (docs/specs/plugin-skeleton-C.md, "Schema").
    # Added columns can't be NOT NULL without a default, and none needs one.
    # The unique index is partial: many projects have no identity (B's, and
    # any a later step makes by hand), and NULLs must not collide.
    """
    ALTER TABLE projects ADD COLUMN identity TEXT;
    ALTER TABLE projects ADD COLUMN created_by_token_id INTEGER REFERENCES machine_tokens(id);
    CREATE UNIQUE INDEX projects_identity ON projects (identity) WHERE identity IS NOT NULL;
    ALTER TABLE sessions ADD COLUMN state TEXT
        CHECK (state IN ('working', 'waiting', 'needs_permission', 'ended'));
    ALTER TABLE sessions ADD COLUMN state_at TEXT;
    ALTER TABLE sessions ADD COLUMN last_event_at TEXT;
    ALTER TABLE sessions ADD COLUMN present_at TEXT;
    ALTER TABLE sessions ADD COLUMN first_prompt TEXT;
    ALTER TABLE sessions ADD COLUMN created_by_token_id INTEGER REFERENCES machine_tokens(id);
    """,
]

#: The tables `insert` accepts. The name is spliced into the statement (SQL
#: can't bind identifiers), so it must come from this set, never from a caller.
TABLES = frozenset({
    "projects", "sessions", "tags", "tasks", "task_conditions",
    "task_dependencies", "actions", "answers",
})


class SchemaTooNew(Exception):
    """The database has run more migrations than this build knows."""


def utcnow():
    """The current time, whole seconds. Everything that needs "now" calls this
    (or `now`/`later`) through the module, so a test freezes the clock in one
    place."""
    return datetime.now(timezone.utc).replace(microsecond=0)


def iso(moment):
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def now():
    """The current time in the API's timestamp format."""
    return iso(utcnow())


def later(seconds):
    """`seconds` from now in the same format (negative for the past). Times
    sort as text, so every expiry check is a plain string comparison."""
    return iso(utcnow() + timedelta(seconds=seconds))


def parse_time(text):
    return datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


def connect(path):
    # Autocommit mode: transactions are explicit (migrations) or one statement.
    conn = sqlite3.connect(path, isolation_level=None)
    conn.row_factory = sqlite3.Row
    # SQLite's default is foreign keys OFF, which would silently turn off every
    # deletion rule in the schema. It is per connection, so it is set here.
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 5000")
    return conn


def migrate(path):
    """Apply the missing migrations in order; return the versions it applied.

    Each runs in its own transaction together with its user_version bump, so a
    failed one leaves the database at the last good version.
    """
    parent = os.path.dirname(os.path.abspath(path))
    os.makedirs(parent, exist_ok=True)
    conn = connect(path)
    try:
        # deploy/backup.sh assumes WAL. The mode persists in the file; it can't
        # be changed inside a transaction, so it comes first.
        conn.execute("PRAGMA journal_mode = WAL")
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        if version > len(MIGRATIONS):
            raise SchemaTooNew(
                f"database is at schema version {version}, this build knows "
                f"{len(MIGRATIONS)}: refusing to start (an older build must "
                "never write a newer schema)")
        applied = []
        for number in range(version + 1, len(MIGRATIONS) + 1):
            script = f"BEGIN;\n{MIGRATIONS[number - 1]}\nPRAGMA user_version = {number};\nCOMMIT;"
            # A failure leaves the transaction open; closing the connection
            # (the finally below) rolls it back.
            conn.executescript(script)
            applied.append(number)
        return applied
    finally:
        conn.close()


def insert(conn, table, **values):
    """One plain insert; returns the new row id. Seed data uses it, and
    tests build their fixtures with it."""
    if table not in TABLES:
        raise ValueError(f"unknown table: {table}")
    columns = ", ".join(values)
    marks = ", ".join("?" for _ in values)
    cursor = conn.execute(f"INSERT INTO {table} ({columns}) VALUES ({marks})",
                          tuple(values.values()))
    return cursor.lastrowid


def project_count(conn):
    return conn.execute("SELECT COUNT(*) FROM projects").fetchone()[0]


def _json(text):
    return None if text is None else json.loads(text)


def list_projects(conn):
    # NOCASE so "alpha" doesn't sort after "Zeta"; id breaks ties.
    rows = conn.execute(
        "SELECT id, name, created_at, shelved_at FROM projects "
        "WHERE hidden_at IS NULL ORDER BY name COLLATE NOCASE, id").fetchall()
    return [_project(row) for row in rows]


#: What a session read returns (step C added the last five). Spliced into
#: statements, so a constant and never a caller's text.
_SESSION_COLUMNS = (
    "id, kind, external_id, machine, folder, surface, title, created_at, state, "
    "state_at, last_event_at, present_at, first_prompt")


def _project(row):
    return {"id": row["id"], "name": row["name"], "created_at": row["created_at"],
            "shelved": row["shelved_at"] is not None}


def get_project(conn, project_id):
    """The project and its visible sessions, newest first; None if hidden or absent."""
    row = conn.execute(
        "SELECT id, name, created_at, shelved_at FROM projects "
        "WHERE id = ? AND hidden_at IS NULL", (project_id,)).fetchone()
    if row is None:
        return None
    sessions = conn.execute(
        f"SELECT {_SESSION_COLUMNS} "
        "FROM sessions WHERE project_id = ? AND hidden_at IS NULL "
        "ORDER BY created_at DESC, id DESC", (project_id,)).fetchall()
    project = _project(row)
    project["sessions"] = [dict(s) for s in sessions]
    return project


def get_session(conn, session_id):
    """The session and its tasks; None if hidden or absent."""
    row = conn.execute(
        f"SELECT {_SESSION_COLUMNS}, project_id FROM sessions "
        "WHERE id = ? AND hidden_at IS NULL", (session_id,)).fetchone()
    if row is None:
        return None
    session = dict(row)
    task_rows = conn.execute(
        "SELECT t.*, g.name AS place FROM tasks t "
        "LEFT JOIN tags g ON g.id = t.place_tag_id "
        "WHERE t.session_id = ? AND t.hidden_at IS NULL "
        "ORDER BY t.position, t.id", (session_id,)).fetchall()
    session["tasks"] = [_task(conn, t) for t in task_rows]
    return session


def _task(conn, row):
    task_id = row["id"]
    conditions = conn.execute(
        "SELECT g.name FROM task_conditions c JOIN tags g ON g.id = c.tag_id "
        "WHERE c.task_id = ? ORDER BY g.name", (task_id,)).fetchall()
    depends_on = conn.execute(
        "SELECT depends_on_task_id FROM task_dependencies WHERE task_id = ? "
        "ORDER BY depends_on_task_id", (task_id,)).fetchall()
    return {
        "id": task_id,
        "session_id": row["session_id"],
        "position": row["position"],
        "name": row["name"],
        "description": row["description"],
        "scope": row["scope"],
        "hands_on_minutes": row["hands_on_minutes"],
        "background_minutes": row["background_minutes"],
        "place": row["place"],
        "draft": bool(row["draft"]),
        "continue_to": row["continue_to_task_id"],
        "links": _json(row["links"]),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "done_at": row["done_at"],
        "superseded_at": row["superseded_at"],
        "superseded": row["superseded_at"] is not None,
        "conditions": [c["name"] for c in conditions],
        "depends_on": [d["depends_on_task_id"] for d in depends_on],
        "actions": [_action(conn, a) for a in conn.execute(
            "SELECT * FROM actions WHERE task_id = ? ORDER BY position, id",
            (task_id,)).fetchall()],
    }


def _action(conn, row):
    answers = conn.execute(
        "SELECT id, payload, created_at FROM answers WHERE action_id = ? "
        "ORDER BY created_at, id", (row["id"],)).fetchall()
    return {
        "id": row["id"],
        "position": row["position"],
        "type": row["type"],
        "payload": _json(row["payload"]),
        "links": _json(row["links"]),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "superseded_at": row["superseded_at"],
        "superseded": row["superseded_at"] is not None,
        "answers": [{"id": a["id"], "payload": _json(a["payload"]),
                     "created_at": a["created_at"]} for a in answers],
    }


# ---------------------------------------------------------------------------
# Step O: the account, sign-ins, second factors, recovery, passkeys, tokens.
# Times are passed in (`now_`) or computed with `now()`/`later()`, so one
# frozen clock covers all of it.
# ---------------------------------------------------------------------------

#: Columns `set_account` may change. Spliced into the statement, so a name
#: here and nowhere else.
ACCOUNT_COLUMNS = frozenset({
    "password_hash", "totp_secret_enc", "totp_pending_enc", "totp_last_step",
    "emailed_codes",
})


def _claimed(cursor):
    """True when the UPDATE touched a row: the one winner of a use-once."""
    return cursor.rowcount == 1


def get_account(conn):
    return conn.execute("SELECT * FROM account WHERE id = 1").fetchone()


def account_exists(conn):
    return get_account(conn) is not None


def create_account(conn, email, password_hash):
    """The one account. False when it already exists: the CHECK on `id` makes
    two racing sign-ups unable to both succeed, whatever the callers did."""
    stamp = now()
    try:
        conn.execute(
            "INSERT INTO account (id, email, password_hash, created_at, updated_at) "
            "VALUES (1, ?, ?, ?, ?)", (email, password_hash, stamp, stamp))
    except sqlite3.IntegrityError:
        return False
    return True


def set_account(conn, **values):
    for column in values:
        if column not in ACCOUNT_COLUMNS:
            raise ValueError(f"unknown account column: {column}")
    sets = ", ".join(f"{column} = ?" for column in values)
    conn.execute(f"UPDATE account SET {sets}, updated_at = ? WHERE id = 1",
                 (*values.values(), now()))


def advance_totp_step(conn, step):
    """Record `step` as accepted unless it is at or before the last accepted
    one. False means refuse the code: a code is never accepted twice."""
    return _claimed(conn.execute(
        "UPDATE account SET totp_last_step = ? WHERE id = 1 "
        "AND (totp_last_step IS NULL OR totp_last_step < ?)", (step, step)))


# -- sign-ins ---------------------------------------------------------------

def insert_sign_in(conn, token_hash, user_agent):
    stamp = now()
    return conn.execute(
        "INSERT INTO sign_ins (token_hash, user_agent, created_at, last_used_at, "
        "last_fresh_at) VALUES (?, ?, ?, ?, ?)",
        (token_hash, user_agent, stamp, stamp, stamp)).lastrowid


def get_sign_in(conn, token_hash, lifetime):
    """A sign-in that is not revoked and was last used within `lifetime` (a use
    exactly `lifetime` ago still counts: "7 days from its last use")."""
    return conn.execute(
        "SELECT * FROM sign_ins WHERE token_hash = ? AND revoked_at IS NULL "
        "AND last_used_at >= ?", (token_hash, later(-lifetime))).fetchone()


def touch_sign_in(conn, sign_in_id, min_gap):
    """Move last use to now, at most once per `min_gap` seconds; True if moved."""
    return _claimed(conn.execute(
        "UPDATE sign_ins SET last_used_at = ? WHERE id = ? AND last_used_at <= ?",
        (now(), sign_in_id, later(-min_gap))))


def mark_fresh(conn, sign_in_id):
    conn.execute("UPDATE sign_ins SET last_fresh_at = ? WHERE id = ?", (now(), sign_in_id))


def list_sign_ins(conn, lifetime):
    return conn.execute(
        "SELECT * FROM sign_ins WHERE revoked_at IS NULL AND last_used_at >= ? "
        "ORDER BY last_used_at DESC, id DESC", (later(-lifetime),)).fetchall()


def revoke_sign_in(conn, sign_in_id):
    conn.execute("UPDATE sign_ins SET revoked_at = ? WHERE id = ? AND revoked_at IS NULL",
                 (now(), sign_in_id))


def revoke_sign_ins(conn, except_id=None):
    """Every sign-in, or every one but `except_id`."""
    conn.execute(
        "UPDATE sign_ins SET revoked_at = ? WHERE revoked_at IS NULL AND id IS NOT ?",
        (now(), except_id))


# -- the half-way states ----------------------------------------------------

def insert_pending_login(conn, token_hash, seconds):
    conn.execute("DELETE FROM pending_logins WHERE expires_at <= ?", (now(),))
    conn.execute("INSERT INTO pending_logins (token_hash, created_at, expires_at) "
                 "VALUES (?, ?, ?)", (token_hash, now(), later(seconds)))


def pending_login_valid(conn, token_hash):
    return conn.execute(
        "SELECT 1 FROM pending_logins WHERE token_hash = ? AND expires_at > ?",
        (token_hash, now())).fetchone() is not None


def consume_pending_login(conn, token_hash):
    """Use the pending sign-in up (a second factor succeeded); True if it was valid."""
    return _claimed(conn.execute(
        "DELETE FROM pending_logins WHERE token_hash = ? AND expires_at > ?",
        (token_hash, now())))


def set_pending_signup(conn, email, password_hash, seconds):
    conn.execute(
        "INSERT OR REPLACE INTO pending_signup (id, email, password_hash, expires_at) "
        "VALUES (1, ?, ?, ?)", (email, password_hash, later(seconds)))


def get_pending_signup(conn):
    return conn.execute("SELECT * FROM pending_signup WHERE id = 1 AND expires_at > ?",
                        (now(),)).fetchone()


def delete_pending_signup(conn):
    conn.execute("DELETE FROM pending_signup")


# -- emailed codes ----------------------------------------------------------

def count_codes_since(conn, since):
    return conn.execute("SELECT COUNT(*) FROM email_codes WHERE created_at > ?",
                        (since,)).fetchone()[0]


def insert_code(conn, purpose, code_hash, seconds):
    """A new code; every earlier one for the purpose is voided."""
    stamp = now()
    conn.execute("UPDATE email_codes SET used_at = ? WHERE purpose = ? AND used_at IS NULL",
                 (stamp, purpose))
    conn.execute("DELETE FROM email_codes WHERE created_at <= ?", (later(-86400),))
    conn.execute(
        "INSERT INTO email_codes (purpose, code_hash, created_at, expires_at) "
        "VALUES (?, ?, ?, ?)", (purpose, code_hash, stamp, later(seconds)))


def spend_code_try(conn, purpose, max_tries):
    """Count one try against the live code for `purpose`; returns its row as it
    was, or None when there is none (none sent, expired, used, voided) or it has
    used its tries. There is at most one live code per purpose (a new one voids
    the old), and the UPDATE is what enforces the tries, atomically."""
    row = conn.execute(
        "SELECT * FROM email_codes WHERE purpose = ? AND used_at IS NULL "
        "AND expires_at > ? LIMIT 1", (purpose, now())).fetchone()
    if row is None:
        return None
    won = _claimed(conn.execute(
        "UPDATE email_codes SET tries = tries + 1 WHERE id = ? AND tries < ? "
        "AND used_at IS NULL", (row["id"], max_tries)))
    return row if won else None


def use_code(conn, code_id):
    return _claimed(conn.execute(
        "UPDATE email_codes SET used_at = ? WHERE id = ? AND used_at IS NULL",
        (now(), code_id)))


def void_codes(conn, purpose):
    conn.execute("UPDATE email_codes SET used_at = ? WHERE purpose = ? AND used_at IS NULL",
                 (now(), purpose))


# -- reset links ------------------------------------------------------------

def insert_reset_link(conn, token_hash, purpose, seconds):
    conn.execute(
        "INSERT INTO reset_links (token_hash, purpose, created_at, expires_at) "
        "VALUES (?, ?, ?, ?)", (token_hash, purpose, now(), later(seconds)))


def count_reset_links_since(conn, since):
    return conn.execute("SELECT COUNT(*) FROM reset_links WHERE purpose = 'forgot' "
                        "AND created_at > ?", (since,)).fetchone()[0]


def reset_link_valid(conn, token_hash):
    return conn.execute(
        "SELECT 1 FROM reset_links WHERE token_hash = ? AND used_at IS NULL "
        "AND expires_at > ?", (token_hash, now())).fetchone() is not None


def use_reset_link(conn, token_hash):
    return _claimed(conn.execute(
        "UPDATE reset_links SET used_at = ? WHERE token_hash = ? AND used_at IS NULL "
        "AND expires_at > ?", (now(), token_hash, now())))


def void_reset_links(conn):
    conn.execute("UPDATE reset_links SET used_at = ? WHERE used_at IS NULL", (now(),))


# -- recovery codes ---------------------------------------------------------

def replace_recovery_codes(conn, code_hashes):
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.execute("DELETE FROM recovery_codes")
        conn.executemany(
            "INSERT INTO recovery_codes (code_hash, created_at) VALUES (?, ?)",
            [(h, now()) for h in code_hashes])
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise


def use_recovery_code(conn, code_hash):
    return _claimed(conn.execute(
        "UPDATE recovery_codes SET used_at = ? WHERE code_hash = ? AND used_at IS NULL",
        (now(), code_hash)))


def count_recovery_codes(conn):
    return conn.execute("SELECT COUNT(*) FROM recovery_codes WHERE used_at IS NULL"
                        ).fetchone()[0]


# -- passkeys ---------------------------------------------------------------

def insert_passkey(conn, credential_id, public_key, sign_count, name):
    return conn.execute(
        "INSERT INTO passkeys (credential_id, public_key, sign_count, name, created_at) "
        "VALUES (?, ?, ?, ?, ?)", (credential_id, public_key, sign_count, name, now())
    ).lastrowid


def list_passkeys(conn):
    return conn.execute("SELECT * FROM passkeys ORDER BY created_at, id").fetchall()


def get_passkey(conn, credential_id):
    return conn.execute("SELECT * FROM passkeys WHERE credential_id = ?",
                        (credential_id,)).fetchone()


def use_passkey(conn, passkey_id, old_count, new_count):
    """Record a use with its new sign count; False if the count moved under us."""
    return _claimed(conn.execute(
        "UPDATE passkeys SET sign_count = ?, last_used_at = ? WHERE id = ? AND sign_count = ?",
        (new_count, now(), passkey_id, old_count)))


def delete_passkey(conn, passkey_id):
    return _claimed(conn.execute("DELETE FROM passkeys WHERE id = ?", (passkey_id,)))


def insert_challenge(conn, challenge, ceremony, sign_in_id, seconds):
    conn.execute("DELETE FROM webauthn_challenges WHERE expires_at <= ?", (now(),))
    conn.execute(
        "INSERT INTO webauthn_challenges (challenge, ceremony, sign_in_id, expires_at) "
        "VALUES (?, ?, ?, ?)", (challenge, ceremony, sign_in_id, later(seconds)))


def claim_challenge(conn, challenge, ceremony, sign_in_id):
    """Use a challenge up, once, for the ceremony (and for the sign-in, when it
    was bound to one) that asked for it. True if it was live."""
    return _claimed(conn.execute(
        "UPDATE webauthn_challenges SET used_at = ? WHERE challenge = ? AND ceremony = ? "
        "AND used_at IS NULL AND expires_at > ? AND sign_in_id IS ?",
        (now(), challenge, ceremony, now(), sign_in_id)))


# -- throttling -------------------------------------------------------------

def get_throttle(conn, kind):
    """(consecutive failures, time of the last one), or (0, None)."""
    row = conn.execute("SELECT failures, last_failure_at FROM throttle WHERE kind = ?",
                       (kind,)).fetchone()
    return (row["failures"], row["last_failure_at"]) if row else (0, None)


def add_failure(conn, kind):
    conn.execute(
        "INSERT INTO throttle (kind, failures, last_failure_at) VALUES (?, 1, ?) "
        "ON CONFLICT (kind) DO UPDATE SET failures = failures + 1, "
        "last_failure_at = excluded.last_failure_at", (kind, now()))


def clear_throttle(conn, kind):
    conn.execute("DELETE FROM throttle WHERE kind = ?", (kind,))


# -- machine tokens ---------------------------------------------------------

def insert_token(conn, token_hash, name, everything, projects, own, expires_at, project_ids):
    conn.execute("BEGIN IMMEDIATE")
    try:
        token_id = conn.execute(
            "INSERT INTO machine_tokens (token_hash, name, level_everything, level_projects, "
            "level_own, expires_at, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (token_hash, name, everything, projects, own, expires_at, now())).lastrowid
        conn.executemany(
            "INSERT INTO machine_token_projects (token_id, project_id) VALUES (?, ?)",
            [(token_id, pid) for pid in sorted(set(project_ids))])
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    return token_id


def _token(conn, row):
    projects = conn.execute(
        "SELECT project_id FROM machine_token_projects WHERE token_id = ? ORDER BY project_id",
        (row["id"],)).fetchall()
    token = dict(row)
    del token["token_hash"]
    token["project_ids"] = [p["project_id"] for p in projects]
    return token


def get_live_token(conn, token_hash):
    """A token that is neither revoked nor expired, with its project ids."""
    row = conn.execute(
        "SELECT * FROM machine_tokens WHERE token_hash = ? AND revoked_at IS NULL "
        "AND (expires_at IS NULL OR expires_at > ?)", (token_hash, now())).fetchone()
    return _token(conn, row) if row else None


def touch_token(conn, token_id, min_gap):
    return _claimed(conn.execute(
        "UPDATE machine_tokens SET last_used_at = ? WHERE id = ? "
        "AND (last_used_at IS NULL OR last_used_at <= ?)",
        (now(), token_id, later(-min_gap))))


def list_tokens(conn):
    rows = conn.execute("SELECT * FROM machine_tokens WHERE revoked_at IS NULL "
                        "ORDER BY created_at DESC, id DESC").fetchall()
    return [_token(conn, row) for row in rows]


def revoke_token(conn, token_id):
    return _claimed(conn.execute(
        "UPDATE machine_tokens SET revoked_at = ? WHERE id = ? AND revoked_at IS NULL",
        (now(), token_id)))


def visible_project_ids(conn, project_ids):
    """Those of `project_ids` that exist and are not hidden."""
    found = {p["id"] for p in list_projects(conn)}
    return sorted(found & set(project_ids))


# -- step C: sessions register themselves --------------------------------------
# Every state change below is one UPDATE whose condition is the rule, because
# events from one session arrive on several threads (and, after a queue flush,
# out of order).

def find_session(conn, external_id):
    """A Claude Code session by its own id, hidden or not (a hidden one still
    takes events), with the creator of its project, which is who the write
    check asks about for a session in a project."""
    return conn.execute(
        "SELECT s.id, s.project_id, s.created_by_token_id, "
        "p.created_by_token_id AS project_creator FROM sessions s "
        "LEFT JOIN projects p ON p.id = s.project_id "
        "WHERE s.kind = 'claude_code' AND s.external_id = ?", (external_id,)).fetchone()


def find_project_by_identity(conn, identity):
    return conn.execute("SELECT id, created_by_token_id FROM projects WHERE identity = ?",
                        (identity,)).fetchone()


def ensure_project(conn, identity, name, token_id):
    """The project with this identity; made if there is none. Two first events
    from two machines can race: the unique index lets one create it, and the
    loser reads what the winner made."""
    try:
        return conn.execute(
            "INSERT INTO projects (name, created_at, identity, created_by_token_id) "
            "VALUES (?, ?, ?, ?)", (name, now(), identity, token_id)).lastrowid
    except sqlite3.IntegrityError:
        return find_project_by_identity(conn, identity)["id"]


def ensure_session(conn, external_id, project_id, machine, folder, surface, title, token_id):
    """The session for this id; made if there is none (same race as above)."""
    try:
        return conn.execute(
            "INSERT INTO sessions (project_id, kind, external_id, machine, folder, surface, "
            "title, created_at, created_by_token_id) "
            "VALUES (?, 'claude_code', ?, ?, ?, ?, ?, ?, ?)",
            (project_id, external_id, machine, folder, surface, title, now(), token_id)
        ).lastrowid
    except sqlite3.IntegrityError:
        return find_session(conn, external_id)["id"]


def touch_session(conn, session_id, at, surface, title):
    """A lasting event happened at `at`: last_event_at only moves forward, and a
    surface or title that was sent replaces the old one (None keeps it)."""
    conn.execute(
        "UPDATE sessions SET last_event_at = MAX(COALESCE(last_event_at, ''), ?), "
        "surface = COALESCE(?, surface), title = COALESCE(?, title) WHERE id = ?",
        (at, surface, title, session_id))


def set_session_state(conn, session_id, state, at):
    """Set the state unless a later event already did (`at` is the client's
    time of the event, and a queue flush delivers old ones late)."""
    return _claimed(conn.execute(
        "UPDATE sessions SET state = ?, state_at = ? WHERE id = ? "
        "AND (state_at IS NULL OR state_at <= ?)", (state, at, session_id, at)))


def resume_after_permission(conn, session_id, at):
    """A tool event after a permission prompt means it was answered: back to
    working, unless something later already set the state. Only from
    needs_permission, so a late tool event after a stop changes nothing."""
    return _claimed(conn.execute(
        "UPDATE sessions SET state = 'working', state_at = ? WHERE id = ? "
        "AND state = 'needs_permission' AND state_at <= ?", (at, session_id, at)))


def record_prompt(conn, session_id, at, prompt_line):
    """Finn was here at `at`; the first prompt is kept once, never replaced, and
    an empty one (a prompt with no text) doesn't count as the first."""
    conn.execute(
        "UPDATE sessions SET present_at = MAX(COALESCE(present_at, ''), ?), "
        "first_prompt = COALESCE(first_prompt, ?) WHERE id = ?",
        (at, prompt_line or None, session_id))


def revive_project(conn, project_id):
    """New activity brings a shelved or hidden project back. Its hidden
    sessions stay hidden: nothing here touches a session's hidden_at."""
    conn.execute("UPDATE projects SET shelved_at = NULL, hidden_at = NULL WHERE id = ?",
                 (project_id,))


# -- scratch notes (removed in step D) ----------------------------------------

def insert_note(conn, body, project_id, token_id):
    return conn.execute(
        "INSERT INTO test_notes (body, project_id, created_by_token_id, created_at) "
        "VALUES (?, ?, ?, ?)", (body, project_id, token_id, now())).lastrowid


_NOTE_SELECT = (
    "SELECT n.id, n.body, n.project_id, n.created_by_token_id, "
    "t.name AS created_by_token, n.created_at FROM test_notes n "
    "LEFT JOIN machine_tokens t ON t.id = n.created_by_token_id ")


def list_notes(conn):
    return conn.execute(_NOTE_SELECT + "ORDER BY n.id").fetchall()


def get_note(conn, note_id):
    return conn.execute(_NOTE_SELECT + "WHERE n.id = ?", (note_id,)).fetchone()


def delete_note(conn, note_id):
    conn.execute("DELETE FROM test_notes WHERE id = ?", (note_id,))


# -- the reset command --------------------------------------------------------

def reset_account(conn, link_hash, link_seconds):
    """What `server/reset.py` does, all or nothing: the password, TOTP, every
    passkey and recovery code gone, emailed codes back on, every sign-in ended,
    any old link voided, and one new link made. Machine tokens stay."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.execute(
            "UPDATE account SET password_hash = NULL, totp_secret_enc = NULL, "
            "totp_pending_enc = NULL, totp_last_step = NULL, emailed_codes = 1, "
            "updated_at = ? WHERE id = 1", (now(),))
        conn.execute("DELETE FROM passkeys")
        conn.execute("DELETE FROM recovery_codes")
        conn.execute("DELETE FROM pending_logins")
        conn.execute("UPDATE sign_ins SET revoked_at = ? WHERE revoked_at IS NULL", (now(),))
        conn.execute("UPDATE reset_links SET used_at = ? WHERE used_at IS NULL", (now(),))
        conn.execute(
            "INSERT INTO reset_links (token_hash, purpose, created_at, expires_at) "
            "VALUES (?, 'command', ?, ?)", (link_hash, now(), later(link_seconds)))
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise
