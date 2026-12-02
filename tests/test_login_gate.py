"""The gate after step O: the allowlist, redirects, account paths, cross-site
requests, `next`, and the rule that no token can answer."""

import itertools
import re
import sqlite3
from contextlib import closing

import pytest

from helpers import EMAIL, PASSWORD, db_conn, new_browser, sign_up
from server import auth, db


def _auth_config(client):
    return client.app.state.auth


@pytest.mark.parametrize("path", [
    "/health", "/login", "/login/second", "/login/x/y", "/forgot", "/reset/abc",
    "/static/style.css"])
def test_the_allowlist_lets_these_through_without_a_principal(dev_client, path):
    # source: docs/specs/login-O.md "The gate after O" -- allowed without a principal
    assert auth.is_allowed_without_principal(_auth_config(dev_client), path)


@pytest.mark.parametrize("path", [
    "/", "/account", "/account/tokens", "/api/projects", "/api/whoami", "/loginx", "/forgot/x",
    "/reset", "/static", "/health/", "/signupx", "/nope", "/login-x", "/dev-loginx"])
def test_the_allowlist_refuses_everything_else(dev_client, path):
    # source: docs/specs/login-O.md "The gate after O" -- everything else needs a principal
    assert not auth.is_allowed_without_principal(_auth_config(dev_client), path)


def test_dev_login_is_on_the_allowlist_only_in_dev_mode(dev_client, prod_client):
    # source: docs/specs/login-O.md "The gate after O" -- /dev-login in dev mode
    assert auth.is_allowed_without_principal(_auth_config(dev_client), "/dev-login")
    assert not auth.is_allowed_without_principal(_auth_config(prod_client), "/dev-login")


def test_signup_is_allowed_only_while_no_account_exists(dev_client, outbox):
    # source: docs/specs/login-O.md "The gate after O" -- /signup only while no account exists
    config = _auth_config(dev_client)
    assert auth.is_allowed_without_principal(config, "/signup")
    assert auth.is_allowed_without_principal(config, "/signup/confirm")
    sign_up(dev_client, outbox)
    assert not auth.is_allowed_without_principal(config, "/signup")
    assert not auth.is_allowed_without_principal(config, "/signup/confirm")


def test_an_unknown_path_answers_exactly_as_a_known_one(dev_client):
    # source: docs/specs/login-O.md "The gate after O" -- a redirect (or a 401) reveals nothing about which paths exist
    html = {"Accept": "text/html,application/xhtml+xml"}
    known = dev_client.get("/account/tokens", headers=html, follow_redirects=False)
    unknown = dev_client.get("/account/zzz", headers=html, follow_redirects=False)
    assert (known.status_code, unknown.status_code) == (303, 303)
    assert known.headers["location"] == "/login?next=/account/tokens"
    assert unknown.headers["location"] == "/login?next=/account/zzz"
    assert known.content == unknown.content
    for path in ("/api/projects", "/api/zzz"):
        response = dev_client.get(path)
        assert (response.status_code, response.json()) == (401, {"error": "unauthenticated"})


def test_only_a_page_request_is_redirected(dev_client):
    # source: docs/specs/login-O.md "The gate after O" -- a GET not under /api/ whose Accept includes text/html; everything else 401
    html = {"Accept": "text/html"}
    assert dev_client.get("/api/projects", headers=html, follow_redirects=False).status_code == 401
    assert dev_client.post("/account/recovery", headers=html, follow_redirects=False).status_code == 401
    assert dev_client.get("/account", headers={"Accept": "application/json"},
                          follow_redirects=False).status_code == 401
    assert dev_client.get("/account", headers={"Accept": "*/*"},
                          follow_redirects=False).status_code == 401
    assert dev_client.get("/account", follow_redirects=False).status_code == 401


def test_the_signup_routes_answer_404_to_a_signed_in_caller_once_an_account_exists(
        dev_client, outbox):
    # source: docs/specs/login-O.md "The account and sign-up" -- once one exists the routes answer 404 to a signed-in caller
    sign_up(dev_client, outbox)
    assert dev_client.get("/signup").status_code == 404
    assert dev_client.post("/signup", data={
        "email": "x@example.test", "password": PASSWORD, "again": PASSWORD}).status_code == 404
    assert dev_client.post("/signup/confirm", data={"code": "123456"}).status_code == 404
    # And the signed-out caller is refused by the gate before the page is reached.
    stranger = new_browser(dev_client)
    assert stranger.get("/signup").status_code == 401
    assert stranger.get("/signup", headers={"Accept": "text/html"},
                        follow_redirects=False).status_code == 303


