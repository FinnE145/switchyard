import dataclasses
import hmac
import logging
import os
import re
import stat
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from server import auth
from server.app import Config, create_app

METHODS = ["GET", "POST", "PUT", "PATCH", "DELETE"]


def _paths(app):
    return [(r.path, r.methods) for r in app.routes if hasattr(r, "methods")]


def _concrete(path):
    return re.sub(r"\{[^}]+\}", "1", path)


#: The routes the spec lets through without a principal (signup only while no account exists).
ALLOWLIST = {"/health", "/login", "/login/second", "/login/email", "/login/passkey/options",
             "/login/passkey/verify", "/forgot", "/reset/{token}", "/dev-login",
             "/signup", "/signup/confirm"}


@pytest.mark.parametrize("mode", ["dev", "prod"])
def test_every_route_except_the_allowlist_refuses_without_credentials(
        mode, dev_client, prod_client):
    # source: docs/specs/login-O.md "Tests" -- the gate, by enumeration: every route off the allowlist is 401, or 303 to /login for an HTML GET
    client = dev_client if mode == "dev" else prod_client
    routes = _paths(client.app)
    assert "/api/projects" in [p for p, _ in routes]  # the walk isn't vacuous
    gated = [(p, m) for p, methods in routes if p not in ALLOWLIST for m in methods]
    assert len(gated) >= 25
    for path, method in gated:
        response = client.request(method, _concrete(path))
        assert response.status_code == 401, (method, path)
        assert response.json() == {"error": "unauthenticated"}
        page = client.request(method, _concrete(path), headers={"Accept": "text/html"},
                              follow_redirects=False)
        if method == "GET" and not path.startswith("/api/"):
            assert page.status_code == 303, (method, path)
            assert page.headers["location"] == "/login?next=" + _concrete(path)
        else:
            assert page.status_code == 401, (method, path)
    # The other side: what is on the allowlist really is reachable.
    reachable = [(p, m) for p, methods in routes if p in ALLOWLIST for m in methods]
    assert len(reachable) >= 13
    for path, method in reachable:
        if path == "/dev-login" and mode == "prod":
            continue
        # A wrong password is a 401 too, but never the gate's own body.
        response = client.request(method, _concrete(path))
        assert "unauthenticated" not in response.text, (method, path)


def test_an_unknown_path_is_401_not_404_until_authenticated(dev_client, auth_header):
    # source: docs/specs/server-skeleton-B.md "The auth gate" -- unknown paths 401 before 404
    assert dev_client.get("/nope").status_code == 401
    assert dev_client.get("/nope", headers=auth_header).status_code == 404
    assert dev_client.get("/nope", headers=auth_header).json() == {"error": "not found"}
    # A trailing slash is a different path: refused, not redirected to a route.
    assert dev_client.get("/health/").status_code == 401


def test_framework_errors_use_the_apps_error_shape(dev_client, auth_header):
    # source: docs/specs/server-skeleton-B.md "Where the implementation departed" -- every error body is {"error": ...}
    response = dev_client.post("/api/projects", headers=auth_header)
    assert response.status_code == 405
    assert response.json() == {"error": "method not allowed"}
    assert response.headers["allow"] == "GET"
    response = dev_client.get("/api/projects/abc", headers=auth_header)
    assert response.status_code == 422
    assert response.json() == {"error": "invalid request"}


def test_a_new_route_is_gated_without_anyone_remembering():
    # source: docs/specs/server-skeleton-B.md "The auth gate" -- one middleware over the whole app
    app = create_app(Config("/nonexistent/x.db", None))

    @app.get("/api/added-later")
    def added():
        return {"secret": "data"}

    response = TestClient(app).get("/api/added-later")
    assert response.status_code == 401
    assert "secret" not in response.text


