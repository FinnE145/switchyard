from contextlib import closing

import pytest

from server import db

Z = "Z"


@pytest.fixture
def world(dev_client, db_path):
    """Names and orders are chosen to disagree with every fallback ordering:
    id order is never name order, newest-first, position order or time order."""
    conn = db.connect(db_path)
    ins = lambda table, **v: db.insert(conn, table, **v)  # noqa: E731
    w = {}
    w["zeta"] = ins("projects", name="Zeta", created_at="2026-01-01T00:00:00Z")
    w["alpha"] = ins("projects", name="alpha", created_at="2026-01-02T00:00:00Z",
                     shelved_at="2026-02-01T00:00:00Z")
    w["gone"] = ins("projects", name="Aardvark hidden", created_at="2026-01-03T00:00:00Z",
                    hidden_at="2026-02-02T00:00:00Z")
    # Lower id, newer: newest-first is not id-descending.
    w["new"] = ins("sessions", project_id=w["zeta"], kind="claude_code", external_id="cc-new",
                   machine="fe-pro", folder="~/switchyard", surface="desktop", title="New",
                   created_at="2026-03-01T00:00:00Z")
    w["old"] = ins("sessions", project_id=w["zeta"], kind="chat", external_id="https://c/1",
                   title="Old", created_at="2026-02-01T00:00:00Z")
    w["shid"] = ins("sessions", project_id=w["zeta"], kind="chat", external_id="h",
                    title="Hidden", created_at="2026-04-01T00:00:00Z",
                    hidden_at="2026-04-02T00:00:00Z")
    w["loose"] = ins("sessions", kind="claude_code", external_id="loose", title="Loose",
                     created_at="2026-05-01T00:00:00Z")
    home = ins("tags", kind="place", name="home", standard=1, created_at="2026-01-01T00:00:00Z")
    zz = ins("tags", kind="condition", name="zz condition", created_at="2026-01-01T00:00:00Z")
    aa = ins("tags", kind="condition", name="aa condition", created_at="2026-01-01T00:00:00Z")

    def task(key, position, **extra):
        w[key] = ins("tasks", session_id=w["new"], position=position, name=key,
                     created_at="2026-03-02T00:00:00Z", updated_at="2026-03-03T00:00:00Z", **extra)

    task("c", 3, draft=1)
    task("a", 1, scope="verify", description="d", hands_on_minutes=4, background_minutes=9,
         place_tag_id=home, links='["docs/x.md"]', done_at="2026-03-04T00:00:00Z")
    task("hidden", 2, hidden_at="2026-03-05T00:00:00Z")
    task("b", 2, superseded_at="2026-03-06T00:00:00Z")
    # c and a get ids 1 and 2 and sort by position; b continues to c, depends on a and c.
    conn.execute("UPDATE tasks SET continue_to_task_id = ? WHERE id = ?", (w["c"], w["b"]))
    ins("task_dependencies", task_id=w["b"], depends_on_task_id=w["c"])
    ins("task_dependencies", task_id=w["b"], depends_on_task_id=w["a"])
    ins("task_conditions", task_id=w["a"], tag_id=zz)
    ins("task_conditions", task_id=w["a"], tag_id=aa)
    w["act2"] = ins("actions", task_id=w["a"], position=2, type="gate", payload='{"label": "Go"}',
                    created_at="2026-03-02T01:00:00Z", updated_at="2026-03-02T02:00:00Z")
    w["act1"] = ins("actions", task_id=w["a"], position=1, type="question",
                    payload='{"prompt": "Which?"}', links='["http://x"]',
                    created_at="2026-03-02T03:00:00Z", updated_at="2026-03-02T04:00:00Z",
                    superseded_at="2026-03-02T05:00:00Z")
    # The later answer has the lower id.
    ins("answers", action_id=w["act1"], payload='{"choice": "later"}',
        created_at="2026-03-07T00:00:00Z")
    ins("answers", action_id=w["act1"], payload='{"choice": "earlier"}',
        created_at="2026-03-06T00:00:00Z")
    conn.close()
    return w


def get(client, header, path):
    return client.get(path, headers=header)


