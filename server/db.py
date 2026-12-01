"""The database: connections, migrations and every query.

Invariant: this is the only module that runs SQL. app.py and auth.py never
see a cursor, and tools/seed_dev.py writes through `insert` below. In step B it
also never stores secrets or principals (those are step O's).
"""

import json
import os
import sqlite3
from datetime import datetime, timezone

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
]

#: The tables `insert` accepts. The name is spliced into the statement (SQL
#: can't bind identifiers), so it must come from this set, never from a caller.
TABLES = frozenset({
    "projects", "sessions", "tags", "tasks", "task_conditions",
    "task_dependencies", "actions", "answers",
})


class SchemaTooNew(Exception):
    """The database has run more migrations than this build knows."""


def now():
    """The current time in the API's timestamp format."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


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
        "SELECT id, kind, external_id, machine, folder, surface, title, created_at "
        "FROM sessions WHERE project_id = ? AND hidden_at IS NULL "
        "ORDER BY created_at DESC, id DESC", (project_id,)).fetchall()
    project = _project(row)
    project["sessions"] = [dict(s) for s in sessions]
    return project


def get_session(conn, session_id):
    """The session and its tasks; None if hidden or absent."""
    row = conn.execute(
        "SELECT id, project_id, kind, external_id, machine, folder, surface, title, "
        "created_at FROM sessions WHERE id = ? AND hidden_at IS NULL",
        (session_id,)).fetchone()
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