def test_a_sign_up_finished_after_the_account_exists_creates_nothing(
        dev_client, outbox, db_path):
    # source: docs/specs/login-O.md "Tests" -- a stale pending sign-up with a valid code creates nothing
    other = new_browser(dev_client)
    other.post("/signup", data={"email": "late@example.test", "password": PASSWORD,
                                "again": PASSWORD})
    from helpers import outbox_code
    stale_code = outbox_code(outbox)
    sign_up(dev_client, outbox, email=EMAIL)  # takes the account (and replaces the pending one)
    response = other.post("/signup/confirm", data={"code": stale_code})
    assert response.status_code == 401
    with db_conn(db_path) as conn:
        assert [r["email"] for r in conn.execute("SELECT email FROM account")] == [EMAIL]
        assert conn.execute("SELECT COUNT(*) FROM sign_ins").fetchone()[0] == 1


def test_the_database_holds_one_account_at_most(dev_client, outbox, db_path):
    # source: docs/specs/login-O.md "The account and sign-up" -- a single-row table, CHECK (id = 1)
    sign_up(dev_client, outbox)
    with closing(db.connect(db_path)) as conn:
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute("INSERT INTO account (id, email, created_at, updated_at) "
                         "VALUES (2, 'b@example.test', 'x', 'x')")
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute("INSERT INTO account (id, email, created_at, updated_at) "
                         "VALUES (1, 'b@example.test', 'x', 'x')")
        assert db.create_account(conn, "b@example.test", "hash") is False
        assert conn.execute("SELECT COUNT(*) FROM account").fetchone()[0] == 1


def test_can_answer_is_true_for_finn_only(dev_client):
    # source: docs/specs/login-O.md "Tests" -- no token can answer: false for every one of the 27 permission combinations and for dev, true for finn
    levels = ("none", "read", "write")
    combos = list(itertools.product(levels, levels, levels))
    assert len(combos) == 27
    for everything, projects, own in combos:
        machine = auth.Principal("machine", token_id=1, token_name="t",
                                 level_everything=everything, level_projects=projects,
                                 level_own=own, project_ids=(1,))
        assert auth.can_answer(machine) is False, (everything, projects, own)
    assert auth.can_answer(auth.Principal("dev")) is False
    assert auth.can_answer(auth.Principal("finn", sign_in_id=1)) is True


def _make_token(db_path, everything="write", projects="write", own="write", project_ids=()):
    from server import account
    with closing(db.connect(db_path)) as conn:
        return account.make_token(conn, "t", everything, projects, own, None, list(project_ids))


def test_a_machine_token_and_dev_get_403_on_every_account_path(dev_client, auth_header, db_path):
    # source: docs/specs/login-O.md "The gate after O" / "Tests" -- a machine or dev principal gets 403 on every /account path, the token page included
    raw = _make_token(db_path)
    paths = [(p, m) for r in dev_client.app.routes if hasattr(r, "methods")
             for p in [r.path] if p == "/account" or p.startswith("/account/")
             for m in r.methods]
    assert len(paths) >= 20
    for who in ({"Authorization": f"Bearer {raw}"}, auth_header):
        for path, method in paths:
            response = dev_client.request(method, re.sub(r"\{[^}]+\}", "1", path), headers=who)
            assert (response.status_code, response.json()) == (403, {"error": "forbidden"}), (
                method, path)


def test_the_root_goes_to_the_account_page(dev_client, outbox):
    # source: docs/specs/login-O.md "The gate after O" -- / redirects to /account until step H puts the board there
    sign_up(dev_client, outbox)
    response = dev_client.get("/", follow_redirects=False)
    assert (response.status_code, response.headers["location"]) == (303, "/account")


