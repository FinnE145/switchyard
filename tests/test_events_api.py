"""POST /api/events: registration, state, presence, permissions, the shelved
and hidden rules, and activity kept in memory only (docs/specs/plugin-skeleton-C.md)."""

import json
from contextlib import closing

import pytest

from server import account, db, events

T0 = "2026-12-02T12:00:00.000Z"
PROJECT = {"identity": "git:github.com/owner/repo", "name": "Repo"}
SECRET_LABEL = "label-sentinel-4417"
SECRET_LINE = "line-sentinel-9032"


@pytest.fixture
def server(clock, dev_client, db_path, auth_header):
    return dev_client


def lasting(event, session="s1", at=T0, project=PROJECT, **extra):
    body = {"event": event, "session_id": session, "at": at, "machine": "fe-pro",
            "surface": "cli", "folder": "/home/a/repo", "project": project}
    return {**body, **extra}


def send(client, body, headers):
    return client.post("/api/events", json=body, headers=headers)


def token(db_path, everything="write", projects="none", own="none", project_ids=(), name="t"):
    with closing(db.connect(db_path)) as conn:
        raw = account.make_token(conn, name, everything, projects, own, None, list(project_ids))
    return {"Authorization": f"Bearer {raw}"}


def rows(db_path, sql, *args):
    with closing(db.connect(db_path)) as conn:
        return [dict(r) for r in conn.execute(sql, args).fetchall()]


def session_row(db_path, external_id="s1"):
    return rows(db_path, "SELECT * FROM sessions WHERE external_id = ?", external_id)[0]


def counts(db_path):
    return (rows(db_path, "SELECT COUNT(*) AS n FROM sessions")[0]["n"],
            rows(db_path, "SELECT COUNT(*) AS n FROM projects")[0]["n"])


# -- registration ---------------------------------------------------------------

def test_the_first_lasting_event_creates_the_session_and_project_with_the_creator_token(
        server, db_path):
    # source: docs/specs/plugin-skeleton-C.md Tests "Registration" -- the first lasting event creates the session and its project with the creator token
    headers = token(db_path, name="fe-pro machine")
    response = send(server, lasting("session_start", title="My session"), headers)
    assert response.status_code == 204 and response.content == b""
    token_id = rows(db_path, "SELECT id FROM machine_tokens")[0]["id"]
    (project,) = rows(db_path, "SELECT * FROM projects")
    assert (project["name"], project["identity"], project["created_by_token_id"]) == (
        "Repo", "git:github.com/owner/repo", token_id)
    session = session_row(db_path)
    assert (session["project_id"], session["kind"], session["machine"], session["folder"],
            session["surface"], session["title"], session["created_by_token_id"]) == (
        project["id"], "claude_code", "fe-pro", "/home/a/repo", "cli", "My session", token_id)
    # The server stamps created_at itself, in whole seconds; event times carry milliseconds.
    assert session["created_at"] == "2026-12-02T12:00:00Z"


def test_a_second_machine_with_the_same_identity_reuses_the_project(server, db_path):
    # source: docs/specs/plugin-skeleton-C.md Tests "Registration" -- a second machine's event with the same identity reuses the project
    first, second = token(db_path, name="a"), token(db_path, name="b")
    send(server, lasting("session_start", session="s1", machine="fe-pro"), first)
    other = {**lasting("session_start", session="s2", machine="G14"),
             "project": {"identity": PROJECT["identity"], "name": "A Different Name"}}
    assert send(server, other, second).status_code == 204
    (project,) = rows(db_path, "SELECT * FROM projects")
    assert project["name"] == "Repo"  # whatever the first one called it
    assert [r["project_id"] for r in rows(db_path, "SELECT project_id FROM sessions")] == [
        project["id"], project["id"]]


def test_a_null_project_makes_a_session_with_no_project(server, db_path):
    # source: docs/specs/plugin-skeleton-C.md "The server" Lasting events 1 -- project null -> no project
    assert send(server, lasting("session_start", project=None),
                token(db_path)).status_code == 204
    assert session_row(db_path)["project_id"] is None
    assert counts(db_path) == (1, 0)


def test_an_activity_event_for_an_unknown_session_creates_nothing(server, db_path):
    # source: docs/specs/plugin-skeleton-C.md Tests "Registration" -- an activity event for an unknown session creates nothing
    headers = token(db_path)
    for body in ({"event": "tool_start", "session_id": "nope", "at": T0, "tool": "Bash",
                  "label": "x"},
                 {"event": "tool_end", "session_id": "nope", "at": T0, "tool": "Bash"},
                 {"event": "line", "session_id": "nope", "at": T0, "text": "hello"}):
        assert send(server, body, headers).status_code == 204
    assert counts(db_path) == (0, 0)