def test_the_app_before_startup_refuses_everything_but_health(db_path, secret_path):
    # source: docs/specs/server-skeleton-B.md "The auth gate" -- fails closed
    client = TestClient(create_app(Config(db_path, secret_path)))  # lifespan not run
    assert client.get("/api/projects").status_code == 401
    assert client.get("/dev-login").status_code == 401
    assert client.get("/health").json() == {"ok": True}


def test_production_mode_refuses_the_dev_secret_and_does_not_serve_dev_login(
        db_path, secret_path, tmp_path, prod_config):
    # source: docs/specs/server-skeleton-B.md "Tests" -- production mode refuses the dev secret
    Path(secret_path).parent.mkdir(parents=True)
    Path(secret_path).write_text("would-be-secret")
    with TestClient(create_app(prod_config), headers={"Origin": prod_config.origin}) as client:
        bearer = {"Authorization": "Bearer would-be-secret"}
        assert client.get("/api/whoami", headers=bearer).status_code == 401
        client.cookies.set(auth.COOKIE_NAME, auth.cookie_value("would-be-secret"))
        assert client.get("/api/whoami").status_code == 401
        assert client.get("/dev-login").status_code == 401
        assert client.post("/dev-login", data={"secret": "would-be-secret"}).status_code == 401
        assert client.get("/health").status_code == 200


def test_bearer_secret_gets_through(dev_client, auth_header):
    # source: docs/specs/server-skeleton-B.md "Dev sign-in" -- API callers send a bearer
    response = dev_client.get("/api/whoami", headers=auth_header)
    assert response.status_code == 200
    assert response.json() == {"kind": "dev"}


@pytest.mark.parametrize("header", [
    "Bearer wrong", "Bearer ", "Bearer", "", "Basic {secret}", "{secret}", "Bearer é"])
def test_wrong_or_empty_bearer_is_refused(dev_client, secret, header):
    # source: docs/specs/server-skeleton-B.md "Tests" -- wrong secret and empty bearer get 401
    # Bytes: HTTP header values on the wire are latin-1, and "é" must not crash the gate.
    value = header.format(secret=secret).encode("latin-1")
    response = dev_client.get("/api/whoami", headers={"Authorization": value})
    assert response.status_code == 401


def test_a_wrong_cookie_is_refused_and_the_right_one_works(dev_client, secret):
    # source: docs/specs/server-skeleton-B.md "Tests" -- right cookie gets through, wrong one 401
    dev_client.cookies.set(auth.COOKIE_NAME, "0" * 64)
    assert dev_client.get("/api/whoami").status_code == 401
    dev_client.cookies.set(auth.COOKIE_NAME, "")
    assert dev_client.get("/api/whoami").status_code == 401
    dev_client.cookies.set(auth.COOKIE_NAME, auth.cookie_value(secret))
    assert dev_client.get("/api/whoami").json() == {"kind": "dev"}


def test_the_secret_itself_is_not_accepted_as_the_cookie(dev_client, secret):
    # source: docs/specs/server-skeleton-B.md "Dev sign-in" -- the cookie is an HMAC, not the secret
    dev_client.cookies.set(auth.COOKIE_NAME, secret)
    assert dev_client.get("/api/whoami").status_code == 401


def test_posting_the_right_secret_sets_the_cookie_with_its_flags(dev_client, secret):
    # source: docs/specs/server-skeleton-B.md "Dev sign-in" -- cookie flags and lifetime
    response = dev_client.post("/dev-login", data={"secret": secret})
    assert response.status_code == 200
    assert "Signed in (dev)." in response.text
    header = response.headers["set-cookie"]
    assert header.startswith(f"{auth.COOKIE_NAME}=")
    assert "HttpOnly" in header
    assert "SameSite=strict" in header
    assert "Path=/" in header
    assert "Max-Age=604800" in header
    assert "Secure" not in header
    # The browser's next request is signed in.
    assert dev_client.get("/api/whoami").json() == {"kind": "dev"}


