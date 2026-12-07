import re
import sqlite3
from contextlib import closing

import pytest
from fastapi.testclient import TestClient

from server import db
from server.app import Config, create_app

T = "2026-12-01T10:00:00Z"


def _version(path):
    with closing(db.connect(path)) as conn:
        return conn.execute("PRAGMA user_version").fetchone()[0]


def test_a_fresh_database_ends_at_the_lists_length(db_path):
    # source: docs/specs/server-skeleton-B.md "Tests" -- fresh database ends at the list's length
    assert db.migrate(db_path) == list(range(1, len(db.MIGRATIONS) + 1))
    assert _version(db_path) == len(db.MIGRATIONS)
    with closing(db.connect(db_path)) as conn:
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    assert {"projects", "sessions", "tags", "tasks", "task_conditions",
            "task_dependencies", "actions", "answers"} <= tables


def test_a_second_startup_runs_nothing_and_changes_nothing(db_path):
    # source: docs/specs/server-skeleton-B.md "Tests" -- a second startup runs nothing
    db.migrate(db_path)
    with closing(db.connect(db_path)) as conn:
        db.insert(conn, "projects", name="Kept", created_at=T)
    assert db.migrate(db_path) == []
    assert _version(db_path) == len(db.MIGRATIONS)
    with closing(db.connect(db_path)) as conn:
        assert [r["name"] for r in conn.execute("SELECT name FROM projects")] == ["Kept"]


def test_a_database_ahead_of_the_list_refuses_to_start(db_path, prod_config):
    # source: docs/specs/server-skeleton-B.md "Migrations" -- an older build must never write a newer schema
    db.migrate(db_path)
    with closing(db.connect(db_path)) as conn:
        conn.execute(f"PRAGMA user_version = {len(db.MIGRATIONS) + 1}")
    with pytest.raises(db.SchemaTooNew):
        db.migrate(db_path)
    with pytest.raises(db.SchemaTooNew):
        with TestClient(create_app(prod_config)):
            pass
    assert _version(db_path) == len(db.MIGRATIONS) + 1  # untouched


def test_each_migration_is_its_own_transaction_with_its_version_bump(db_path, monkeypatch):
    # source: docs/specs/server-skeleton-B.md "Migrations" -- each in its own transaction with its user_version bump
    monkeypatch.setattr(db, "MIGRATIONS", [
        "CREATE TABLE good (id INTEGER);",
        "CREATE TABLE half (id INTEGER); INSERT INTO missing_table VALUES (1);",
    ])
    # Matched on the message: a migrate that broke on migration 1 instead (a COMMIT
    # with no BEGIN) also raises OperationalError and leaves the same tables.
    with pytest.raises(sqlite3.OperationalError, match="missing_table"):
        db.migrate(db_path)
    assert _version(db_path) == 1
    with closing(db.connect(db_path)) as conn:
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    assert "good" in tables and "half" not in tables


def test_the_database_runs_in_wal_mode(db_path):
    # source: docs/specs/server-skeleton-B.md "Data model" -- WAL mode (backup.sh assumes it)
    db.migrate(db_path)
    with closing(db.connect(db_path)) as conn:
        assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"


def test_a_connection_has_foreign_keys_on_and_a_busy_timeout(db_path):
    # source: docs/specs/server-skeleton-B.md "Data model" -- foreign_keys ON, busy_timeout 5000 ms
    db.migrate(db_path)
    with closing(db.connect(db_path)) as conn:
        assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        assert conn.execute("PRAGMA busy_timeout").fetchone()[0] == 5000
        with pytest.raises(sqlite3.IntegrityError):
            db.insert(conn, "sessions", project_id=999, kind="chat", created_at=T)


def test_timestamps_are_iso_utc_with_a_z():
    # source: docs/specs/server-skeleton-B.md "Read API" -- ISO 8601 UTC with a Z
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", db.now())


def test_insert_refuses_a_table_it_does_not_know(db_path):
    # characterization -- the table name is spliced into SQL, so it must come from the known set
    db.migrate(db_path)
    with closing(db.connect(db_path)) as conn:
        with pytest.raises(ValueError):
            db.insert(conn, "projects; DROP TABLE projects", name="x")