def test_an_existing_session_keeps_its_project_machine_and_folder(server, db_path):
    # source: docs/specs/plugin-skeleton-C.md "The server" Lasting events 3 -- an existing session keeps its project, machine and folder; later events update surface and title
    headers = token(db_path)
    send(server, lasting("session_start", title="First"), headers)
    send(server, lasting("prompt", at="2026-12-02T12:01:00.000Z", machine="G14", folder="/elsewhere",
                         surface="claude-desktop", title="Second",
                         project={"identity": "git:github.com/o/other", "name": "Other"},
                         prompt_line="hi"), headers)
    session = session_row(db_path)
    assert (session["machine"], session["folder"], session["surface"], session["title"]) == (
        "fe-pro", "/home/a/repo", "claude-desktop", "Second")
    assert counts(db_path) == (1, 1)
    # An event without a title keeps the one the session has.
    send(server, lasting("stop", at="2026-12-02T12:02:00.000Z", background=0), headers)
    assert session_row(db_path)["title"] == "Second"


def test_an_empty_registration_string_counts_as_not_sent(server, db_path):
    # source: docs/specs/plugin-skeleton-C.md "Where the implementation departed" -- empty registration strings (title, surface, machine, folder) count as not sent, so an empty title can't erase a real one
    headers = token(db_path)
    send(server, lasting("session_start", title="Real"), headers)
    send(server, lasting("stop", at="2026-12-02T12:01:00.000Z", background=0, title="", surface=""),
         headers)
    row = session_row(db_path)
    assert (row["title"], row["surface"]) == ("Real", "cli")
    send(server, lasting("session_start", session="s2", machine="", folder="", surface="",
                         title=""), headers)
    row = session_row(db_path, "s2")
    assert [row[k] for k in ("machine", "folder", "surface", "title")] == [None] * 4


# -- permissions ----------------------------------------------------------------

def test_an_own_area_token_is_refused_on_a_project_another_token_created(server, db_path):
    # source: docs/specs/plugin-skeleton-C.md Tests "Permissions" -- a token with only the own area gets 403 on a project another token created, and nothing is written
    owner = token(db_path, name="owner")
    send(server, lasting("session_start", session="s1"), owner)
    own_only = token(db_path, everything="none", own="write", name="own only")
    before = counts(db_path)
    response = send(server, lasting("session_start", session="s2"), own_only)
    assert response.status_code == 403 and response.json() == {"error": "forbidden"}
    assert counts(db_path) == before
    # The same token may write the sessions of a project it made itself.
    mine = {"identity": "git:github.com/o/mine", "name": "Mine"}
    assert send(server, lasting("session_start", session="s3", project=mine),
                own_only).status_code == 204
    assert send(server, lasting("prompt", session="s3", project=mine, prompt_line="x"),
                own_only).status_code == 204


def test_an_everything_write_token_may_write_a_project_another_token_created(server, db_path):
    # source: docs/specs/plugin-skeleton-C.md Tests "Permissions" -- everything: write succeeds
    send(server, lasting("session_start", session="s1"), token(db_path, name="a"))
    assert send(server, lasting("session_start", session="s2"),
                token(db_path, name="b")).status_code == 204
    assert counts(db_path) == (2, 1)


@pytest.mark.parametrize("levels", [
    {"everything": "read"}, {"everything": "none"},
    {"everything": "none", "projects": "read", "own": "read"}])
def test_a_token_with_no_write_anywhere_cannot_create_a_project(server, db_path, levels):
    # source: docs/specs/plugin-skeleton-C.md Tests "Permissions" -- a token with no write anywhere can't create a project
    response = send(server, lasting("session_start"), token(db_path, **levels))
    assert response.status_code == 403
    assert counts(db_path) == (0, 0)
    # Nor a session with no project.
    assert send(server, lasting("session_start", project=None),
                token(db_path, **levels)).status_code == 403
    assert counts(db_path) == (0, 0)


def test_a_projects_token_writes_only_the_projects_it_was_given(server, db_path):
    # source: docs/specs/plugin-skeleton-C.md "The server" Lasting events 2 -- adding a session to an existing project needs write on that project
    send(server, lasting("session_start", session="s1"), token(db_path, name="a"))
    project_id = rows(db_path, "SELECT id FROM projects")[0]["id"]
    elsewhere = token(db_path, everything="none", projects="write", project_ids=[], name="b")
    assert send(server, lasting("session_start", session="s2"), elsewhere).status_code == 403
    given = token(db_path, everything="none", projects="write", project_ids=[project_id],
                  name="c")
    assert send(server, lasting("session_start", session="s2"), given).status_code == 204
    # Existing session: the same check on its project.
    assert send(server, lasting("stop", session="s1", background=0), elsewhere).status_code == 403