def test_the_cookie_value_is_the_hmac_of_a_label_keyed_by_the_secret(dev_client, secret):
    # source: docs/specs/server-skeleton-B.md "Dev sign-in" -- hex HMAC-SHA256 keyed by the secret, deterministic
    value = dev_client.post("/dev-login", data={"secret": secret}).cookies[auth.COOKIE_NAME]
    assert re.fullmatch(r"[0-9a-f]{64}", value)
    assert value == auth.cookie_value(secret)
    assert value != auth.cookie_value(secret + "x")
    expected = hmac.new(secret.encode(), b"switchyard-dev-cookie-v1", "sha256").hexdigest()
    assert value == expected


def test_a_wrong_post_sets_no_cookie(dev_client):
    # source: docs/specs/server-skeleton-B.md "Dev sign-in" -- wrong secret re-shows the form, no cookie
    for body in ({"secret": "wrong"}, {"secret": ""}, {}):
        response = dev_client.post("/dev-login", data=body)
        assert response.status_code == 401
        assert "Wrong secret." in response.text
        assert "Sign in" in response.text
        assert "set-cookie" not in response.headers
    assert dev_client.get("/api/whoami").status_code == 401


def test_signout_clears_the_cookie(dev_client, secret):
    # source: docs/specs/server-skeleton-B.md "Dev sign-in" -- action=signout clears the cookie
    dev_client.post("/dev-login", data={"secret": secret})
    assert dev_client.get("/api/whoami").status_code == 200
    response = dev_client.post("/dev-login", data={"action": "signout"})
    assert "Max-Age=0" in response.headers["set-cookie"]
    assert dev_client.get("/api/whoami").status_code == 401


def test_the_sign_in_page_shows_form_or_state(dev_client, secret):
    # source: docs/specs/server-skeleton-B.md "Dev sign-in" -- page copy
    page = dev_client.get("/dev-login").text
    assert "<title>Switchyard dev sign-in</title>" in page
    assert "Secret" in page and "Sign in" in page and "Sign out" not in page
    dev_client.post("/dev-login", data={"secret": secret})
    page = dev_client.get("/dev-login").text
    assert "Signed in (dev)." in page and "Sign out" in page and "Sign in<" not in page


def test_the_secret_file_is_created_mode_600_and_reused(tmp_path):
    # source: docs/specs/server-skeleton-B.md "Dev sign-in" -- created 600 with its parent, reused when present
    path = str(tmp_path / "new" / "dir" / "secret")
    first = auth.load_or_create_secret(path)
    assert re.fullmatch(r"[0-9a-f]{64}", first)
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    assert auth.load_or_create_secret(path) == first
    other = auth.load_or_create_secret(str(tmp_path / "other"))
    assert other != first


def test_an_existing_secret_file_is_used_as_is(tmp_path):
    # source: docs/specs/server-skeleton-B.md "Dev sign-in" -- an existing file is reused
    path = tmp_path / "secret"
    path.write_text("chosen-by-hand\n")
    assert auth.load_or_create_secret(str(path)) == "chosen-by-hand"
    assert path.read_text() == "chosen-by-hand\n"


def test_an_empty_secret_file_refuses_to_start(tmp_path, db_path, dev_config):
    # characterization -- an empty secret would let an empty bearer through
    path = tmp_path / "secret"
    path.write_text("\n")
    with pytest.raises(ValueError):
        auth.load_or_create_secret(str(path))
    with pytest.raises(ValueError):
        with TestClient(create_app(dataclasses.replace(dev_config, dev_login_file=str(path)))):
            pass