@pytest.mark.parametrize("table, values", [
    ("sessions", {"kind": "email", "created_at": T}),
    ("tags", {"kind": "mood", "name": "x", "created_at": T}),
    ("actions", {"task_id": 1, "position": 1, "type": "shout", "created_at": T, "updated_at": T}),
    ("tasks", {"session_id": 1, "position": 2, "draft": 2, "created_at": T, "updated_at": T}),
    ("tags", {"kind": "place", "name": "x", "standard": 2, "created_at": T}),
])
def test_enumerated_columns_reject_other_values(db_path, table, values):
    # source: docs/specs/server-skeleton-B.md "Data model" -- CHECK constraints on kind and type
    db.migrate(db_path)
    with closing(db.connect(db_path)) as conn:
        project = db.insert(conn, "projects", name="p", created_at=T)
        session = db.insert(conn, "sessions", project_id=project, kind="chat", created_at=T)
        db.insert(conn, "tasks", session_id=session, position=1, created_at=T, updated_at=T)
        with pytest.raises(sqlite3.IntegrityError):
            db.insert(conn, table, **values)


def test_a_session_kind_and_external_id_are_unique(db_path):
    # source: docs/specs/server-skeleton-B.md "Data model" -- UNIQUE (kind, external_id)
    db.migrate(db_path)
    with closing(db.connect(db_path)) as conn:
        db.insert(conn, "sessions", kind="chat", external_id="u", created_at=T)
        db.insert(conn, "sessions", kind="claude_code", external_id="u", created_at=T)
        with pytest.raises(sqlite3.IntegrityError):
            db.insert(conn, "sessions", kind="chat", external_id="u", created_at=T)


def test_a_tag_kind_and_name_are_unique(db_path):
    # source: docs/specs/server-skeleton-B.md "Data model" -- tags UNIQUE (kind, name)
    db.migrate(db_path)
    with closing(db.connect(db_path)) as conn:
        db.insert(conn, "tags", kind="place", name="home", created_at=T)
        db.insert(conn, "tags", kind="condition", name="home", created_at=T)
        with pytest.raises(sqlite3.IntegrityError):
            db.insert(conn, "tags", kind="place", name="home", created_at=T)


@pytest.fixture
def world(db_path):
    """Tasks A (with action, condition, edge to B), B, C (continues to D), D, E
    (its action is answered), and F, unrelated to everything, whose rows must
    survive every delete below."""
    db.migrate(db_path)
    conn = db.connect(db_path)
    ids = {}
    project = db.insert(conn, "projects", name="p", created_at=T)
    session = db.insert(conn, "sessions", project_id=project, kind="chat", created_at=T)
    tag = db.insert(conn, "tags", kind="condition", name="offline", created_at=T)

    def task(name, **extra):
        ids[name] = db.insert(conn, "tasks", session_id=session, position=len(ids) + 1,
                              name=name, created_at=T, updated_at=T, **extra)

    task("B")
    task("D")
    for name in "ACEF":
        task(name, **({"continue_to_task_id": ids["D"]} if name == "C" else {}))
    for name in "AEF":
        ids["act" + name] = db.insert(conn, "actions", task_id=ids[name], position=1,
                                      type="gate", created_at=T, updated_at=T)
    for name in "AF":
        db.insert(conn, "task_conditions", task_id=ids[name], tag_id=tag)
    db.insert(conn, "task_dependencies", task_id=ids["A"], depends_on_task_id=ids["B"])
    db.insert(conn, "task_dependencies", task_id=ids["F"], depends_on_task_id=ids["B"])
    db.insert(conn, "answers", action_id=ids["actE"], payload="{}", created_at=T)
    yield conn, ids
    conn.close()


def _count(conn, table, **where):
    clause = " AND ".join(f"{k} = ?" for k in where) or "1"
    return conn.execute(f"SELECT COUNT(*) FROM {table} WHERE {clause}", tuple(where.values())).fetchone()[0]


def test_deleting_an_unstarted_task_removes_it_and_what_hangs_off_it(world):
    # source: docs/specs/server-skeleton-B.md "Tests" -- an unstarted task really is deleted, with its actions, conditions and own edges
    conn, ids = world
    conn.execute("DELETE FROM tasks WHERE id = ?", (ids["A"],))
    assert _count(conn, "tasks", id=ids["A"]) == 0
    assert _count(conn, "actions", task_id=ids["A"]) == 0
    assert _count(conn, "task_conditions", task_id=ids["A"]) == 0
    assert _count(conn, "task_dependencies", task_id=ids["A"]) == 0
    # F's rows, and B (A's target), are untouched.
    assert _count(conn, "actions", task_id=ids["F"]) == 1
    assert _count(conn, "task_conditions", task_id=ids["F"]) == 1
    assert _count(conn, "task_dependencies", task_id=ids["F"]) == 1
    assert _count(conn, "tasks", id=ids["B"]) == 1


def test_deleting_a_task_another_depends_on_fails(world):
    # source: docs/specs/server-skeleton-B.md "What deleted means" -- a hard error from the database
    conn, ids = world
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("DELETE FROM tasks WHERE id = ?", (ids["B"],))
    assert _count(conn, "tasks", id=ids["B"]) == 1
    assert _count(conn, "task_dependencies") == 2