def test_an_activity_event_needs_write_on_the_session(server, db_path):
    # source: docs/specs/plugin-skeleton-C.md "The server" Activity events -- they need the same write permission on the session
    send(server, lasting("session_start"), token(db_path, name="a"))
    reader = token(db_path, everything="read", name="r")
    body = {"event": "tool_start", "session_id": "s1", "at": T0, "tool": "Bash", "label": "x"}
    assert send(server, body, reader).status_code == 403
    session_id = session_row(db_path)["id"]
    assert server.app.state.activity.get(session_id) is None


def test_a_projectless_session_is_written_only_by_its_creator_through_the_own_area(
        server, db_path):
    # source: docs/specs/plugin-skeleton-C.md "The server" Lasting events 2 -- for a project-less session, its creator
    creator = token(db_path, everything="none", own="write", name="creator")
    send(server, lasting("session_start", project=None), creator)
    stranger = token(db_path, everything="none", own="write", name="stranger")
    assert send(server, lasting("stop", project=None, background=0),
                stranger).status_code == 403
    assert send(server, lasting("stop", project=None, background=0),
                creator).status_code == 204


def test_in_a_project_the_check_asks_about_the_projects_creator_not_the_sessions(
        server, db_path):
    # source: docs/specs/plugin-skeleton-C.md "The server" Lasting events 2 -- writing to an existing session needs write on its project (its id and creator)
    other = token(db_path, everything="none", own="write", name="other")
    mine = token(db_path, everything="none", own="write", name="mine")
    with closing(db.connect(db_path)) as conn:
        ids = {r["name"]: r["id"] for r in conn.execute("SELECT id, name FROM machine_tokens")}
        project = db.insert(conn, "projects", name="P", created_at=T0,
                            created_by_token_id=ids["other"], identity="git:h/p")
        db.insert(conn, "sessions", project_id=project, kind="claude_code", external_id="s1",
                  created_at=T0, created_by_token_id=ids["mine"])
    assert send(server, lasting("stop", project=None, background=0), mine).status_code == 403
    assert send(server, lasting("stop", project=None, background=0), other).status_code == 204


def test_the_first_prompt_ignores_an_empty_line_even_when_given_one_directly(server, db_path):
    # source: characterization -- the query itself never stores an empty first prompt, whatever called it
    send(server, lasting("session_start"), token(db_path))
    with closing(db.connect(db_path)) as conn:
        db.record_prompt(conn, session_row(db_path)["id"], T0, "")
    assert session_row(db_path)["first_prompt"] is None


def test_the_gate_refuses_an_event_without_a_token(server):
    # source: docs/specs/plugin-skeleton-C.md "POST /api/events" -- one endpoint behind the existing gate
    assert server.post("/api/events", json=lasting("session_start")).status_code == 401


# -- state, presence and order --------------------------------------------------

@pytest.mark.parametrize("event, extra, state", [
    ("session_start", {}, "waiting"),
    ("prompt", {"prompt_line": "go"}, "working"),
    ("wake", {}, "working"),
    ("stop", {"background": 0}, "waiting"),
    ("notification", {"notification_type": "permission_prompt"}, "needs_permission"),
    ("session_end", {}, "ended"),
    ("permission", {}, "needs_permission"),
    ("interrupt", {}, "waiting"),
])
def test_each_lasting_event_sets_its_state(server, db_path, event, extra, state):
    # source: docs/specs/plugin-skeleton-C.md "The server" Lasting events 4 -- the state table
    headers = token(db_path)
    # Start from a state the event must change (never the one it sets).
    send(server, lasting("session_start" if state != "waiting" else "prompt",
                         prompt_line="x"), headers)
    send(server, lasting(event, at="2026-12-02T12:05:00.000Z", **extra), headers)
    row = session_row(db_path)
    assert (row["state"], row["state_at"]) == (state, "2026-12-02T12:05:00.000Z")


@pytest.mark.parametrize("kind", ["idle_prompt", "auth_success", "", None])
def test_any_other_notification_leaves_the_state(server, db_path, kind):
    # source: docs/specs/plugin-skeleton-C.md "The server" Lasting events 4 -- notification, other types: no change
    headers = token(db_path)
    send(server, lasting("prompt", prompt_line="x"), headers)
    send(server, lasting("notification", at="2026-12-02T12:05:00.000Z", notification_type=kind),
         headers)
    row = session_row(db_path)
    assert (row["state"], row["state_at"]) == ("working", T0)
    assert row["last_event_at"] == "2026-12-02T12:05:00.000Z"