@pytest.mark.parametrize("value,expected", [
    ("//evil.example", "/account"), ("/\\evil.example", "/account"),
    ("https://evil.example", "/account"), ("http://evil.example/x", "/account"),
    ("evil", "/account"), ("", "/account"), ("/ok\nSet-Cookie: x=1", "/account"),
    ("/login", "/account"), ("/signup", "/account"),
    ("/account/tokens", "/account/tokens"), ("/api/projects?x=1", "/api/projects?x=1")])
def test_next_is_followed_only_when_it_is_a_local_path(value, expected):
    # source: docs/specs/login-O.md "The gate after O" -- `next` starts with / and not // or /\; anything else goes to /account
    assert auth.safe_next(value) == expected


def test_a_sign_in_goes_where_next_says_only_if_local(dev_client, outbox):
    # source: docs/specs/login-O.md "The gate after O" -- next crosses the whole sign-in (the form, the second step, the redirect)
    from helpers import sign_in_with_email_code
    sign_up(dev_client, outbox)
    for sent, landed in (("/api/projects", "/api/projects"), ("//evil.example", "/account"),
                         ("https://evil.example", "/account")):
        browser = new_browser(dev_client)
        response = sign_in_with_email_code(browser, outbox, next_=sent)
        assert response.status_code == 303
        assert response.headers["location"] == landed
    signed_in = dev_client.get("/login?next=//evil.example", follow_redirects=False)
    assert signed_in.headers["location"] == "/account"


FOREIGN = [{"Origin": "https://evil.example"}, {"Origin": "null"},
           {"Origin": "http://100.64.132.111:45652"}, {"Origin": "http://100.64.132.111:45651/"},
           {"Sec-Fetch-Site": "cross-site", "Origin": "https://evil.example"}]


@pytest.mark.parametrize("headers", FOREIGN)
def test_a_foreign_origin_is_refused_signed_in_or_not(dev_client, outbox, headers):
    # source: docs/specs/login-O.md "The gate after O" -- every non-GET must carry the configured Origin; otherwise 403, signed in or not
    sign_up(dev_client, outbox)
    stranger = new_browser(dev_client)
    for client, path in ((dev_client, "/account/sign-ins/revoke-all"), (stranger, "/login")):
        response = client.post(path, headers=headers, data={"email": EMAIL, "password": PASSWORD})
        assert (response.status_code, response.json()) == (403, {"error": "forbidden"}), path
    # The signed-in browser was not signed out by the refused request.
    assert dev_client.get("/api/whoami").json() == {"kind": "finn"}


def test_without_an_origin_only_a_same_origin_fetch_metadata_passes(dev_client, outbox):
    # source: docs/specs/login-O.md "The gate after O" -- no Origin: Sec-Fetch-Site: same-origin, else 403
    sign_up(dev_client, outbox)
    del dev_client.headers["origin"]
    refused = dev_client.post("/account/sign-ins/revoke-all", follow_redirects=False)
    assert refused.status_code == 403
    assert dev_client.get("/api/whoami").json() == {"kind": "finn"}
    for value in ("cross-site", "same-site", "none"):
        response = dev_client.post("/account/sign-ins/revoke-all",
                                   headers={"Sec-Fetch-Site": value}, follow_redirects=False)
        assert response.status_code == 403, value
    ok = dev_client.post("/account/sign-ins/revoke-all", headers={"Sec-Fetch-Site": "same-origin"},
                         follow_redirects=False)
    assert ok.status_code == 303


def test_safe_methods_need_no_origin(dev_client, outbox):
    # source: docs/specs/login-O.md "The gate after O" -- the check is for methods other than GET/HEAD/OPTIONS
    sign_up(dev_client, outbox)
    del dev_client.headers["origin"]
    assert dev_client.get("/api/whoami").status_code == 200
    # HEAD and OPTIONS aren't routed (405), but the origin check is not what stops them.
    assert dev_client.head("/health").status_code != 403
    assert dev_client.options("/health").status_code != 403


def test_a_bearer_request_is_exempt_from_the_origin_check(dev_client, db_path):
    # source: docs/specs/login-O.md "The gate after O" -- bearer-token requests are exempt (no ambient credential to abuse)
    raw = _make_token(db_path)
    response = dev_client.post("/api/test-notes", json={"body": "x", "project_id": None},
                               headers={"Authorization": f"Bearer {raw}",
                                        "Origin": "https://evil.example"})
    assert response.status_code == 201