def test_deleting_a_task_another_continues_to_fails(world):
    # source: docs/specs/server-skeleton-B.md "What deleted means" -- continue-to is RESTRICT too
    conn, ids = world
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("DELETE FROM tasks WHERE id = ?", (ids["D"],))
    assert _count(conn, "tasks", id=ids["D"]) == 1


def test_deleting_a_task_whose_action_has_an_answer_fails(world):
    # source: docs/specs/server-skeleton-B.md "Tests" -- a task with any answer can't be deleted
    conn, ids = world
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("DELETE FROM tasks WHERE id = ?", (ids["E"],))
    assert _count(conn, "tasks", id=ids["E"]) == 1
    assert _count(conn, "actions", task_id=ids["E"]) == 1
    assert _count(conn, "answers") == 1


def test_a_task_cannot_depend_on_itself(world):
    # source: docs/specs/server-skeleton-B.md "Data model" -- CHECK the two differ
    conn, ids = world
    with pytest.raises(sqlite3.IntegrityError):
        db.insert(conn, "task_dependencies", task_id=ids["C"], depends_on_task_id=ids["C"])


def test_migration_3_keeps_what_migration_2_left_and_adds_the_session_columns(db_path):
    # source: docs/specs/plugin-skeleton-C.md "Schema (migration 3)" -- a deployed database at version 2 gains the columns, and its rows survive
    conn = db.connect(db_path)
    for number in (1, 2):
        conn.executescript(f"BEGIN;\n{db.MIGRATIONS[number - 1]}\nPRAGMA user_version = {number};\nCOMMIT;")
    project = db.insert(conn, "projects", name="Old", created_at=T)
    db.insert(conn, "sessions", project_id=project, kind="chat", external_id="c", created_at=T)
    conn.close()
    assert db.migrate(db_path) == [3]
    with closing(db.connect(db_path)) as conn:
        (old,) = conn.execute("SELECT * FROM projects").fetchall()
        (session,) = conn.execute("SELECT * FROM sessions").fetchall()
    assert (old["name"], old["identity"], old["created_by_token_id"]) == ("Old", None, None)
    assert [session[k] for k in ("state", "state_at", "last_event_at", "present_at",
                                 "first_prompt", "created_by_token_id")] == [None] * 6


def test_a_project_identity_is_unique_but_projects_without_one_are_not(db_path):
    # source: docs/specs/plugin-skeleton-C.md "Schema (migration 3)" -- identity unique where not null, through a unique index
    db.migrate(db_path)
    with closing(db.connect(db_path)) as conn:
        db.insert(conn, "projects", name="A", created_at=T, identity="git:h/a")
        db.insert(conn, "projects", name="B", created_at=T)
        db.insert(conn, "projects", name="C", created_at=T)
        with pytest.raises(sqlite3.IntegrityError):
            db.insert(conn, "projects", name="Again", created_at=T, identity="git:h/a")


def test_a_session_state_outside_the_four_is_rejected(db_path):
    # source: docs/specs/plugin-skeleton-C.md "Schema (migration 3)" -- state: null, or one of working, waiting, needs_permission, ended, by CHECK
    db.migrate(db_path)
    with closing(db.connect(db_path)) as conn:
        for number, state in enumerate(("working", "waiting", "needs_permission", "ended", None)):
            db.insert(conn, "sessions", kind="claude_code", external_id=f"s{number}",
                      created_at=T, state=state)
        with pytest.raises(sqlite3.IntegrityError):
            db.insert(conn, "sessions", kind="claude_code", external_id="bad", created_at=T,
                      state="idle")


def test_the_event_lookups_and_makers_find_what_is_already_there(db_path):
    # source: characterization -- find_session matches Claude Code sessions only; ensure_project and ensure_session return the row that already exists (the loser of a race), never another id
    db.migrate(db_path)
    with closing(db.connect(db_path)) as conn:
        for name in ("A", "B"):
            db.insert(conn, "projects", name=name, created_at=T)
        made = db.ensure_project(conn, "git:h/a", "A", None)
        # Another insert in between, so a stale "last row id" can't pass for the answer.
        db.insert(conn, "sessions", kind="chat", external_id="same", created_at=T)
        assert db.find_session(conn, "same") is None
        assert db.ensure_project(conn, "git:h/a", "Other", None) == made == 3
        session = db.ensure_session(conn, "same", made, "m", "f", "s", "t", None)
        db.insert(conn, "projects", name="C", created_at=T)
        assert db.ensure_session(conn, "same", None, "m2", None, None, None, None) == session
        assert db.find_session(conn, "same")["id"] == session
        assert conn.execute("SELECT name FROM projects WHERE id = ?", (made,)).fetchone()[0] == "A"