def test_an_older_stop_arriving_after_a_newer_prompt_leaves_working(server, db_path):
    # source: docs/specs/plugin-skeleton-C.md Tests "Order" -- an older stop arriving after a newer prompt leaves working
    headers = token(db_path)
    send(server, lasting("session_start", at="2026-12-02T11:00:00.000Z"), headers)
    send(server, lasting("prompt", at="2026-12-02T11:10:00.000Z", prompt_line="a"), headers)
    send(server, lasting("stop", at="2026-12-02T11:05:00.000Z", background=0), headers)
    row = session_row(db_path)
    assert (row["state"], row["state_at"]) == ("working", "2026-12-02T11:10:00.000Z")
    # last_event_at is the latest time of any lasting event, not the last one to arrive.
    assert row["last_event_at"] == "2026-12-02T11:10:00.000Z"


def test_a_short_turns_events_order_by_the_millisecond(server, db_path):
    # source: docs/specs/plugin-skeleton-C.md "The server" Lasting events 4 -- state applied only when the event's at >= state_at; times carry milliseconds, since a short turn's prompt and stop share a second and their async hooks arrive in either order
    headers = token(db_path)
    send(server, lasting("stop", at="2026-12-02T12:00:00.400Z", background=0), headers)
    send(server, lasting("prompt", at="2026-12-02T12:00:00.100Z", prompt_line="x"), headers)
    row = session_row(db_path)
    assert (row["state"], row["state_at"]) == ("waiting", "2026-12-02T12:00:00.400Z")
    # An event at the very same time still applies (>=, not >).
    send(server, lasting("session_end", at="2026-12-02T12:00:00.400Z"), headers)
    assert session_row(db_path)["state"] == "ended"


def test_a_prompt_sets_presence_and_the_first_prompt_is_kept(server, db_path):
    # source: docs/specs/plugin-skeleton-C.md Tests "Order" -- first_prompt keeps the first line through later prompts; "The server" Lasting events 5
    headers = token(db_path)
    send(server, lasting("session_start", at="2026-12-02T11:00:00.000Z"), headers)
    send(server, lasting("prompt", at="2026-12-02T11:10:00.000Z", prompt_line="first words"), headers)
    send(server, lasting("prompt", at="2026-12-02T11:20:00.000Z", prompt_line="second words"), headers)
    # A late-delivered older prompt moves neither presence nor the first prompt.
    send(server, lasting("prompt", at="2026-12-02T11:15:00.000Z", prompt_line="third words"), headers)
    row = session_row(db_path)
    assert (row["present_at"], row["first_prompt"]) == ("2026-12-02T11:20:00.000Z", "first words")


def test_a_prompt_with_no_text_does_not_become_the_first_prompt(server, db_path):
    # source: characterization -- an empty prompt line (a prompt with no text) must not block the first real one
    headers = token(db_path)
    send(server, lasting("prompt", at="2026-12-02T11:10:00.000Z", prompt_line=""), headers)
    send(server, lasting("prompt", at="2026-12-02T11:20:00.000Z", prompt_line="real"), headers)
    assert session_row(db_path)["first_prompt"] == "real"


def test_a_wake_is_not_presence_and_sets_working(server, db_path):
    # source: docs/specs/plugin-skeleton-C.md Tests "A <task-notification> prompt is a wake, not presence" -- a wake leaves present_at unchanged and sets working
    headers = token(db_path)
    send(server, lasting("prompt", at="2026-12-02T11:10:00.000Z", prompt_line="hi"), headers)
    send(server, lasting("stop", at="2026-12-02T11:11:00.000Z", background=1), headers)
    send(server, lasting("wake", at="2026-12-02T11:30:00.000Z"), headers)
    row = session_row(db_path)
    assert (row["state"], row["present_at"], row["first_prompt"]) == (
        "working", "2026-12-02T11:10:00.000Z", "hi")


def test_a_wake_before_any_prompt_leaves_presence_empty(server, db_path):
    # source: docs/specs/plugin-skeleton-C.md Tests "A <task-notification> prompt is a wake, not presence"
    send(server, lasting("wake"), token(db_path))
    row = session_row(db_path)
    assert (row["state"], row["present_at"], row["first_prompt"]) == ("working", None, None)


# -- shelved and hidden ---------------------------------------------------------

