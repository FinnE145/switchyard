"""Machine tokens: making and listing them, their lifetime, and the permission
check, exercised end to end through the scratch test notes."""

import hashlib
import re
from contextlib import closing

import pytest

from helpers import db_conn, sign_up
from server import account, auth, db

DAY = 86400


@pytest.fixture
def world(clock, dev_client, outbox, db_path):
    """A signed-in browser, two visible projects, one hidden, and three notes
    that finn (no token) wrote."""
    sign_up(dev_client, outbox)
    with closing(db.connect(db_path)) as conn:
        ids = {name: db.insert(conn, "projects", name=name, created_at="2026-12-01T00:00:00Z",
                               **({"hidden_at": "2026-12-01T00:00:00Z"} if name == "Hidden" else {}))
               for name in ("Alpha", "Beta", "Hidden")}
        notes = {
            "alpha": db.insert_note(conn, "in alpha", ids["Alpha"], None),
            "beta": db.insert_note(conn, "in beta", ids["Beta"], None),
            "loose": db.insert_note(conn, "no project", None, None),
        }
    return dev_client, ids, notes


def _form(**fields):
    base = {"name": "laptop", "everything": "none", "projects": "none", "own": "none",
            "expiry": "never"}
    return {**base, **fields}


def _make(client, **fields):
    response = client.post("/account/tokens", data=_form(**fields))
    assert response.status_code == 200, response.text
    return re.search(r"<code>(sy_[^<]+)</code>", response.text).group(1)


def _bearer(raw):
    return {"Authorization": f"Bearer {raw}"}


def test_a_token_is_sy_plus_256_bits_shown_once_and_stored_only_as_a_hash(world, db_path):
    # source: docs/specs/login-O.md "Machine tokens" -- sy_ followed by 43 base64url characters, shown once, the database stores only its SHA-256
    client, _, _ = world
    page = client.post("/account/tokens", data=_form())
    raw = re.search(r"<code>(sy_[A-Za-z0-9_-]{43})</code>", page.text).group(1)
    assert "not shown again" in page.text
    with db_conn(db_path) as conn:
        assert raw not in "\n".join(conn.iterdump())
        assert [r[0] for r in conn.execute("SELECT token_hash FROM machine_tokens")] == [
            hashlib.sha256(raw.encode()).hexdigest()]
    assert raw not in client.get("/account/tokens").text
    assert raw not in client.get("/account").text
    assert client.get("/api/whoami", headers=_bearer(raw)).json()["kind"] == "machine"


def test_two_tokens_differ(world):
    # source: docs/specs/login-O.md "Machine tokens" -- 256 random bits
    client, _, _ = world
    assert _make(client) != _make(client)


def test_the_list_shows_name_permissions_created_expires_last_used_and_revoke(world, clock):
    # source: docs/specs/login-O.md "Machine tokens" -- listed with name, permissions, created, expires, last used and a Revoke button
    client, ids, _ = world
    raw = _make(client, name="build box", everything="read", projects="write", own="read",
                expiry="90", project=[str(ids["Alpha"])])
    page = client.get("/account/tokens").text
    assert "build box" in page
    assert "everything: read; projects: write (Alpha); own: read" in page
    assert "2026-12-02 12:00 UTC" in page                       # created
    assert "2027-03-02 12:00 UTC" in page                       # 90 days on
    assert "<td>never</td>" in page                             # never used yet
    assert ">Revoke<" in page
    clock.advance(10)
    client.get("/api/whoami", headers=_bearer(raw))
    assert "2026-12-02 12:00 UTC" in client.get("/account/tokens").text


@pytest.mark.parametrize("choice,days", [("never", None), ("30", 30), ("90", 90), ("365", 365)])
def test_the_expiry_is_chosen_when_the_token_is_made(world, db_path, choice, days):
    # source: docs/specs/login-O.md "Machine tokens" -- an expiry (never, 30, 90 or 365 days)
    client, _, _ = world
    _make(client, expiry=choice)
    with db_conn(db_path) as conn:
        expires = conn.execute("SELECT expires_at FROM machine_tokens").fetchone()[0]
    assert expires == (None if days is None else db.later(days * DAY))


