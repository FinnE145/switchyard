"""Mail, the security emails, forgot password and the reset command, the
startup refusals, and the module invariants."""

import html
import logging
import os
import re
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from helpers import (EMAIL, PASSWORD, SoftAuthenticator, _b64u, code_in, db_conn, link_in,
                     new_browser, outbox_code, outbox_mails, password_step, setup_totp,
                     sign_in_with_email_code, sign_up)
from server import account, auth, db, mail, reset
from server.app import Config, create_app

ROOT = Path(__file__).resolve().parent.parent
LINE = "If this wasn't you, run the reset command on fe-pro."


# -- SMTP2GO ----------------------------------------------------------------

def test_the_smtp2go_request_has_the_key_header_sender_recipient_and_plain_body(
        prod_client, mailbox):
    # source: docs/specs/login-O.md "Mail" -- POST https://api.smtp2go.com/v3/email/send, key in X-Smtp2go-Api-Key, plain text body, from Switchyard <switchyard@fmje.dev>, 10-second timeout
    prod_client.post("/signup", data={"email": EMAIL, "password": PASSWORD, "again": PASSWORD})
    (sent,) = mailbox.sent
    assert sent["url"] == "https://api.smtp2go.com/v3/email/send"
    assert sent["headers"]["x-smtp2go-api-key"] == "api-key-for-tests"
    assert sent["json"]["sender"] == "Switchyard <switchyard@fmje.dev>"
    assert sent["json"]["to"] == [EMAIL]
    assert sent["json"]["subject"] == "Switchyard code"
    assert re.fullmatch(r"Your code is \d{6}\. It expires in 10 minutes\.", sent["json"]["text_body"])
    assert "html_body" not in sent["json"]
    assert sent["timeout"]["read"] == 10 and sent["timeout"]["connect"] == 10


def test_the_sender_comes_from_the_configuration(prod_config, mailbox):
    # source: docs/specs/login-O.md "Configuration" -- SWITCHYARD_MAIL_FROM
    import dataclasses
    config = dataclasses.replace(prod_config, mail_from="Other <other@example.test>")
    with TestClient(create_app(config, mailbox.transport), base_url=config.origin,
                    headers={"Origin": config.origin}) as client:
        client.post("/signup", data={"email": EMAIL, "password": PASSWORD, "again": PASSWORD})
    assert mailbox.sent[0]["json"]["sender"] == "Other <other@example.test>"


FAILURES = [
    (200, {"data": {"succeeded": 0, "failed": 1, "error_code": "E_API"}}),
    (200, {"data": {"succeeded": 1, "failed": 1}}),
    (200, {"data": {"succeeded": 0, "failed": 0}}),
    (200, {"data": {"error": "no", "error_code": "E_BAD"}}),
    (200, {}), (200, []), (200, {"data": "oops"}),
    (401, {"data": {"error_code": "E_KEY"}}), (500, {"data": {"succeeded": 1, "failed": 0}}),
]


@pytest.mark.parametrize("status,answer", FAILURES)
def test_only_a_200_with_one_succeeded_and_none_failed_counts_as_sent(
        status, answer, prod_client, mailbox, caplog):
    # source: docs/specs/login-O.md "Mail" -- SMTP2GO answers 200 even when the send failed: success is data.succeeded 1 and data.failed 0
    mailbox.status, mailbox.answer = status, answer
    caplog.set_level(logging.INFO)
    response = prod_client.post("/signup", data={
        "email": EMAIL, "password": PASSWORD, "again": PASSWORD})
    assert response.status_code == 503
    assert "Couldn't send the email." in html.unescape(response.text)
    assert f"status {status}" in caplog.text
    # Never the code, the key, the address or the body.
    secret_bits = [code_in(mailbox.bodies()[-1]), "api-key-for-tests", EMAIL, "Your code"]
    assert not any(bit in caplog.text for bit in secret_bits)


def test_a_failure_logs_smtp2gos_error_code(prod_client, mailbox, caplog):
    # source: docs/specs/login-O.md "Mail" -- the server logs the failure (status and SMTP2GO's error code, no content)
    caplog.set_level(logging.INFO)
    mailbox.answer = {"data": {"succeeded": 0, "failed": 1, "error_code": "E_ApiResponseCodes.X"}}
    prod_client.post("/signup", data={"email": EMAIL, "password": PASSWORD, "again": PASSWORD})
    assert "mail send failed: status 200, error E_ApiResponseCodes.X" in caplog.text