def test_projects_list_hides_hidden_marks_shelved_and_sorts_by_name(dev_client, auth_header, world):
    # source: docs/specs/server-skeleton-B.md "Read API" -- /api/projects
    body = get(dev_client, auth_header, "/api/projects").json()
    assert body == {"projects": [
        {"id": world["alpha"], "name": "alpha", "created_at": "2026-01-02T00:00:00Z", "shelved": True},
        {"id": world["zeta"], "name": "Zeta", "created_at": "2026-01-01T00:00:00Z", "shelved": False},
    ]}


def test_a_project_has_its_visible_sessions_newest_first(dev_client, auth_header, world):
    # source: docs/specs/server-skeleton-B.md "Read API" -- /api/projects/{id}; docs/specs/plugin-skeleton-C.md "Reads" -- a session also carries state, times, first_prompt and activity (all empty for a session that sent no event)
    body = get(dev_client, auth_header, f"/api/projects/{world['zeta']}").json()
    empty = {"state": None, "state_at": None, "last_event_at": None, "present_at": None,
             "first_prompt": None, "activity": None}
    assert body["name"] == "Zeta" and body["shelved"] is False
    assert body["created_at"] == "2026-01-01T00:00:00Z"
    assert body["sessions"] == [
        {"id": world["new"], "kind": "claude_code", "external_id": "cc-new", "machine": "fe-pro",
         "folder": "~/switchyard", "surface": "desktop", "title": "New",
         "created_at": "2026-03-01T00:00:00Z", **empty},
        {"id": world["old"], "kind": "chat", "external_id": "https://c/1", "machine": None,
         "folder": None, "surface": None, "title": "Old", "created_at": "2026-02-01T00:00:00Z",
         **empty},
    ]


def test_a_shelved_project_is_served_and_a_hidden_or_missing_one_is_404(dev_client, auth_header, world):
    # source: docs/specs/server-skeleton-B.md "Read API" -- hidden things 404 by id, shelved ones don't
    assert get(dev_client, auth_header, f"/api/projects/{world['alpha']}").json()["shelved"] is True
    for project_id in (world["gone"], 9999):
        response = get(dev_client, auth_header, f"/api/projects/{project_id}")
        assert response.status_code == 404
        assert response.json() == {"error": "not found"}


def test_a_session_has_its_tasks_in_position_order_without_hidden_ones(dev_client, auth_header, world):
    # source: docs/specs/server-skeleton-B.md "Read API" -- /api/sessions/{id}
    body = get(dev_client, auth_header, f"/api/sessions/{world['new']}").json()
    assert body["title"] == "New" and body["project_id"] == world["zeta"]
    assert [t["name"] for t in body["tasks"]] == ["a", "b", "c"]
    assert [t["position"] for t in body["tasks"]] == [1, 2, 3]


def test_a_task_carries_every_field_the_spec_promises(dev_client, auth_header, world):
    # source: docs/specs/server-skeleton-B.md "Read API" -- every task column, place, conditions, depends_on, continue_to, actions
    tasks = get(dev_client, auth_header, f"/api/sessions/{world['new']}").json()["tasks"]
    a = tasks[0]
    assert a == {
        "id": world["a"], "session_id": world["new"], "position": 1, "name": "a",
        "description": "d", "scope": "verify", "hands_on_minutes": 4, "background_minutes": 9,
        "place": "home", "draft": False, "continue_to": None, "links": ["docs/x.md"],
        "created_at": "2026-03-02T00:00:00Z", "updated_at": "2026-03-03T00:00:00Z",
        "done_at": "2026-03-04T00:00:00Z", "superseded_at": None, "superseded": False,
        "conditions": ["aa condition", "zz condition"], "depends_on": [],
        "actions": a["actions"],
    }
    b, c = tasks[1], tasks[2]
    assert b["superseded"] is True and b["superseded_at"] == "2026-03-06T00:00:00Z"
    assert b["continue_to"] == world["c"]
    assert b["depends_on"] == sorted([world["a"], world["c"]])
    assert b["place"] is None and b["conditions"] == [] and b["links"] == []
    assert c["draft"] is True and c["done_at"] is None and c["name"] == "c"
    assert c["hands_on_minutes"] is None and c["actions"] == []


