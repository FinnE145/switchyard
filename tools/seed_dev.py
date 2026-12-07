"""Fill a dev database with a small, varied sample so the read API can be seen.

Invariant: refuses any database path not under this checkout's `.dev/`, so it
can never touch production data (the server's database is the only real copy).
It writes only through server/db.py: its migrations and `insert`.

Usage: .venv/bin/python tools/seed_dev.py [.dev/switchyard-dev.db]
"""

import json
import os
import sys
from contextlib import closing

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from server import db  # noqa: E402

DEFAULT_PATH = os.path.join(ROOT, ".dev", "switchyard-dev.db")


def check_path(path, root=ROOT):
    """The resolved path, or ValueError if it isn't inside root/.dev."""
    dev_dir = os.path.realpath(os.path.join(root, ".dev"))
    resolved = os.path.realpath(path)
    # commonpath, not startswith: ".dev-other/x" must not pass for ".dev".
    if os.path.commonpath([dev_dir, resolved]) != dev_dir or resolved == dev_dir:
        raise ValueError(f"refusing {path}: the seed only writes under {dev_dir}")
    return resolved


def seed(path, root=ROOT):
    path = check_path(path, root)
    db.migrate(path)
    with closing(db.connect(path)) as conn:
        if db.project_count(conn):
            raise ValueError(f"{path} already has projects: delete it to reseed")
        _fill(conn)


def _fill(conn):
    t = "2026-12-01T15:00:00Z"
    ins = lambda table, **v: db.insert(conn, table, **v)  # noqa: E731

    main = ins("projects", name="Switchyard", created_at=t,
               identity="git:github.com/example-owner/switchyard")
    ins("projects", name="Shelved idea", created_at=t, shelved_at=t)
    ins("projects", name="Deleted from the shelf", created_at=t, hidden_at=t)

    s1 = ins("sessions", project_id=main, kind="claude_code", external_id="sample-1",
             machine="fe-pro", folder="~/switchyard", surface="desktop",
             title="Step B implement", created_at="2026-12-01T16:00:00Z",
             state="working", state_at="2026-12-01T16:30:00.000Z",
             last_event_at="2026-12-01T16:30:00.000Z", present_at="2026-12-01T16:30:00.000Z",
             first_prompt="/flow implement B")
    ins("sessions", project_id=main, kind="chat", external_id="https://claude.ai/chat/sample",
        title="Planning chat", created_at="2026-11-30T12:00:00Z")
    ins("sessions", project_id=main, kind="claude_code", external_id="sample-hidden",
        title="Hidden session", created_at=t, hidden_at=t)
    ins("sessions", kind="claude_code", external_id="sample-unmapped",
        title="Not mapped to a project yet", created_at=t, state="needs_permission",
        state_at="2026-12-01T15:00:00.000Z",
        last_event_at="2026-12-01T15:00:00.000Z")

    home = ins("tags", kind="place", name="home", standard=1, created_at=t)
    ins("tags", kind="place", name="makerspace", created_at=t)
    bt = ins("tags", kind="condition", name="bluetooth disconnected", created_at=t)

    # "Live checks" is created first so "Initial questions" can continue to it.
    second = ins("tasks", session_id=s1, position=2, name="Live checks", scope="verify",
                 hands_on_minutes=10, background_minutes=5, place_tag_id=home,
                 created_at=t, updated_at=t)
    first = ins("tasks", session_id=s1, position=1, name="Initial questions", scope="verify",
                hands_on_minutes=3, background_minutes=0, place_tag_id=home,
                continue_to_task_id=second,
                links=json.dumps(["docs/specs/server-skeleton-B.md"]),
                created_at=t, updated_at=t)
    ins("tasks", session_id=s1, position=3, name="Deploy", draft=1, created_at=t, updated_at=t)
    ins("tasks", session_id=s1, position=4, name="Scrapped plan", scope="verify",
        created_at=t, updated_at=t, superseded_at=t)
    ins("tasks", session_id=s1, position=5, name="Hidden task", created_at=t, updated_at=t,
        hidden_at=t)
    ins("tasks", session_id=s1, position=6, name="Done task", scope="implement",
        created_at=t, updated_at=t, done_at=t)
    db.insert(conn, "task_dependencies", task_id=second, depends_on_task_id=first)
    db.insert(conn, "task_conditions", task_id=second, tag_id=bt)

    for position, (kind, payload) in enumerate([
        ("question", {"prompt": "Which port?", "options": ["45651", "other"]}),
        ("command", {"command": "ls", "machine": "fe-pro", "risk": "low"}),
        ("gate", {"label": "Go ahead"}),
        ("check", {"items": ["The page loads"]}),
        ("open", {"reason": "Needs the session"}),
        ("start_session", {"prompt": "/flow verify"}),
        ("open_chat", {"url": "https://claude.ai/chat/sample"}),
    ], start=1):
        action = ins("actions", task_id=first, position=position, type=kind,
                     payload=json.dumps(payload), created_at=t, updated_at=t)
        if position == 1:
            ins("answers", action_id=action, payload=json.dumps({"choice": "45651"}),
                created_at="2026-12-01T16:05:00Z")


def main(argv):
    path = argv[1] if len(argv) > 1 else DEFAULT_PATH
    try:
        seed(path)
    except ValueError as err:
        print(err, file=sys.stderr)
        return 1
    print(f"seeded {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