@pytest.fixture
def put_away(server, db_path):
    """A registered session in a project that is both shelved and hidden, with
    the session itself hidden too."""
    headers = token(db_path)
    send(server, lasting("session_start", at="2026-12-02T10:00:00.000Z"), headers)
    with closing(db.connect(db_path)) as conn:
        conn.execute("UPDATE projects SET shelved_at = '2026-12-02T11:00:00Z', "
                     "hidden_at = '2026-12-02T11:00:00Z'")
        conn.execute("UPDATE sessions SET hidden_at = '2026-12-02T11:00:00Z'")
    return headers


@pytest.mark.parametrize("event, extra", [
    ("session_start", {}), ("prompt", {"prompt_line": "x"}), ("wake", {})])
def test_starting_activity_brings_a_project_back_but_not_its_hidden_session(
        server, db_path, put_away, event, extra):
    # source: docs/specs/plugin-skeleton-C.md Tests "Shelved and hidden" -- session_start unshelves a shelved project and brings back a hidden one; a hidden session stays hidden
    send(server, lasting(event, at="2026-12-02T12:00:00.000Z", **extra), put_away)
    project = rows(db_path, "SELECT shelved_at, hidden_at FROM projects")[0]
    assert (project["shelved_at"], project["hidden_at"]) == (None, None)
    session = session_row(db_path)
    assert session["hidden_at"] == "2026-12-02T11:00:00Z"
    assert session["last_event_at"] == "2026-12-02T12:00:00.000Z"  # the event was still applied


@pytest.mark.parametrize("event, extra", [
    ("stop", {"background": 0}), ("notification", {"notification_type": "idle_prompt"}),
    ("session_end", {}), ("permission", {}), ("interrupt", {})])
def test_stop_notification_and_session_end_leave_a_put_away_project_alone(
        server, db_path, put_away, event, extra):
    # source: docs/specs/plugin-skeleton-C.md Tests "Shelved and hidden" -- session_end does neither
    send(server, lasting(event, at="2026-12-02T12:00:00.000Z", **extra), put_away)
    project = rows(db_path, "SELECT shelved_at, hidden_at FROM projects")[0]
    assert (project["shelved_at"], project["hidden_at"]) == (
        "2026-12-02T11:00:00Z", "2026-12-02T11:00:00Z")


def test_a_new_session_in_a_hidden_project_registers_there_and_revives_it(
        server, db_path, put_away):
    # source: docs/specs/plugin-skeleton-C.md "Decided" 19 -- new activity in a hidden project brings the project back
    send(server, lasting("session_start", session="s2", at="2026-12-02T12:00:00.000Z"), put_away)
    assert counts(db_path) == (2, 1)
    assert rows(db_path, "SELECT hidden_at FROM projects")[0]["hidden_at"] is None
    assert session_row(db_path, "s2")["hidden_at"] is None


# -- activity: memory only ------------------------------------------------------

def _activity(client, headers, session_row_id):
    return client.get(f"/api/sessions/{session_row_id}", headers=headers).json()["activity"]


def test_activity_is_served_and_cleared_but_never_stored(server, db_path, auth_header):
    # source: docs/specs/plugin-skeleton-C.md Tests "Memory only" -- no table holds the label or the line; the read shows them; tool_end clears the tool; session_end clears the entry
    headers = token(db_path)
    send(server, lasting("session_start"), headers)
    sid = session_row(db_path)["id"]
    send(server, {"event": "tool_start", "session_id": "s1", "at": T0, "tool": "Read",
                  "label": SECRET_LABEL}, headers)
    send(server, {"event": "line", "session_id": "s1", "at": T0, "text": SECRET_LINE}, headers)
    seen = _activity(server, auth_header, sid)
    assert seen == {"tool": {"name": "Read", "label": SECRET_LABEL, "started_at": T0},
                    "line": {"text": SECRET_LINE, "at": T0}, "background": 0}
    with closing(db.connect(db_path)) as conn:
        dump = "\n".join(
            repr(tuple(row)) for (table,) in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()
            for row in conn.execute(f"SELECT * FROM {table}").fetchall())
    assert SECRET_LABEL not in dump and SECRET_LINE not in dump
    # tool_end of another tool leaves the running one; of the same tool clears it.
    send(server, {"event": "tool_end", "session_id": "s1", "at": T0, "tool": "Grep"}, headers)
    assert _activity(server, auth_header, sid)["tool"]["name"] == "Read"
    send(server, {"event": "tool_end", "session_id": "s1", "at": T0, "tool": "Read"}, headers)
    assert _activity(server, auth_header, sid)["tool"] is None
    assert _activity(server, auth_header, sid)["line"]["text"] == SECRET_LINE
    send(server, lasting("session_end", at="2026-12-02T12:05:00.000Z"), headers)
    assert _activity(server, auth_header, sid) is None