@pytest.mark.parametrize("error", [httpx.ConnectError("down"), httpx.ReadTimeout("slow")])
def test_a_network_failure_is_a_failed_send_not_an_error(error, caplog):
    # source: docs/specs/login-O.md "Mail" -- a failed send is never silent: the page says so and the server logs it
    caplog.set_level(logging.INFO)

    def boom(request):
        raise error

    sender = mail.Smtp2goMailer("key", "S <s@example.test>", httpx.MockTransport(boom))
    assert sender.send(EMAIL, "subject", "secret body 123456") is False
    assert "mail send failed: " + type(error).__name__ in caplog.text
    assert "secret body" not in caplog.text and "key" not in caplog.text.replace("mail send failed", "")


def test_the_dev_outbox_writes_one_private_file_per_message(tmp_path):
    # source: docs/specs/login-O.md "Mail" -- dev messages are written as files to the outbox, one per message, mode 600
    box = mail.OutboxMailer(str(tmp_path / "out"))
    assert box.send("a@example.test", "One", "first") is True
    assert box.send("b@example.test", "Two", "second") is True
    files = sorted((tmp_path / "out").iterdir())
    assert len(files) == 2
    assert all((f.stat().st_mode & 0o777) == 0o600 for f in files)
    assert files[0].read_text() == "To: a@example.test\nSubject: One\n\nfirst\n"
    assert (tmp_path / "out").stat().st_mode & 0o777 != 0o777


def test_dev_mode_never_sends_real_mail(dev_client, outbox, mailbox, monkeypatch):
    # source: docs/specs/login-O.md "Mail" -- dev never sends real mail
    dev_client.post("/signup", data={"email": EMAIL, "password": PASSWORD, "again": PASSWORD})
    assert len(outbox_mails(outbox)) == 1 and mailbox.sent == []
    assert isinstance(dev_client.app.state.mailer, mail.OutboxMailer)


# -- startup ----------------------------------------------------------------

def _start(config):
    with TestClient(create_app(config)):
        pass


@pytest.mark.parametrize("change,names", [
    ({"smtp2go_key": None}, "SWITCHYARD_SMTP2GO_KEY"),
    ({"smtp2go_key": ""}, "SWITCHYARD_SMTP2GO_KEY"),
    ({"mail_outbox": "/tmp/anything"}, "SWITCHYARD_MAIL_OUTBOX"),
    ({"origin": None}, "SWITCHYARD_ORIGIN"),
    ({"origin": "switchyard.fmje.dev"}, "SWITCHYARD_ORIGIN"),
    ({"origin": "https://switchyard.fmje.dev/"}, "SWITCHYARD_ORIGIN"),
    ({"origin": "https://switchyard.fmje.dev/x"}, "SWITCHYARD_ORIGIN"),
    ({"origin": "ftp://switchyard.fmje.dev"}, "SWITCHYARD_ORIGIN"),
    ({"secret_key_file": None}, "SWITCHYARD_SECRET_KEY_FILE")])
def test_production_refuses_to_start_on_a_configuration_that_cannot_be_right(
        prod_config, change, names):
    # source: docs/specs/login-O.md "Mail" / "Configuration" -- startup refuses production mode without a key, and an outbox outside dev mode
    import dataclasses
    with pytest.raises(RuntimeError, match=names):
        _start(dataclasses.replace(prod_config, **change))


def test_dev_mode_needs_an_outbox(dev_config):
    # source: docs/specs/login-O.md "Configuration" -- dev: SWITCHYARD_MAIL_OUTBOX .dev/outbox
    import dataclasses
    with pytest.raises(RuntimeError, match="SWITCHYARD_MAIL_OUTBOX"):
        _start(dataclasses.replace(dev_config, mail_outbox=None))


def test_the_key_is_never_in_a_repr_or_an_error(prod_config):
    # source: docs/specs/login-O.md "Mail" -- never logs a key
    import dataclasses
    assert "api-key-for-tests" not in repr(prod_config)
    with pytest.raises(RuntimeError) as caught:
        _start(dataclasses.replace(prod_config, origin=None))
    assert "api-key-for-tests" not in str(caught.value)