def test_a_bearer_request_never_uses_the_browsers_sign_in(dev_client, outbox):
    # source: docs/specs/login-O.md "The gate after O" -- a bearer request is exempt from the origin check, so it must not ride the cookie either
    sign_up(dev_client, outbox)
    response = dev_client.post("/account/sign-ins/revoke-all", follow_redirects=False,
                               headers={"Authorization": "Bearer sy_nonsense",
                                        "Origin": "https://evil.example"})
    assert response.status_code == 401
    assert dev_client.get("/api/whoami").json() == {"kind": "finn"}
    assert dev_client.get("/api/whoami", headers={"Authorization": "Bearer sy_nonsense"}
                          ).status_code == 401


def test_dev_sign_in_still_works_beside_the_real_one(dev_client, auth_header):
    # source: docs/specs/login-O.md "Tests" -- B's dev sign-in still works and is still dev-only
    assert dev_client.get("/api/whoami", headers=auth_header).json() == {"kind": "dev"}


def test_whoami_names_the_machine_and_its_permissions(dev_client, db_path):
    # source: docs/specs/login-O.md "Principals" -- GET /api/whoami for a machine: kind, token name, permissions
    with closing(db.connect(db_path)) as conn:
        project = db.insert(conn, "projects", name="P", created_at="2026-12-01T00:00:00Z")
    raw = _make_token(db_path, everything="none", projects="read", own="write",
                      project_ids=[project])
    body = dev_client.get("/api/whoami", headers={"Authorization": f"Bearer {raw}"}).json()
    assert body == {"kind": "machine", "token": "t", "permissions": {
        "everything": "none", "projects": "read", "project_ids": [project], "own": "write"}}


def test_a_sign_up_that_loses_the_race_for_the_account_signs_nobody_in(
        dev_client, outbox, db_path, monkeypatch):
    # source: docs/specs/login-O.md "Tests" -- a sign-up completed after the account exists creates nothing (the one-row rule decides, not only the check before it)
    dev_client.post("/signup", data={"email": EMAIL, "password": PASSWORD, "again": PASSWORD})
    from helpers import outbox_code
    code = outbox_code(outbox)
    monkeypatch.setattr(db, "create_account", lambda *args: False)
    response = dev_client.post("/signup/confirm", data={"code": code}, follow_redirects=False)
    assert response.status_code == 404
    assert "set-cookie" not in response.headers
    with db_conn(db_path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM sign_ins").fetchone()[0] == 0


@pytest.mark.parametrize("authorization", ["Bearer nonsense", "Bearer sy_nonsense", "Basic Zm9vOmJhcg==",
                                           "bearer"])
def test_a_bad_authorization_header_never_falls_back_to_the_cookie(dev_client, outbox, authorization):
    # source: docs/specs/login-O.md "Where the implementation departed" -- a request with an Authorization header is decided by it alone, never by a cookie
    sign_up(dev_client, outbox)
    assert dev_client.get("/api/whoami", headers={"Authorization": authorization}).status_code == 401
    assert dev_client.get("/api/whoami").json() == {"kind": "finn"}


def test_only_a_bearer_header_is_exempt_from_the_origin_check(dev_client, outbox):
    # source: docs/specs/login-O.md "The gate after O" -- bearer-token requests are exempt; every other non-GET needs the configured Origin
    sign_up(dev_client, outbox)
    stranger = new_browser(dev_client)
    response = stranger.post("/login", data={"email": EMAIL, "password": PASSWORD},
                             headers={"Authorization": "Basic Zm9vOmJhcg==",
                                      "Origin": "https://evil.example"})
    assert (response.status_code, response.json()) == (403, {"error": "forbidden"})


def test_a_cross_site_delete_is_refused(dev_client, outbox, db_path):
    # source: docs/specs/login-O.md "The gate after O" -- every request with a method other than GET/HEAD/OPTIONS must carry the configured Origin
    sign_up(dev_client, outbox)
    note = dev_client.post("/api/test-notes", json={"body": "keep me", "project_id": None}).json()
    refused = dev_client.delete(f"/api/test-notes/{note['id']}",
                                headers={"Origin": "https://evil.example"})
    assert refused.status_code == 403
    assert [n["body"] for n in dev_client.get("/api/test-notes").json()["notes"]] == ["keep me"]