def test_stop_sets_background_and_clears_the_tool_and_a_prompt_clears_the_line(
        server, db_path, auth_header):
    # source: docs/specs/plugin-skeleton-C.md "The server" Activity events -- stop sets background and clears tool; prompt and wake clear line
    headers = token(db_path)
    send(server, lasting("session_start"), headers)
    sid = session_row(db_path)["id"]
    send(server, {"event": "tool_start", "session_id": "s1", "at": T0, "tool": "Bash",
                  "label": "run it"}, headers)
    send(server, {"event": "line", "session_id": "s1", "at": T0, "text": "half way"}, headers)
    send(server, lasting("stop", at="2026-12-02T12:01:00.000Z", background=3), headers)
    assert _activity(server, auth_header, sid) == {
        "tool": None, "line": {"text": "half way", "at": T0}, "background": 3}
    for event, extra in (("prompt", {"prompt_line": "x"}), ("wake", {})):
        send(server, {"event": "line", "session_id": "s1", "at": T0, "text": "again"}, headers)
        send(server, lasting(event, at="2026-12-02T12:02:00.000Z", **extra), headers)
        assert _activity(server, auth_header, sid)["line"] is None



def test_an_interrupt_clears_the_tool_and_keeps_the_rest(server, db_path, auth_header):
    # source: docs/specs/plugin-skeleton-C.md "The server" Activity events -- interrupt clears tool (the tool never finishes: no Stop follows Escape)
    headers = token(db_path)
    send(server, lasting("stop", background=2), headers)
    sid = session_row(db_path)["id"]
    send(server, {"event": "tool_start", "session_id": "s1", "at": T0, "tool": "Bash",
                  "label": "make b.txt"}, headers)
    send(server, {"event": "line", "session_id": "s1", "at": T0, "text": "so far"}, headers)
    send(server, lasting("interrupt", at="2026-12-02T12:01:00.000Z"), headers)
    assert _activity(server, auth_header, sid) == {
        "tool": None, "line": {"text": "so far", "at": T0}, "background": 2}


def test_a_tool_event_after_a_permission_prompt_means_working_again(server, db_path):
    # source: docs/specs/plugin-skeleton-C.md "The server" Lasting events 4 -- a tool_start or tool_end on a session in needs_permission sets working, when its at >= state_at; from no other state
    headers = token(db_path)
    send(server, lasting("permission", at="2026-12-02T12:00:00.300Z"), headers)

    def tool(name, at):
        send(server, {"event": name, "session_id": "s1", "at": at, "tool": "Bash"}, headers)
        row = session_row(db_path)
        return row["state"], row["state_at"]
    # The PreToolUse that came just before the prompt, arriving late, changes nothing.
    assert tool("tool_start", "2026-12-02T12:00:00.100Z") == (
        "needs_permission", "2026-12-02T12:00:00.300Z")
    # The approved tool finishing does.
    assert tool("tool_end", "2026-12-02T12:00:02.000Z") == ("working", "2026-12-02T12:00:02.000Z")
    send(server, lasting("permission", at="2026-12-02T12:00:03.000Z"), headers)
    assert tool("tool_start", "2026-12-02T12:00:03.000Z") == ("working", "2026-12-02T12:00:03.000Z")
    # A late tool event after the turn stopped leaves it stopped.
    send(server, lasting("stop", at="2026-12-02T12:00:05.000Z", background=0), headers)
    assert tool("tool_end", "2026-12-02T12:00:06.000Z") == ("waiting", "2026-12-02T12:00:05.000Z")
    # last_event_at is still only the lasting events'.
    assert session_row(db_path)["last_event_at"] == "2026-12-02T12:00:05.000Z"