def test_configuration_comes_from_the_environment(monkeypatch, tmp_path):
    # source: docs/specs/login-O.md "Configuration" -- the five variables
    for name in ("SWITCHYARD_DEV_LOGIN_FILE", "SWITCHYARD_ORIGIN", "SWITCHYARD_SECRET_KEY_FILE",
                 "SWITCHYARD_SMTP2GO_KEY", "SWITCHYARD_MAIL_FROM", "SWITCHYARD_MAIL_OUTBOX"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("SWITCHYARD_DB", "/data/x.db")
    monkeypatch.setenv("SWITCHYARD_ORIGIN", "https://switchyard.fmje.dev")
    monkeypatch.setenv("SWITCHYARD_SECRET_KEY_FILE", "/data/secret-key")
    monkeypatch.setenv("SWITCHYARD_SMTP2GO_KEY", "k")
    config = Config.from_env()
    assert config == Config("/data/x.db", None, "https://switchyard.fmje.dev", "/data/secret-key",
                            "k", "Switchyard <switchyard@fmje.dev>", None)
    monkeypatch.setenv("SWITCHYARD_MAIL_FROM", "Me <me@example.test>")
    monkeypatch.setenv("SWITCHYARD_MAIL_OUTBOX", "/tmp/o")
    monkeypatch.setenv("SWITCHYARD_DEV_LOGIN_FILE", "/tmp/l")
    again = Config.from_env()
    assert (again.mail_from, again.mail_outbox, again.dev_login_file) == (
        "Me <me@example.test>", "/tmp/o", "/tmp/l")


def test_nothing_under_deploy_mentions_the_dev_only_variables():
    # source: docs/specs/login-O.md "Tests" -- nothing under deploy/ mentions SWITCHYARD_MAIL_OUTBOX or SWITCHYARD_DEV_LOGIN_FILE
    files = [p for p in (ROOT / "deploy").rglob("*") if p.is_file()]
    assert len(files) >= 5
    for variable in ("SWITCHYARD_MAIL_OUTBOX", "SWITCHYARD_DEV_LOGIN_FILE"):
        assert [p.name for p in files if variable in p.read_text(errors="replace")] == []


def test_the_env_example_names_every_production_variable():
    # source: docs/specs/login-O.md "Deploy" -- deploy/switchyard.env.example gains the production variables (a placeholder for the key)
    text = (ROOT / "deploy" / "switchyard.env.example").read_text()
    for variable in ("SWITCHYARD_ORIGIN=https://switchyard.fmje.dev",
                     "SWITCHYARD_SECRET_KEY_FILE=/data/secret-key", "SWITCHYARD_SMTP2GO_KEY=",
                     "SWITCHYARD_MAIL_FROM=Switchyard <switchyard@fmje.dev>"):
        assert variable in text
    assert "replace-me" in text


# -- security emails --------------------------------------------------------

@pytest.fixture
def signed_in(clock, dev_client, outbox):
    sign_up(dev_client, outbox)
    return dev_client


def _security(outbox):
    return [(to, body) for to, subject, body in outbox_mails(outbox)
            if subject == "Switchyard security"]


def _run(client, db_path, action):
    if action == "totp":
        setup_totp(client, db_path)
    elif action == "totp_remove":
        setup_totp(client, db_path)
        client.post("/account/totp/remove")
    elif action == "emailed_off":
        setup_totp(client, db_path)
        client.post("/account/emailed-codes/off")
    elif action == "emailed_on":
        client.post("/account/emailed-codes/on")
    elif action == "recovery":
        client.post("/account/recovery")
    elif action == "token":
        client.post("/account/tokens", data={"name": "build box", "everything": "read",
                                             "projects": "none", "own": "none", "expiry": "never"})
    elif action == "password":
        client.post("/account/password", data={
            "current": PASSWORD, "password": "another long password",
            "again": "another long password"})


EVENTS = [
    ("password", ["Your password was changed"]),
    ("totp", ["An authenticator app was set up"]),
    ("totp_remove", ["An authenticator app was set up",
                     "The authenticator app was removed and emailed codes turned on"]),
    ("emailed_off", ["An authenticator app was set up", "Emailed codes were turned off"]),
    ("emailed_on", ["Emailed codes were turned on"]),
    ("recovery", ["New recovery codes were made"]),
    ("token", ["A machine token was made: build box"]),
]


@pytest.mark.parametrize("action,events", EVENTS)
def test_each_security_event_sends_its_email(signed_in, outbox, db_path, action, events):
    # source: docs/specs/login-O.md "Mail" -- security emails: password changed, TOTP set up or removed, emailed codes turned off or on, recovery codes made, a machine token made; one line saying what and when (Toronto time) plus the reset-command line
    _run(signed_in, db_path, action)
    sent = _security(outbox)
    assert [to for to, _ in sent] == [EMAIL] * len(events)
    assert [body for _, body in sent] == [
        f"{event} at 2026-12-02 07:00 EST.\n{LINE}" for event in events]


def test_without_time_zone_data_the_mail_says_utc(monkeypatch, clock):
    # source: docs/specs/login-O.md "Mail" -- the time is in the mail whatever the image holds (a slim image may lack tz data)
    from zoneinfo import ZoneInfoNotFoundError

    def missing(name):
        raise ZoneInfoNotFoundError(name)

    monkeypatch.setattr(account, "ZoneInfo", missing)
    assert account.toronto(clock.now) == "2026-12-02 12:00 UTC"


def test_the_time_is_toronto_local_in_summer_too(signed_in, outbox, db_path, clock):
    # source: docs/specs/login-O.md "Mail" -- when (Toronto time)
    from datetime import datetime, timezone
    clock.now = datetime(2026, 7, 1, 12, 0, 0, tzinfo=timezone.utc)
    signed_in.post("/account/recovery")
    assert _security(outbox)[0][1].startswith("New recovery codes were made at 2026-07-01 08:00 EDT.")


def test_a_refused_change_sends_no_security_email(signed_in, outbox):
    # source: docs/specs/login-O.md "Mail" -- one email for what happened; nothing happened
    signed_in.post("/account/password", data={"current": "wrong wrong wrong",
                                              "password": "another long password",
                                              "again": "another long password"})
    signed_in.post("/account/emailed-codes/off")
    signed_in.post("/account/totp", data={"code": "000000"})
    assert _security(outbox) == []


def test_using_a_recovery_code_sends_a_security_email(signed_in, outbox, db_path):
    # source: docs/specs/login-O.md "Mail" -- security emails: a recovery code used
    setup_totp(signed_in, db_path)
    codes = re.findall(r"<code>([A-Z2-7-]{19})</code>", signed_in.post("/account/recovery").text)
    browser = new_browser(signed_in)
    password_step(browser)
    before = len(_security(outbox))
    browser.post("/login/second", data={"kind": "recovery", "code": codes[0]})
    assert [b for _, b in _security(outbox)][before:] == [
        f"A recovery code was used to sign in at 2026-12-02 07:00 EST.\n{LINE}"]


def test_a_failed_security_email_is_shown_and_does_not_undo_the_action(
        clock, prod_client, mailbox, db_path):
    # source: docs/specs/login-O.md "Mail" -- the action never waits on or fails because of this email; a failed security email is logged and shown on the page
    prod_client.post("/signup", data={"email": EMAIL, "password": PASSWORD, "again": PASSWORD})
    prod_client.post("/signup/confirm", data={"code": code_in(mailbox.bodies()[-1])})
    mailbox.answer = {"data": {"succeeded": 0, "failed": 1, "error_code": "E_X"}}
    new = "another long password"
    changed = prod_client.post("/account/password", data={
        "current": PASSWORD, "password": new, "again": new}, follow_redirects=False)
    assert changed.headers["location"] == "/account?msg=password&mail=0"
    page = prod_client.get(changed.headers["location"]).text
    page = html.unescape(page)
    assert "Password changed." in page and "Couldn't send the security email." in page
    assert password_step(new_browser(prod_client), password=new).status_code == 303
    codes = prod_client.post("/account/recovery")
    assert "Couldn't send the security email." in html.unescape(codes.text) and "<code>" in codes.text
    token = prod_client.post("/account/tokens", data={
        "name": "t", "everything": "read", "projects": "none", "own": "none", "expiry": "never"})
    assert "Couldn't send the security email." in html.unescape(token.text) and "sy_" in token.text
    plain = html.unescape(prod_client.get("/account").text)
    assert "Couldn't send the security email." not in plain


def test_passkey_events_send_security_emails(clock, prod_client, mailbox):
    # source: docs/specs/login-O.md "Mail" -- security emails: a passkey added or removed
    prod_client.post("/signup", data={"email": EMAIL, "password": PASSWORD, "again": PASSWORD})
    prod_client.post("/signup/confirm", data={"code": code_in(mailbox.bodies()[-1])})
    phone = SoftAuthenticator()
    options = prod_client.post("/account/passkeys/options").json()
    prod_client.post("/account/passkeys/verify", json={"name": "P", "credential": phone.register(options)})
    with db_conn(prod_client.app.state.db_path) as conn:
        pid = conn.execute("SELECT id FROM passkeys").fetchone()[0]
    prod_client.post(f"/account/passkeys/{pid}/remove")
    bodies = [b for s, b in zip(mailbox.subjects(), mailbox.bodies()) if s == "Switchyard security"]
    assert bodies == [f"A passkey was added at 2026-12-02 07:00 EST.\n{LINE}",
                      f"A passkey was removed at 2026-12-02 07:00 EST.\n{LINE}"]


def test_no_flow_logs_a_secret(signed_in, outbox, db_path, caplog, clock):
    # source: docs/specs/login-O.md "Mail" / "Signing in" -- never log a code, a link, a key, a cookie or a password
    caplog.set_level(logging.DEBUG)
    secret = setup_totp(signed_in, db_path)
    raw_cookie = signed_in.cookies["switchyard_session"]
    codes = re.findall(r"<code>([A-Z2-7-]{19})</code>", signed_in.post("/account/recovery").text)
    token = re.search(r"<code>(sy_[^<]+)</code>", signed_in.post("/account/tokens", data={
        "name": "n", "everything": "read", "projects": "none", "own": "none",
        "expiry": "never"}).text).group(1)
    signed_in.post("/forgot", data={"email": EMAIL})
    link = link_in(outbox_mails(outbox)[-1][2])
    browser = new_browser(signed_in)
    password_step(browser)
    browser.post("/login/email")
    mail_code = outbox_code(outbox)
    watched = [PASSWORD, secret, raw_cookie, token, link, mail_code, *codes]
    assert not [w for w in watched if w in caplog.text]


# -- forgot password and reset ----------------------------------------------

def test_forgot_answers_the_same_for_any_address(signed_in, outbox):
    # source: docs/specs/login-O.md "Recovery, in order" -- the page answers the same whether or not the address is the account's
    known = signed_in.post("/forgot", data={"email": EMAIL})
    unknown = signed_in.post("/forgot", data={"email": "nobody@example.test"})
    blank = signed_in.post("/forgot", data={})
    assert known.status_code == unknown.status_code == blank.status_code == 200
    assert known.text == unknown.text == blank.text
    assert "30 minutes" in known.text
    subjects = [s for _, s, _ in outbox_mails(outbox)]
    assert subjects.count("Switchyard password reset") == 1


def test_the_forgot_link_is_mailed_stored_hashed_and_lasts_30_minutes(
        signed_in, outbox, clock, db_path):
    # source: docs/specs/login-O.md "Recovery, in order" -- an emailed link (/reset/<token>, 30 minutes, single use, stored hashed)
    import hashlib
    signed_in.post("/forgot", data={"email": EMAIL})
    to, subject, body = outbox_mails(outbox)[-1]
    assert (to, subject) == (EMAIL, "Switchyard password reset")
    token = link_in(body)
    assert body == (f"Reset your password: http://100.64.132.111:45651/reset/{token}\n"
                    "This link lasts 30 minutes.")
    with db_conn(db_path) as conn:
        assert [tuple(r) for r in conn.execute("SELECT token_hash, purpose FROM reset_links")] == [
            (hashlib.sha256(token.encode()).hexdigest(), "forgot")]
        assert token not in "\n".join(conn.iterdump())
    stranger = new_browser(signed_in)
    clock.advance(1799)
    assert stranger.get(f"/reset/{token}").status_code == 200
    clock.advance(2)
    expired = stranger.get(f"/reset/{token}")
    assert expired.status_code == 400 and "not valid" in expired.text
    refused = stranger.post(f"/reset/{token}", data={"password": "yet another long one",
                                                      "again": "yet another long one"})
    assert refused.status_code == 400


def _forgot_link(client, outbox):
    client.post("/forgot", data={"email": EMAIL})
    return link_in(outbox_mails(outbox)[-1][2])


def test_the_link_sets_a_new_password_once(signed_in, outbox):
    # source: docs/specs/login-O.md "Recovery, in order" -- the link sets a new password; single use
    link = _forgot_link(signed_in, outbox)
    stranger = new_browser(signed_in)
    new = "yet another long one"
    done = stranger.post(f"/reset/{link}", data={"password": new, "again": new},
                         follow_redirects=False)
    assert done.status_code == 303 and done.headers["location"] == "/login?msg=reset"
    again = stranger.post(f"/reset/{link}", data={"password": "a third long password",
                                                   "again": "a third long password"})
    assert again.status_code == 400
    assert password_step(new_browser(signed_in), password=PASSWORD).status_code == 401
    assert password_step(new_browser(signed_in), password=new).status_code == 303
    assert password_step(new_browser(signed_in), password="a third long password"
                         ).status_code == 401


def test_a_typo_does_not_spend_the_link(signed_in, outbox):
    # source: docs/specs/login-O.md "Recovery, in order" -- single use: spent by a password that was accepted
    link = _forgot_link(signed_in, outbox)
    stranger = new_browser(signed_in)
    assert stranger.post(f"/reset/{link}", data={"password": "yet another long one",
                                                  "again": "yet another long onf"}).status_code == 400
    assert stranger.post(f"/reset/{link}", data={"password": "short", "again": "short"}
                         ).status_code == 400
    assert stranger.get(f"/reset/{link}").status_code == 200
    new = "yet another long one"
    assert stranger.post(f"/reset/{link}", data={"password": new, "again": new},
                         follow_redirects=False).status_code == 303


def test_after_a_reset_the_second_factor_is_still_needed(signed_in, outbox, db_path):
    # source: docs/specs/login-O.md "Recovery, in order" -- the second factor is still needed afterwards to sign in
    secret = setup_totp(signed_in, db_path)
    link = _forgot_link(signed_in, outbox)
    new = "yet another long one"
    new_browser(signed_in).post(f"/reset/{link}", data={"password": new, "again": new})
    browser = new_browser(signed_in)
    step = password_step(browser, password=new)
    assert step.headers["location"].startswith("/login/second")
    assert browser.get("/api/whoami").status_code == 401
    assert "Authenticator code" in browser.get("/login/second").text
    with db_conn(db_path) as conn:
        assert conn.execute("SELECT totp_secret_enc FROM account").fetchone()[0] is not None
    assert secret


def test_a_reset_ends_every_sign_in_and_voids_other_links(signed_in, outbox, db_path, clock):
    # source: docs/specs/login-O.md "The account pages" -- changing the password (here, through forgot password) signs out every other sign-in and voids any outstanding reset link
    first = _forgot_link(signed_in, outbox)
    clock.advance(5)
    second = _forgot_link(signed_in, outbox)
    assert first != second
    new = "yet another long one"
    new_browser(signed_in).post(f"/reset/{second}", data={"password": new, "again": new})
    assert signed_in.get("/api/whoami").status_code == 401
    assert new_browser(signed_in).get(f"/reset/{first}").status_code == 400


def test_a_password_change_in_the_account_voids_an_outstanding_link(signed_in, outbox):
    # source: docs/specs/login-O.md "The account pages" -- changing the password voids any outstanding reset link
    link = _forgot_link(signed_in, outbox)
    new = "yet another long one"
    signed_in.post("/account/password", data={"current": PASSWORD, "password": new, "again": new})
    assert new_browser(signed_in).get(f"/reset/{link}").status_code == 400


def test_a_link_for_nothing_is_not_valid(dev_client):
    # source: docs/specs/login-O.md "Recovery, in order" -- an unknown link is refused
    page = dev_client.get("/reset/" + "x" * 43)
    assert page.status_code == 400 and "not valid" in page.text
    assert dev_client.post("/reset/" + "x" * 43, data={
        "password": "yet another long one", "again": "yet another long one"}).status_code == 400


def test_forgot_links_are_capped_at_five_an_hour(signed_in, outbox, clock):
    # source: docs/specs/login-O.md "Throttling" (departure: the unauthenticated forgot endpoint is capped too, so it can't fill the inbox or SMTP2GO's day)
    for _ in range(7):
        signed_in.post("/forgot", data={"email": EMAIL})
    subjects = [s for _, s, _ in outbox_mails(outbox)]
    assert subjects.count("Switchyard password reset") == 5
    clock.advance(3601)
    signed_in.post("/forgot", data={"email": EMAIL})
    assert [s for _, s, _ in outbox_mails(outbox)].count("Switchyard password reset") == 6


# -- the reset command ------------------------------------------------------

def _loaded_account(client, outbox, db_path):
    """An account with everything the command removes (and a token it keeps)."""
    other = new_browser(client)
    sign_in_with_email_code(other, outbox)        # before TOTP exists, so an emailed code does it
    secret = setup_totp(client, db_path)
    client.post("/account/emailed-codes/off")     # so the command has them to turn back on
    client.post("/account/recovery")
    with closing(db.connect(db_path)) as conn:
        db.insert_passkey(conn, b"cred", b"key", 0, "Phone")
        token = account.make_token(conn, "kept", "read", "none", "none", None, [])
    return secret, token, other


def test_the_reset_command_clears_what_it_should_and_keeps_tokens(
        signed_in, outbox, db_path, dev_config, clock):
    # source: docs/specs/login-O.md "Recovery, in order" -- removes the password, TOTP, every passkey and recovery code, turns emailed codes on, signs out every sign-in, keeps machine tokens, sends the security email, prints a 15-minute link
    secret, token, other = _loaded_account(signed_in, outbox, db_path)
    printed = []
    status = reset.run(dev_config, mail.OutboxMailer(outbox), printed.append)
    assert status == 0
    with db_conn(db_path) as conn:
        row = conn.execute("SELECT * FROM account").fetchone()
        assert row["password_hash"] is None and row["totp_secret_enc"] is None
        assert row["totp_last_step"] is None and row["emailed_codes"] == 1
        assert conn.execute("SELECT COUNT(*) FROM passkeys").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM recovery_codes").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM sign_ins WHERE revoked_at IS NULL"
                            ).fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM pending_logins").fetchone()[0] == 0
        assert conn.execute("SELECT revoked_at FROM machine_tokens").fetchone()[0] is None
        assert row["email"] == EMAIL
    assert signed_in.get("/api/whoami").status_code == 401
    assert other.get("/api/whoami").status_code == 401
    assert signed_in.get("/api/whoami", headers={"Authorization": f"Bearer {token}"}
                         ).json()["kind"] == "machine"
    assert password_step(new_browser(signed_in)).status_code == 401      # no password at all now
    # Not even the stand-in the check verifies against when there is no hash.
    assert password_step(new_browser(signed_in), password="not-a-real-password").status_code == 401
    assert _security(outbox)[-1][1] == (
        f"The reset command was run at 2026-12-02 07:00 EST.\n{LINE}")
    link = [line for line in printed if "/reset/" in line]
    assert len(link) == 1 and link[0].startswith("http://100.64.132.111:45651/reset/")
    assert "15 minutes" in " ".join(printed)