def test_an_expired_token_is_refused_like_an_unknown_one(world, clock):
    # source: docs/specs/login-O.md "Machine tokens" -- revoked and expired tokens are refused like an unknown one
    client, _, _ = world
    raw = _make(client, everything="read", expiry="30")
    clock.advance(30 * DAY - 1)
    assert client.get("/api/whoami", headers=_bearer(raw)).status_code == 200
    clock.advance(2)
    expired = client.get("/api/whoami", headers=_bearer(raw))
    unknown = client.get("/api/whoami", headers=_bearer("sy_" + "x" * 43))
    assert (expired.status_code, expired.json()) == (unknown.status_code, unknown.json())
    assert expired.status_code == 401


def test_a_revoked_token_is_refused_like_an_unknown_one(world):
    # source: docs/specs/login-O.md "Machine tokens" -- revoked tokens are refused like an unknown one
    client, _, _ = world
    raw = _make(client, everything="read")
    assert client.get("/api/whoami", headers=_bearer(raw)).status_code == 200
    token_id = int(re.search(r"/account/tokens/(\d+)/revoke", client.get("/account/tokens").text
                             ).group(1))
    response = client.post(f"/account/tokens/{token_id}/revoke", follow_redirects=False)
    assert response.headers["location"] == "/account?msg=token_revoked"
    assert client.get("/api/whoami", headers=_bearer(raw)).status_code == 401
    assert "laptop" not in client.get("/account/tokens").text


def test_last_used_is_recorded_at_most_once_a_minute(world, clock, db_path):
    # source: docs/specs/login-O.md "Machine tokens" -- last used (updated at most once a minute)
    client, _, _ = world
    raw = _make(client, everything="read")

    def last_used():
        with db_conn(db_path) as conn:
            return conn.execute("SELECT last_used_at FROM machine_tokens").fetchone()[0]

    assert last_used() is None
    client.get("/api/whoami", headers=_bearer(raw))
    first = last_used()
    assert first == db.now()
    clock.advance(59)
    client.get("/api/whoami", headers=_bearer(raw))
    assert last_used() == first
    clock.advance(2)
    client.get("/api/whoami", headers=_bearer(raw))
    assert last_used() == db.now() != first