def test_the_project_read_lists_state_and_activity_for_each_session(
        server, db_path, auth_header):
    # source: docs/specs/plugin-skeleton-C.md "Reads" -- GET /api/projects/{id} sessions add state, state_at, last_event_at, present_at, first_prompt and activity
    headers = token(db_path)
    send(server, lasting("prompt", at="2026-12-02T11:00:00.000Z", prompt_line="hello"), headers)
    send(server, lasting("session_start", session="s2", at="2026-12-02T11:30:00.000Z"), headers)
    send(server, {"event": "line", "session_id": "s1", "at": T0, "text": "typing"}, headers)
    project_id = rows(db_path, "SELECT id FROM projects")[0]["id"]
    body = server.get(f"/api/projects/{project_id}", headers=auth_header).json()
    by_id = {s["external_id"]: s for s in body["sessions"]}
    assert {k: by_id["s1"][k] for k in ("state", "state_at", "last_event_at", "present_at",
                                        "first_prompt")} == {
        "state": "working", "state_at": "2026-12-02T11:00:00.000Z",
        "last_event_at": "2026-12-02T11:00:00.000Z", "present_at": "2026-12-02T11:00:00.000Z",
        "first_prompt": "hello"}
    assert by_id["s1"]["activity"] == {"tool": None, "line": {"text": "typing", "at": T0},
                                       "background": 0}
    assert (by_id["s2"]["state"], by_id["s2"]["present_at"], by_id["s2"]["activity"]) == (
        "waiting", None, None)


def test_a_command_off_the_whitelist_is_dropped_and_the_event_still_succeeds(
        server, db_path, auth_header):
    # source: docs/specs/plugin-skeleton-C.md Tests -- the server drops a non-matching command while still accepting the event
    headers = token(db_path)
    send(server, lasting("session_start"), headers)
    sid = session_row(db_path)["id"]
    good = "run-reviewed -s /srv/fe-pro/review/x.sh"
    for command, kept in ((good, True), ("run-reviewed /srv/fe-pro/review/x.sh", True),
                          (good + "; rm -rf /", False), ("run-reviewed -s /tmp/x.sh", False),
                          ("echo hunter2", False), ("run-reviewed -s /srv/fe-pro/review/../x.sh", False),
                          (good + "\n", False), (["not", "a string"], False)):
        response = send(server, {"event": "tool_start", "session_id": "s1", "at": T0,
                                 "tool": "Bash", "label": "l", "command": command}, headers)
        assert response.status_code == 204
        tool = _activity(server, auth_header, sid)["tool"]
        assert ("command" in tool) is kept, command
        if kept:
            assert tool["command"] == command
    assert "hunter2" not in json.dumps(_activity(server, auth_header, sid))


def test_the_servers_whitelist_is_the_plugins_whitelist():
    # source: docs/specs/plugin-skeleton-C.md Tests -- the server's whitelist copy equals the plugin's
    import importlib.util
    import pathlib
    path = pathlib.Path(__file__).parent.parent / "plugin" / "hooks" / "event.py"
    spec = importlib.util.spec_from_file_location("plugin_event", path)
    plugin = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(plugin)
    assert [p.pattern for p in events.COMMAND_WHITELIST] == [
        p.pattern for p in plugin.COMMAND_WHITELIST]
    assert [p.pattern for p in events.COMMAND_WHITELIST] == [
        r"run-reviewed( -s)? /srv/fe-pro/review/[A-Za-z0-9._-]+\.sh"]


# -- validation -----------------------------------------------------------------

def _ok_body(**extra):
    return {**lasting("prompt", prompt_line="x", title="t"), **extra}


@pytest.mark.parametrize("change", [
    {"event": "bogus"}, {"event": None}, {"session_id": "has space"}, {"session_id": ""},
    {"session_id": "x" * 101}, {"session_id": "é"}, {"session_id": 7},
    {"at": "yesterday"}, {"at": "2026-12-02T12:00:00"}, {"at": None}, {"at": 5},
    {"title": "t" * 201}, {"prompt_line": "p" * 201}, {"folder": "f" * 1025},
    {"machine": "m" * 101}, {"surface": "s" * 101}, {"title": 5},
    {"project": "not an object"},
    {"project": {"identity": "i" * 513, "name": "n"}},
    {"project": {"identity": "git:x/y", "name": "n" * 201}},
    {"project": {"identity": "", "name": "n"}}, {"project": {"name": "n"}},
])
def test_an_invalid_event_is_422_and_writes_nothing(server, db_path, change):
    # source: docs/specs/plugin-skeleton-C.md "POST /api/events" -- Validation: invalid -> 422 {"error": "invalid request"}, and nothing is written
    response = send(server, _ok_body(**change), token(db_path))
    assert response.status_code == 422 and response.json() == {"error": "invalid request"}
    assert counts(db_path) == (0, 0)