def test_the_cookie_survives_a_restart(db_path, secret_path, dev_config):
    # source: docs/specs/server-skeleton-B.md "Dev sign-in" -- deterministic, survives restarts
    with TestClient(create_app(dev_config), headers={"Origin": dev_config.origin}) as first:
        with open(secret_path, encoding="utf-8") as fh:
            secret = fh.read()
        cookie = first.post("/dev-login", data={"secret": secret}).cookies[auth.COOKIE_NAME]
    with TestClient(create_app(dev_config), headers={"Origin": dev_config.origin}) as second:
        second.cookies.set(auth.COOKIE_NAME, cookie)
        assert second.get("/api/whoami").status_code == 200
    Path(secret_path).write_text("a-new-secret")
    with TestClient(create_app(dev_config), headers={"Origin": dev_config.origin}) as third:
        third.cookies.set(auth.COOKIE_NAME, cookie)
        assert third.get("/api/whoami").status_code == 401


def test_health_does_no_work(tmp_path):
    # source: docs/specs/server-skeleton-B.md "Tests" -- /health 200 with the database unopenable
    blocker = tmp_path / "file"
    blocker.write_text("not a directory")
    client = TestClient(create_app(Config(str(blocker / "x.db"), None)))
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"ok": True}


def test_startup_logs_the_mode_and_database_but_not_the_secret(
        caplog, db_path, secret_path, tmp_path, dev_config, prod_config):
    # source: docs/specs/login-O.md "Configuration" -- the startup line names mode, database and origin, never a secret
    caplog.set_level(logging.INFO)
    with TestClient(create_app(dev_config)):
        pass
    secret = Path(secret_path).read_text()
    lines = [r.getMessage() for r in caplog.records if "switchyard:" in r.getMessage()]
    assert lines == [f"switchyard: dev mode, database {db_path}, origin http://100.64.132.111:45651"]
    assert secret not in caplog.text
    caplog.clear()
    with TestClient(create_app(prod_config)):
        pass
    lines = [r.getMessage() for r in caplog.records if "switchyard:" in r.getMessage()]
    assert lines == [f"switchyard: production mode, database {db_path}, origin https://switchyard.fmje.dev"]
    assert "api-key-for-tests" not in caplog.text


def test_config_comes_from_the_environment(monkeypatch):
    # source: docs/specs/server-skeleton-B.md "Modes" -- dev mode is SWITCHYARD_DEV_LOGIN_FILE set
    monkeypatch.delenv("SWITCHYARD_DB", raising=False)
    monkeypatch.delenv("SWITCHYARD_DEV_LOGIN_FILE", raising=False)
    with pytest.raises(RuntimeError):
        Config.from_env()
    monkeypatch.setenv("SWITCHYARD_DB", "/data/x.db")
    assert Config.from_env() == Config("/data/x.db", None)
    monkeypatch.setenv("SWITCHYARD_DEV_LOGIN_FILE", "")
    assert Config.from_env().dev_login_file is None
    monkeypatch.setenv("SWITCHYARD_DEV_LOGIN_FILE", "/x/secret")
    assert Config.from_env() == Config("/data/x.db", "/x/secret")


def test_there_is_no_api_docs_page(dev_client, auth_header):
    # source: docs/specs/server-skeleton-B.md "Module layout" -- docs_url, redoc_url, openapi_url off
    for path in ("/docs", "/redoc", "/openapi.json"):
        assert dev_client.get(path, headers=auth_header).status_code == 404


def test_nothing_under_deploy_mentions_the_dev_login_file():
    # source: docs/specs/server-skeleton-B.md "Modes" -- nothing under deploy/ sets or mentions it
    deploy = Path(__file__).resolve().parent.parent / "deploy"
    files = [p for p in deploy.rglob("*") if p.is_file()]
    assert len(files) >= 5  # the scan sees the real directory
    offenders = [p.name for p in files if "SWITCHYARD_DEV_LOGIN_FILE" in p.read_text(errors="replace")]
    assert offenders == []


def test_an_oversized_sign_in_body_is_refused(dev_client, secret):
    # characterization -- the form is one short field; a huge body is refused unread, even with the right secret
    response = dev_client.post("/dev-login", data={"secret": secret, "pad": "x" * 5000})
    assert response.status_code == 401
    assert "set-cookie" not in response.headers