def test_the_form_refuses_what_it_cannot_make(world, db_path):
    # source: docs/specs/login-O.md "Machine tokens" -- a name, the permissions, an expiry; projects picked from those not hidden
    client, ids, _ = world
    bad = [
        _form(name=""), _form(name="   "), _form(name="x" * 101), _form(everything="admin"),
        _form(own="WRITE"), _form(expiry="forever"), _form(expiry="1"),
        _form(projects="read", project=["999"]), _form(projects="read", project=["abc"]),
        _form(projects="read", project=[str(ids["Hidden"])]),
        _form(projects="read", project=[str(ids["Alpha"]), "999"]),
    ]
    for data in bad:
        response = client.post("/account/tokens", data=data)
        assert response.status_code == 400, data
        assert "sy_" not in response.text
    with db_conn(db_path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM machine_tokens").fetchone()[0] == 0


def test_a_name_of_a_hundred_characters_is_fine(world):
    # source: docs/specs/login-O.md "Machine tokens" -- a name (bounded)
    client, _, _ = world
    assert _make(client, name="n" * 100, everything="read").startswith("sy_")


def test_only_projects_that_are_not_hidden_are_offered(world):
    # source: docs/specs/login-O.md "Machine tokens" -- chosen projects: picked from the projects not hidden
    client, ids, _ = world
    page = client.get("/account/tokens").text
    assert "Alpha" in page and "Beta" in page and "Hidden" not in page
    assert f'value="{ids["Alpha"]}"' in page and f'value="{ids["Hidden"]}"' not in page


def test_with_no_projects_chosen_projects_offers_none(dev_client, outbox):
    # source: docs/specs/login-O.md "Machine tokens" -- until step C, "chosen projects" offers none
    sign_up(dev_client, outbox)
    page = dev_client.get("/account/tokens").text
    assert "<fieldset>" not in page and "Chosen projects" in page


def test_a_token_is_never_edited(dev_client):
    # source: docs/specs/login-O.md "Machine tokens" -- tokens are never edited: to change one, make a new one and revoke the old
    methods = {m for r in dev_client.app.routes if hasattr(r, "methods")
               and "/account/tokens" in r.path for m in r.methods}
    assert methods <= {"GET", "POST"}


def test_the_security_email_names_the_new_token(world, outbox):
    # source: docs/specs/login-O.md "Mail" -- security emails: a machine token made
    from helpers import outbox_mails
    client, _, _ = world
    _make(client, name="build box", everything="read")
    to, subject, body = outbox_mails(outbox)[-1]
    assert subject == "Switchyard security" and "A machine token was made: build box" in body


# -- the permission check, end to end ---------------------------------------

def _post(client, raw, body, project_id=None):
    return client.post("/api/test-notes", json={"body": body, "project_id": project_id},
                       headers=_bearer(raw))


def _visible(client, raw):
    return {n["body"] for n in client.get("/api/test-notes", headers=_bearer(raw)
                                          ).json()["notes"]}


def _delete(client, raw, note_id):
    return client.delete(f"/api/test-notes/{note_id}", headers=_bearer(raw)).status_code


# (everything, projects, own, which projects) -> what it reads, where it may create, what it may delete.
#: `reads` are the notes finn wrote (alpha, beta, loose) that it can see; `create` where a POST
#: succeeds (an "alpha"/"beta" project, or "loose" for no project); `delete` the status of
#: deleting each of finn's notes.
CASES = [
    ("none", "none", "none", [], set(), set(), {"alpha": 404, "beta": 404, "loose": 404}),
    ("read", "none", "none", [], {"alpha", "beta", "loose"}, set(),
     {"alpha": 403, "beta": 403, "loose": 403}),
    ("write", "none", "none", [], {"alpha", "beta", "loose"}, {"alpha", "beta", "loose"},
     {"alpha": 204, "beta": 204, "loose": 204}),
    ("none", "read", "none", ["Alpha"], {"alpha"}, set(),
     {"alpha": 403, "beta": 404, "loose": 404}),
    ("none", "write", "none", ["Alpha"], {"alpha"}, {"alpha", "loose"},
     {"alpha": 204, "beta": 404, "loose": 404}),
    ("none", "none", "read", [], set(), set(), {"alpha": 404, "beta": 404, "loose": 404}),
    ("none", "none", "write", [], set(), {"loose"}, {"alpha": 404, "beta": 404, "loose": 404}),
    ("read", "write", "none", ["Alpha"], {"alpha", "beta", "loose"}, {"alpha", "loose"},
     {"alpha": 204, "beta": 403, "loose": 403}),
    ("none", "write", "write", ["Alpha"], {"alpha"}, {"alpha", "loose"},
     {"alpha": 204, "beta": 404, "loose": 404}),
    ("read", "none", "write", [], {"alpha", "beta", "loose"}, {"loose"},
     {"alpha": 403, "beta": 403, "loose": 403}),
    ("none", "write", "none", ["Alpha", "Beta"], {"alpha", "beta"}, {"alpha", "beta", "loose"},
     {"alpha": 204, "beta": 204, "loose": 404}),
]


@pytest.mark.parametrize("everything,projects,own,chosen,reads,creates,deletes", CASES)
def test_the_union_of_a_tokens_areas_decides_exactly_what_it_may_do(
        world, everything, projects, own, chosen, reads, creates, deletes):
    # source: docs/specs/login-O.md "Machine tokens" / "Tests" -- a token may do something if any area allows it; read and write exactly where an area says, the union of two
    client, ids, notes = world
    labels = {"in alpha": "alpha", "in beta": "beta", "no project": "loose"}
    where = {"alpha": ids["Alpha"], "beta": ids["Beta"], "loose": None}

    def make():
        return _make(client, everything=everything, projects=projects, own=own,
                     project=[str(ids[name]) for name in chosen])

    raw = make()
    assert {labels[b] for b in _visible(client, raw) if b in labels} == reads
    for label, project in where.items():
        status = _post(client, raw, f"new in {label}", project).status_code
        assert status == (201 if label in creates else 403), (label, status)
    for label, note_id in notes.items():
        fresh = make()          # one token per delete, so an earlier delete can't hide a later one
        assert _delete(client, fresh, note_id) == deletes[label], label
        # (the note is deleted when the status is 204; put it back for the next row)
        with closing(db.connect(client.app.state.db_path)) as conn:
            if db.get_note(conn, note_id) is None:
                notes[label] = db.insert_note(conn, f"back {label}", where[label], None)


def test_a_token_reads_and_deletes_what_it_created_through_its_own_area(world):
    # source: docs/specs/login-O.md "Machine tokens" -- only what this token created: reads and writes its own, and may create new things
    client, ids, _ = world
    mine, other = _make(client, own="write"), _make(client, name="other", own="write")
    made = _post(client, mine, "my note").json()
    assert made["created_by_token"] == "laptop" and made["project_id"] is None
    assert _visible(client, mine) == {"my note"}
    assert _visible(client, other) == set()
    assert _delete(client, other, made["id"]) == 404
    assert _delete(client, mine, made["id"]) == 204
    assert _visible(client, mine) == set()


def test_a_read_only_own_token_cannot_create_or_delete(world):
    # source: docs/specs/login-O.md "Machine tokens" -- none, read or write: write includes read, read does not include write
    client, _, _ = world
    writer, reader = _make(client, own="write"), _make(client, name="r", own="read")
    note = _post(client, writer, "x").json()
    assert _post(client, reader, "y").status_code == 403
    assert _delete(client, reader, note["id"]) == 404


def test_finn_and_dev_may_do_everything_and_notes_carry_no_token(world, auth_header):
    # source: docs/specs/login-O.md "Principals" / "Test write endpoint" -- finn and dev pass every check; created_by_token is null for them
    client, ids, notes = world
    made = client.post("/api/test-notes", json={"body": "by finn", "project_id": ids["Beta"]})
    assert made.status_code == 201 and made.json()["created_by_token"] is None
    assert {n["body"] for n in client.get("/api/test-notes").json()["notes"]} == {
        "in alpha", "in beta", "no project", "by finn"}
    assert client.delete(f"/api/test-notes/{notes['alpha']}").status_code == 204
    dev = client.post("/api/test-notes", json={"body": "by dev", "project_id": None},
                      headers=auth_header)
    assert dev.status_code == 201 and dev.json()["created_by_token"] is None


def test_the_note_api_validates_its_input(world, auth_header):
    # source: docs/specs/login-O.md "Test write endpoint" -- body at most 10,000 characters; a project that doesn't exist or is hidden is 404
    client, ids, _ = world
    ok = client.post("/api/test-notes", json={"body": "x" * 10000, "project_id": None})
    assert ok.status_code == 201
    for payload in ({"body": "x" * 10001}, {"project_id": None}, {"body": 5},
                    {"body": "x", "project_id": "1"}, {"body": "x", "project_id": True},
                    {"body": "x", "project_id": 1.5}, ["body"]):
        response = client.post("/api/test-notes", json=payload)
        assert (response.status_code, response.json()) == (422, {"error": "invalid request"}), payload
    for project in (999, ids["Hidden"]):
        response = client.post("/api/test-notes", json={"body": "x", "project_id": project})
        assert response.status_code == 404
    assert client.post("/api/test-notes", content=b"not json",
                       headers={"Content-Type": "application/json"}).status_code == 422
    assert client.delete("/api/test-notes/9999").status_code == 404


def test_a_note_has_the_documented_shape(world):
    # source: docs/specs/login-O.md "Test write endpoint" -- each {id, body, project_id, created_by_token, created_at}
    client, ids, _ = world
    made = client.post("/api/test-notes", json={"body": "shape", "project_id": ids["Alpha"]})
    assert made.status_code == 201
    assert made.json() == {"id": made.json()["id"], "body": "shape", "project_id": ids["Alpha"],
                           "created_by_token": None, "created_at": "2026-12-02T12:00:00Z"}
    listed = client.get("/api/test-notes").json()
    assert set(listed) == {"notes"} and made.json() in listed["notes"]


def test_allowed_is_the_check_and_unknown_principals_get_nothing():
    # source: docs/specs/login-O.md "Machine tokens" -- auth.allowed(principal, need, project_id, created_by_token_id)
    nobody = auth.Principal("something-else")
    assert auth.allowed(nobody, "read", 1, 1) is False
    assert auth.allowed_anywhere(nobody, "read") is False
    token = auth.Principal("machine", token_id=7, level_projects="read", project_ids=(3,))
    assert auth.allowed(token, "read", 3, None) is True
    assert auth.allowed(token, "read", 4, None) is False
    assert auth.allowed(token, "write", 3, None) is False
    assert auth.allowed(token, "read", None, None) is False
    assert auth.allowed_anywhere(token, "read") and not auth.allowed_anywhere(token, "write")


def test_dev_reads_and_deletes_every_note_through_the_check(world, auth_header):
    # source: docs/specs/login-O.md "Machine tokens" -- `finn` and `dev` pass every check
    client, ids, notes = world
    dev = client.get("/api/test-notes", headers=auth_header).json()["notes"]
    assert {n["body"] for n in dev} == {"in alpha", "in beta", "no project"}
    assert client.delete(f"/api/test-notes/{notes['beta']}", headers=auth_header).status_code == 204


@pytest.mark.parametrize("level,need,allowed", [
    ("read", "read", True), ("read", "write", False), ("write", "write", True), ("none", "read", False)])
def test_the_own_area_allows_exactly_its_level_on_what_the_token_made(level, need, allowed):
    # source: docs/specs/login-O.md "Machine tokens" -- each area none, read or write (write includes read); only what this token created
    token = auth.Principal("machine", token_id=5, level_own=level)
    assert auth.allowed(token, need, None, 5) is allowed
    assert auth.allowed(token, need, None, 6) is False


def test_projects_ticked_for_a_token_without_the_projects_area_are_not_kept(world):
    # source: docs/specs/login-O.md "Machine tokens" -- chosen projects is an area of its own; a token's access never widens after it is made
    client, ids, notes = world
    raw = _make(client, everything="read", projects="none", project=[str(ids["Alpha"])])
    assert client.get("/api/whoami", headers=_bearer(raw)).json()["permissions"]["project_ids"] == []


# -- step B's read routes, through the same check -----------------------------

def _b_world(world, db_path):
    client, ids, notes = world
    with closing(db.connect(db_path)) as conn:
        sessions = {
            "alpha": db.insert(conn, "sessions", project_id=ids["Alpha"], kind="claude_code",
                               external_id="s-alpha", created_at="2026-12-01T00:00:00Z"),
            "beta": db.insert(conn, "sessions", project_id=ids["Beta"], kind="claude_code",
                              external_id="s-beta", created_at="2026-12-01T00:00:00Z"),
            "loose": db.insert(conn, "sessions", project_id=None, kind="chat",
                               external_id="s-loose", created_at="2026-12-01T00:00:00Z"),
        }
    return client, ids, sessions


@pytest.mark.parametrize("everything,projects,own,chosen,listed", [
    ("none", "none", "none", [], set()),
    ("none", "none", "write", [], set()),
    ("read", "none", "none", [], {"Alpha", "Beta"}),
    ("none", "read", "none", ["Alpha"], {"Alpha"}),
    ("none", "write", "none", ["Alpha", "Beta"], {"Alpha", "Beta"}),
])
def test_a_token_reads_only_the_projects_and_sessions_its_permissions_reach(
        world, db_path, everything, projects, own, chosen, listed):
    # source: docs/specs/login-O.md "Principals" -- a machine token reads and writes what its permissions allow; a token may do something if any area allows it
    client, ids, sessions = _b_world(world, db_path)
    raw = _make(client, everything=everything, projects=projects, own=own,
                project=[str(ids[name]) for name in chosen])
    head = _bearer(raw)
    assert {p["name"] for p in client.get("/api/projects", headers=head).json()["projects"]} == listed
    for name in ("Alpha", "Beta"):
        want = 200 if name in listed else 404
        assert client.get(f"/api/projects/{ids[name]}", headers=head).status_code == want, name
        session = sessions[name.lower()]
        assert client.get(f"/api/sessions/{session}", headers=head).status_code == want, name
    # A session in no project is reached only through the everything area.
    loose = client.get(f"/api/sessions/{sessions['loose']}", headers=head).status_code
    assert loose == (200 if everything != "none" else 404)


def test_what_a_token_cannot_read_answers_like_what_does_not_exist(world, db_path):
    # source: docs/specs/login-O.md "Test write endpoint" -- 404 if it can't be read
    client, ids, sessions = _b_world(world, db_path)
    raw = _make(client, projects="read", project=[str(ids["Alpha"])])
    unreadable = client.get(f"/api/projects/{ids['Beta']}", headers=_bearer(raw))
    absent = client.get("/api/projects/99999", headers=_bearer(raw))
    assert (unreadable.status_code, unreadable.json()) == (absent.status_code, absent.json())


def test_finn_and_dev_still_read_every_project(world, db_path, auth_header):
    # source: docs/specs/login-O.md "Machine tokens" -- `finn` and `dev` pass every check
    client, ids, sessions = _b_world(world, db_path)
    for headers in ({}, auth_header):
        assert {p["name"] for p in client.get("/api/projects", headers=headers).json()["projects"]
                } == {"Alpha", "Beta"}
        assert client.get(f"/api/sessions/{sessions['loose']}", headers=headers).status_code == 200