def test_actions_come_in_position_order_and_answers_in_time_order(dev_client, auth_header, world):
    # source: docs/specs/server-skeleton-B.md "Read API" -- actions in position order, answers in time order
    task = get(dev_client, auth_header, f"/api/sessions/{world['new']}").json()["tasks"][0]
    first, second = task["actions"]
    assert first == {
        "id": world["act1"], "position": 1, "type": "question", "payload": {"prompt": "Which?"},
        "links": ["http://x"], "created_at": "2026-03-02T03:00:00Z",
        "updated_at": "2026-03-02T04:00:00Z", "superseded_at": "2026-03-02T05:00:00Z",
        "superseded": True,
        "answers": [
            {"id": first["answers"][0]["id"], "payload": {"choice": "earlier"},
             "created_at": "2026-03-06T00:00:00Z"},
            {"id": first["answers"][1]["id"], "payload": {"choice": "later"},
             "created_at": "2026-03-07T00:00:00Z"},
        ],
    }
    assert first["answers"][0]["id"] > first["answers"][1]["id"]  # the fixture does disagree
    assert second["id"] == world["act2"] and second["type"] == "gate"
    assert second["payload"] == {"label": "Go"} and second["links"] == []
    assert second["superseded"] is False and second["answers"] == []


def test_a_hidden_session_is_absent_from_its_project_and_404_by_id(dev_client, auth_header, world):
    # source: docs/specs/server-skeleton-B.md "Read API" -- a hidden session is 404 even though its tasks exist
    ids = [s["id"] for s in get(dev_client, auth_header, f"/api/projects/{world['zeta']}").json()["sessions"]]
    assert world["shid"] not in ids
    assert get(dev_client, auth_header, f"/api/sessions/{world['shid']}").status_code == 404
    assert get(dev_client, auth_header, "/api/sessions/9999").status_code == 404


def test_a_session_without_a_project_is_served(dev_client, auth_header, world):
    # source: docs/specs/server-skeleton-B.md "Data model" -- project_id is nullable
    body = get(dev_client, auth_header, f"/api/sessions/{world['loose']}").json()
    assert body["project_id"] is None and body["tasks"] == [] and body["title"] == "Loose"


def test_ties_are_broken_by_id(dev_client, auth_header, db_path):
    # source: docs/specs/server-skeleton-B.md "Where the implementation departed" -- projects by name, then id; sessions and tasks the same way
    t = "2026-01-01T00:00:00Z"
    with closing(db.connect(db_path)) as conn:
        p1 = db.insert(conn, "projects", name="same", created_at=t)
        p2 = db.insert(conn, "projects", name="Same", created_at=t)
        s1 = db.insert(conn, "sessions", project_id=p1, kind="chat", external_id="1", created_at=t)
        s2 = db.insert(conn, "sessions", project_id=p1, kind="chat", external_id="2", created_at=t)
        k1 = db.insert(conn, "tasks", session_id=s1, position=1, created_at=t, updated_at=t)
        k2 = db.insert(conn, "tasks", session_id=s1, position=1, created_at=t, updated_at=t)
    projects = get(dev_client, auth_header, "/api/projects").json()["projects"]
    assert [p["id"] for p in projects] == [p1, p2]
    sessions = get(dev_client, auth_header, f"/api/projects/{p1}").json()["sessions"]
    assert [s["id"] for s in sessions] == [s2, s1]  # newest first: the later id is the newer
    tasks = get(dev_client, auth_header, f"/api/sessions/{s1}").json()["tasks"]
    assert [k["id"] for k in tasks] == [k1, k2]


def test_a_hidden_task_is_gone_even_when_every_task_is_hidden(dev_client, auth_header, db_path, world):
    # source: docs/specs/server-skeleton-B.md "Read API" -- hidden tasks are left out
    with closing(db.connect(db_path)) as conn:
        conn.execute("UPDATE tasks SET hidden_at = '2026-06-01T00:00:00Z'")
    body = get(dev_client, auth_header, f"/api/sessions/{world['new']}").json()
    assert body["tasks"] == []