@pytest.mark.parametrize("body", [
    {"event": "line", "session_id": "s1", "at": T0},
    {"event": "line", "session_id": "s1", "at": T0, "text": "l" * 301},
    {"event": "tool_start", "session_id": "s1", "at": T0},
    {"event": "tool_start", "session_id": "s1", "at": T0, "tool": "T", "label": "l" * 201},
    {"event": "tool_end", "session_id": "s1", "at": T0, "tool": ""},
    {"event": "stop", "session_id": "s1", "at": T0, "background": -1},
    {"event": "stop", "session_id": "s1", "at": T0, "background": True},
    {"event": "stop", "session_id": "s1", "at": T0, "background": "2"},
])
def test_an_event_missing_or_overrunning_its_own_fields_is_422(server, db_path, body):
    # source: docs/specs/plugin-skeleton-C.md "POST /api/events" -- each text field is a string within its limit
    send(server, lasting("session_start"), token(db_path))
    assert send(server, body, token(db_path, name="again")).status_code == 422


def test_a_body_that_is_not_a_json_object_or_is_too_large_is_422(server, db_path):
    # source: docs/specs/plugin-skeleton-C.md "POST /api/events" -- the body is read with forms.read_json's 64 KB bound
    headers = token(db_path)
    assert server.post("/api/events", content=b"nope", headers=headers).status_code == 422
    assert server.post("/api/events", json=[1], headers=headers).status_code == 422
    big = _ok_body(extra="x" * 70_000)
    assert send(server, big, headers).status_code == 422
    assert counts(db_path) == (0, 0)


def test_fields_at_exactly_their_limits_are_accepted(server, db_path):
    # source: docs/specs/plugin-skeleton-C.md "POST /api/events" -- limits: label, title and prompt line 200; line 300; folder 1,024; identity 512; name 200; machine and surface 100
    body = lasting("session_start", title="t" * 200, folder="f" * 1024, machine="m" * 100,
                   surface="s" * 100,
                   project={"identity": "i" * 512, "name": "n" * 200})
    headers = token(db_path)
    assert send(server, body, headers).status_code == 204
    assert send(server, lasting("prompt", prompt_line="p" * 200), headers).status_code == 204
    assert send(server, {"event": "line", "session_id": "s1", "at": T0, "text": "l" * 300},
                headers).status_code == 204
    assert send(server, {"event": "tool_start", "session_id": "s1", "at": T0, "tool": "T",
                         "label": "l" * 200}, headers).status_code == 204


def test_the_limits_the_spec_leaves_open_hold_at_their_edge(server, db_path):
    # source: characterization -- tool 200, notification type 100, background 0 to 100,000: at the limit accepted, one past refused
    headers = token(db_path)
    send(server, lasting("session_start"), headers)
    edges = [({"event": "tool_end", "session_id": "s1", "at": T0}, "tool", "t" * 200, "t" * 201),
             (lasting("notification"), "notification_type", "n" * 100, "n" * 101),
             (lasting("stop"), "background", 100_000, 100_001)]
    for body, key, at_limit, past in edges:
        assert send(server, {**body, key: at_limit}, headers).status_code == 204, key
        assert send(server, {**body, key: past}, headers).status_code == 422, key


def test_a_future_time_is_clamped_to_now_and_a_zoned_time_is_converted(
        server, db_path, clock):
    # source: docs/specs/plugin-skeleton-C.md "POST /api/events" -- a time more than 5 minutes ahead of the server's clock is clamped to now
    headers = token(db_path)
    send(server, lasting("session_start", at="2026-12-02T14:00:00.000Z"), headers)
    assert session_row(db_path)["state_at"] == "2026-12-02T12:00:00.000Z"
    send(server, lasting("prompt", at="2026-12-02T12:05:01.000Z", prompt_line="x"), headers)
    assert session_row(db_path)["state_at"] == "2026-12-02T12:00:00.000Z"
    # Exactly five minutes ahead is not clamped; a zone offset is converted to
    # UTC and the fraction of a second dropped.
    send(server, lasting("prompt", at="2026-12-02T12:05:00.000Z", prompt_line="x"), headers)
    assert session_row(db_path)["state_at"] == "2026-12-02T12:05:00.000Z"


def test_a_time_is_kept_in_utc_to_the_millisecond(server, db_path):
    # source: docs/specs/plugin-skeleton-C.md "POST /api/events" -- `at` must be an ISO timestamp; event times are UTC to the millisecond, always three digits
    headers = token(db_path)
    send(server, lasting("session_start", at="2026-12-02T07:59:30.750999-04:00"), headers)
    assert session_row(db_path)["state_at"] == "2026-12-02T11:59:30.750Z"
    # Whole seconds still arrive as three digits, so the stored times order as strings.
    send(server, lasting("stop", at="2026-12-02T11:59:31Z", background=0), headers)
    assert session_row(db_path)["state_at"] == "2026-12-02T11:59:31.000Z"