def test_the_reset_command_ends_a_sign_in_that_is_half_done(signed_in, outbox, db_path, dev_config):
    # source: docs/specs/login-O.md "Recovery, in order" -- signs out every sign-in (a password already accepted but not yet finished is one)
    half = new_browser(signed_in)
    assert password_step(half).status_code == 303
    code = outbox_code(outbox)
    reset.run(dev_config, mail.OutboxMailer(outbox), lambda line: None)
    with db_conn(db_path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM pending_logins").fetchone()[0] == 0
    done = half.post("/login/second", data={"kind": "email", "code": code}, follow_redirects=False)
    assert done.headers["location"] == "/login"
    assert half.get("/api/whoami").status_code == 401


def test_the_reset_link_lasts_15_minutes_and_works_once(signed_in, outbox, db_path, dev_config, clock):
    # source: docs/specs/login-O.md "Recovery, in order" -- a link (/reset/<token>, 15 minutes, single use) that sets a new password
    _loaded_account(signed_in, outbox, db_path)
    printed = []
    reset.run(dev_config, mail.OutboxMailer(outbox), printed.append)
    token = link_in(" ".join(printed))
    stranger = new_browser(signed_in)
    clock.advance(899)
    assert stranger.get(f"/reset/{token}").status_code == 200
    new = "yet another long one"
    assert stranger.post(f"/reset/{token}", data={"password": new, "again": new},
                         follow_redirects=False).status_code == 303
    assert stranger.post(f"/reset/{token}", data={"password": new, "again": new}).status_code == 400
    # After it, emailed codes are the second factor (TOTP and recovery codes were removed).
    browser = new_browser(signed_in)
    assert password_step(browser, password=new).status_code == 303
    assert "Emailed code" in browser.get("/login/second").text
    assert "Authenticator code" not in browser.get("/login/second").text


def test_the_reset_link_is_dead_after_15_minutes(signed_in, outbox, db_path, dev_config, clock):
    # source: docs/specs/login-O.md "Recovery, in order" -- 15 minutes
    printed = []
    reset.run(dev_config, mail.OutboxMailer(outbox), printed.append)
    token = link_in(" ".join(printed))
    clock.advance(901)
    assert new_browser(signed_in).get(f"/reset/{token}").status_code == 400


def test_the_reset_command_voids_older_links(signed_in, outbox, db_path, dev_config):
    # source: docs/specs/login-O.md "Recovery, in order" -- the command's link is the one that works
    old = _forgot_link(signed_in, outbox)
    reset.run(dev_config, mail.OutboxMailer(outbox), lambda line: None)
    assert new_browser(signed_in).get(f"/reset/{old}").status_code == 400


def test_the_reset_command_with_no_account_says_so_and_changes_nothing(
        dev_client, outbox, db_path, dev_config):
    # source: docs/specs/login-O.md "Recovery, in order" -- with no account it says so and changes nothing
    printed = []
    assert reset.run(dev_config, mail.OutboxMailer(outbox), printed.append) == 0
    assert printed == ["There is no account. Nothing was changed."]
    with db_conn(db_path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM reset_links").fetchone()[0] == 0
    assert outbox_mails(outbox) == []


def test_the_reset_command_reports_a_failed_security_email(signed_in, outbox, db_path, dev_config):
    # source: docs/specs/login-O.md "Mail" -- a failed security email is never silent
    class Down:
        def send(self, *args):
            return False

    printed = []
    reset.run(dev_config, Down(), printed.append)
    assert printed[-1] == "Couldn't send the security email."


def test_the_command_runs_as_a_module(tmp_path):
    # source: docs/specs/login-O.md "Recovery, in order" -- `python -m server.reset` is the command Finn runs
    env = {**os.environ, "SWITCHYARD_DB": str(tmp_path / "x.db"),
           "SWITCHYARD_DEV_LOGIN_FILE": str(tmp_path / "login"),
           "SWITCHYARD_ORIGIN": "http://100.64.132.111:45651",
           "SWITCHYARD_SECRET_KEY_FILE": str(tmp_path / "key"),
           "SWITCHYARD_MAIL_OUTBOX": str(tmp_path / "out")}
    db.migrate(env["SWITCHYARD_DB"])
    with closing(db.connect(env["SWITCHYARD_DB"])) as conn:
        db.create_account(conn, EMAIL, "hash")
    run = subprocess.run([sys.executable, "-m", "server.reset"], cwd=ROOT, env=env,
                         capture_output=True, text=True, timeout=60)
    assert run.returncode == 0, run.stderr
    assert re.search(r"http://100\.64\.132\.111:45651/reset/\S{43}", run.stdout)
    assert [s for _, s, _ in outbox_mails(str(tmp_path / "out"))] == ["Switchyard security"]


# -- invariants of the modules ----------------------------------------------

def _sources():
    return {p.name: p.read_text() for p in (ROOT / "server").glob("*.py")}


def test_only_db_runs_sql():
    # source: docs/specs/login-O.md "Module layout and invariants" -- db.py is still the only module that runs SQL; auth.py never does
    for name, text in _sources().items():
        if name != "db.py":
            assert ".execute(" not in text and "import sqlite3" not in text, name


def test_only_signup_creates_the_account():
    # source: docs/specs/login-O.md "Module layout and invariants" -- signup.py is the only place an account is created
    callers = [n for n, text in _sources().items() if "create_account(" in text]
    assert sorted(callers) == ["db.py", "signup.py"]


def test_only_mail_sends_mail():
    # source: docs/specs/login-O.md "Module layout and invariants" -- mail.py is the only module that sends mail
    for name, text in _sources().items():
        if name != "mail.py":
            assert "import httpx" not in text and "smtplib" not in text, name


def test_the_app_never_imports_the_reset_command():
    # source: docs/specs/login-O.md "Module layout and invariants" -- reset.py is run only as a command, never imported by the app
    for name, text in _sources().items():
        if name != "reset.py":
            assert not re.search(r"(import reset|server\.reset|reset_account)", text) or name == "db.py", name


def test_pages_does_not_import_the_deciders():
    # source: docs/specs/login-O.md "Module layout and invariants" -- pages.py never decides who someone is
    text = _sources()["pages.py"]
    assert "import auth" not in text and "from server import" not in text


def test_a_recovery_code_sign_in_whose_security_email_fails_says_so(clock, prod_client, mailbox, db_path):
    # source: docs/specs/login-O.md "Mail" -- a failed security email is logged and shown on the page
    prod_client.post("/signup", data={"email": EMAIL, "password": PASSWORD, "again": PASSWORD})
    prod_client.post("/signup/confirm", data={"code": code_in(mailbox.bodies()[-1])})
    codes = re.findall(r"<code>([A-Z2-7-]{19})</code>", prod_client.post("/account/recovery").text)
    browser = new_browser(prod_client)
    password_step(browser)
    mailbox.answer = {"data": {"succeeded": 0, "failed": 1, "error_code": "E_X"}}
    done = browser.post("/login/second", data={"kind": "recovery", "code": codes[0], "next": "/account"},
                        follow_redirects=False)
    assert done.headers["location"] == "/account?mail=0"
    assert "Couldn't send the security email." in html.unescape(browser.get(done.headers["location"]).text)


def test_a_reset_link_whose_security_email_fails_says_so(clock, prod_client, mailbox):
    # source: docs/specs/login-O.md "Mail" -- the password changed (any route) sends the security email; a failed one is logged and shown on the page
    prod_client.post("/signup", data={"email": EMAIL, "password": PASSWORD, "again": PASSWORD})
    prod_client.post("/signup/confirm", data={"code": code_in(mailbox.bodies()[-1])})
    stranger = new_browser(prod_client)
    stranger.post("/forgot", data={"email": EMAIL})
    token = link_in(mailbox.bodies()[-1])
    mailbox.answer = {"data": {"succeeded": 0, "failed": 1, "error_code": "E_X"}}
    new = "another long password"
    done = stranger.post(f"/reset/{token}", data={"password": new, "again": new},
                         follow_redirects=False)
    assert done.headers["location"] == "/login?msg=reset&mail=0"
    page = html.unescape(stranger.get(done.headers["location"]).text)
    assert "Password set. Sign in." in page and "Couldn't send the security email." in page
    assert password_step(new_browser(prod_client), password=new).status_code == 303
    mailbox.answer = {"data": {"succeeded": 1, "failed": 0}}
    stranger.post("/forgot", data={"email": EMAIL})
    again = stranger.post(f"/reset/{link_in(mailbox.bodies()[-1])}",
                          data={"password": PASSWORD, "again": PASSWORD}, follow_redirects=False)
    assert again.headers["location"] == "/login?msg=reset"
    assert "Couldn't send" not in html.unescape(stranger.get("/login?msg=reset").text)
