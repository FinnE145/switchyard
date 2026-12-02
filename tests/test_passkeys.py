"""Passkeys, against a software authenticator, over the production (HTTPS) app."""

from contextlib import closing

import pytest

from helpers import (EMAIL, PASSWORD, SoftAuthenticator, _b64u, code_in, db_conn, new_browser,
                     password_step)
from server import db


@pytest.fixture
def prod_account(clock, prod_client, mailbox):
    """The production app with the account made and the browser signed in."""
    prod_client.post("/signup", data={"email": EMAIL, "password": PASSWORD, "again": PASSWORD})
    prod_client.post("/signup/confirm", data={"code": code_in(mailbox.bodies()[-1])})
    return prod_client


def _register(client, authenticator, name="Phone", origin=None):
    options = client.post("/account/passkeys/options").json()
    return client.post("/account/passkeys/verify", json={
        "name": name, "credential": authenticator.register(options, origin)})


def _sign_in(client, authenticator, **kwargs):
    options = client.post("/login/passkey/options").json()
    return client.post("/login/passkey/verify", json={
        "credential": authenticator.sign(options, **kwargs), "next": "/api/projects"})


def test_registration_options_ask_for_a_discoverable_credential_with_user_verification(
        prod_account):
    # source: docs/specs/login-O.md "Passkeys" -- discoverable credentials (residentKey required) and userVerification required; RP id is the host of the origin
    options = prod_account.post("/account/passkeys/options").json()
    assert options["rp"]["id"] == "switchyard.fmje.dev"
    assert options["authenticatorSelection"]["residentKey"] == "required"
    assert options["authenticatorSelection"]["userVerification"] == "required"
    assert options["attestation"] == "none"


def test_a_passkey_registers_and_signs_in_on_its_own(prod_account, db_path):
    # source: docs/specs/login-O.md "Passkeys" / "Tests" -- registration and sign-in work; a passkey alone is enough
    phone = SoftAuthenticator()
    added = _register(prod_account, phone)
    assert added.status_code == 200 and added.json() == {"next": "/account?msg=passkey"}
    with db_conn(db_path) as conn:
        row = conn.execute("SELECT * FROM passkeys").fetchone()
    assert row["name"] == "Phone" and bytes(row["credential_id"]) == phone.credential_id
    assert row["sign_count"] == 0 and row["last_used_at"] is None
    page = prod_account.get("/account").text
    assert "Phone" in page and "Add a passkey" in page

    stranger = new_browser(prod_account)
    assert stranger.get("/api/whoami").status_code == 401
    response = _sign_in(stranger, phone)
    assert response.status_code == 200 and response.json() == {"next": "/api/projects"}
    assert stranger.get("/api/whoami").json() == {"kind": "finn"}
    assert "__Host-switchyard=" in response.headers["set-cookie"]
    with db_conn(db_path) as conn:
        row = conn.execute("SELECT sign_count, last_used_at FROM passkeys").fetchone()
    assert row["sign_count"] == 1 and row["last_used_at"] is not None


def test_a_passkey_sign_in_counts_as_a_fresh_check(prod_account, clock):
    # source: docs/specs/login-O.md "The account pages" -- signing in counts as a fresh check
    phone = SoftAuthenticator()
    _register(prod_account, phone)
    clock.advance(3600)
    stranger = new_browser(prod_account)
    _sign_in(stranger, phone)
    assert stranger.get("/account/password", follow_redirects=False).status_code == 200


def test_the_next_after_a_passkey_sign_in_is_only_followed_if_local(prod_account):
    # source: docs/specs/login-O.md "The gate after O" -- next is followed only if it is a local path
    phone = SoftAuthenticator()
    _register(prod_account, phone)
    stranger = new_browser(prod_account)
    options = stranger.post("/login/passkey/options").json()
    response = stranger.post("/login/passkey/verify", json={
        "credential": phone.sign(options), "next": "//evil.example"})
    assert response.json() == {"next": "/account"}


def test_a_wrong_origin_is_refused(prod_account):
    # source: docs/specs/login-O.md "Tests" -- passkeys: a wrong origin is refused
    phone = SoftAuthenticator()
    refused = _register(prod_account, phone, origin="https://evil.example")
    assert refused.status_code == 400
    assert prod_account.get("/account").text.count("<td>Phone</td>") == 0
    _register(prod_account, phone)
    stranger = new_browser(prod_account)
    assert _sign_in(stranger, phone, origin="https://evil.example").status_code == 401
    assert stranger.get("/api/whoami").status_code == 401


def test_a_registration_without_user_verification_is_refused(prod_account):
    # source: docs/specs/login-O.md "Passkeys" -- userVerification required
    phone = SoftAuthenticator()
    options = prod_account.post("/account/passkeys/options").json()
    response = prod_account.post("/account/passkeys/verify", json={
        "name": "x", "credential": phone.register(options, user_verified=False)})
    assert response.status_code == 400
    assert "<td>x</td>" not in prod_account.get("/account").text


def test_a_challenge_works_once(prod_account):
    # source: docs/specs/login-O.md "Tests" -- passkeys: a reused challenge is refused
    phone = SoftAuthenticator()
    options = prod_account.post("/account/passkeys/options").json()
    credential = phone.register(options)
    first = prod_account.post("/account/passkeys/verify", json={"name": "A", "credential": credential})
    again = prod_account.post("/account/passkeys/verify", json={"name": "B", "credential": credential})
    assert (first.status_code, again.status_code) == (200, 400)
    stranger = new_browser(prod_account)
    options = stranger.post("/login/passkey/options").json()
    signed = phone.sign(options)
    assert stranger.post("/login/passkey/verify", json={"credential": signed}).status_code == 200
    other = new_browser(prod_account)
    assert other.post("/login/passkey/verify", json={"credential": signed}).status_code == 401


def test_a_challenge_expires_after_five_minutes(prod_account, clock):
    # source: docs/specs/login-O.md "Passkeys" -- challenges are stored server-side (5 minutes, single use)
    phone = SoftAuthenticator()
    _register(prod_account, phone)
    stranger = new_browser(prod_account)
    options = stranger.post("/login/passkey/options").json()
    signed = phone.sign(options)
    clock.advance(301)
    assert stranger.post("/login/passkey/verify", json={"credential": signed}).status_code == 401
    options = stranger.post("/login/passkey/options").json()
    clock.advance(299)
    assert stranger.post("/login/passkey/verify", json={
        "credential": phone.sign(options)}).status_code == 200


def test_a_challenge_is_bound_to_its_ceremony(prod_account):
    # source: docs/specs/login-O.md "Passkeys" -- challenges are bound to the ceremony that asked for them
    phone = SoftAuthenticator()
    _register(prod_account, phone)
    options = prod_account.post("/account/passkeys/options").json()    # a registration challenge
    stranger = new_browser(prod_account)
    assert stranger.post("/login/passkey/verify", json={
        "credential": phone.sign(options)}).status_code == 401
    login_options = stranger.post("/login/passkey/options").json()     # a sign-in challenge
    other = SoftAuthenticator()
    assert prod_account.post("/account/passkeys/verify", json={
        "name": "x", "credential": other.register(login_options)}).status_code == 400


def test_a_registration_challenge_belongs_to_the_sign_in_that_asked(prod_account, mailbox):
    # source: docs/specs/login-O.md "Passkeys" -- bound to the ceremony that asked for it
    options = prod_account.post("/account/passkeys/options").json()
    credential = SoftAuthenticator().register(options)
    other = new_browser(prod_account)
    password_step(other)
    other.post("/login/second", data={"kind": "email", "code": code_in(mailbox.bodies()[-1])})
    assert other.get("/api/whoami").status_code == 200
    assert other.post("/account/passkeys/verify", json={
        "name": "stolen", "credential": credential}).status_code == 400


def test_a_sign_count_that_goes_backwards_is_refused(prod_account):
    # source: docs/specs/login-O.md "Passkeys" / "Tests" -- a sign count that goes backwards (when not both zero) is refused
    phone = SoftAuthenticator()
    _register(prod_account, phone)
    assert _sign_in(new_browser(prod_account), phone, counter=10).status_code == 200
    clone = new_browser(prod_account)
    assert _sign_in(clone, phone, counter=4).status_code == 401
    assert clone.get("/api/whoami").status_code == 401
    assert _sign_in(new_browser(prod_account), phone, counter=11).status_code == 200


def test_zero_counts_on_both_sides_are_fine(prod_account):
    # source: docs/specs/login-O.md "Passkeys" -- backwards when not both zero (some authenticators never count)
    phone = SoftAuthenticator()
    _register(prod_account, phone)
    assert _sign_in(new_browser(prod_account), phone, counter=0).status_code == 200
    assert _sign_in(new_browser(prod_account), phone, counter=0).status_code == 200


def test_an_unknown_credential_and_a_missing_user_verification_are_refused(prod_account):
    # source: docs/specs/login-O.md "Passkeys" -- userVerification required; only stored credentials sign in
    phone = SoftAuthenticator()
    _register(prod_account, phone)
    assert _sign_in(new_browser(prod_account), SoftAuthenticator()).status_code == 401
    assert _sign_in(new_browser(prod_account), phone, user_verified=False).status_code == 401


def test_removing_a_passkey_stops_it_signing_in(prod_account, db_path):
    # source: docs/specs/login-O.md "Tests" -- removing a passkey stops it signing in
    phone, laptop = SoftAuthenticator(), SoftAuthenticator()
    _register(prod_account, phone, "Phone")
    _register(prod_account, laptop, "Laptop")
    with db_conn(db_path) as conn:
        phone_id = conn.execute("SELECT id FROM passkeys WHERE name = 'Phone'").fetchone()[0]
    response = prod_account.post(f"/account/passkeys/{phone_id}/remove", follow_redirects=False)
    assert response.headers["location"] == "/account?msg=passkey_removed"
    assert _sign_in(new_browser(prod_account), phone).status_code == 401
    assert _sign_in(new_browser(prod_account), laptop).status_code == 200
    assert prod_account.post("/account/passkeys/9999/remove").status_code == 404


def test_several_passkeys_are_listed_with_name_created_and_last_used(prod_account):
    # source: docs/specs/login-O.md "The account pages" -- several allowed; listed with name, created and last used
    phone, laptop = SoftAuthenticator(), SoftAuthenticator()
    _register(prod_account, phone, "Phone")
    _register(prod_account, laptop, "Laptop")
    _sign_in(new_browser(prod_account), laptop)
    page = prod_account.get("/account").text
    assert "<td>Phone</td><td>2026-12-02 12:00 UTC</td><td>never</td>" in page
    assert "<td>Laptop</td><td>2026-12-02 12:00 UTC</td><td>2026-12-02 12:00 UTC</td>" in page


def test_the_same_authenticator_cannot_be_added_twice(prod_account):
    # source: docs/specs/login-O.md "Passkeys" -- registration excludes credentials already stored
    phone = SoftAuthenticator()
    _register(prod_account, phone)
    options = prod_account.post("/account/passkeys/options").json()
    assert [c["id"] for c in options["excludeCredentials"]] == [_b64u(phone.credential_id)]


def test_a_passkey_renews_the_fresh_check(prod_account, clock):
    # source: docs/specs/login-O.md "The account pages" -- a second factor: a TOTP code, an emailed code or a passkey
    phone = SoftAuthenticator()
    _register(prod_account, phone)
    clock.advance(601)
    asked = prod_account.get("/account/tokens", follow_redirects=False)
    assert asked.headers["location"].startswith("/account/fresh")
    page = prod_account.get("/account/fresh?next=/account/tokens").text
    assert 'data-passkey="fresh"' in page
    options = prod_account.post("/account/fresh/passkey/options").json()
    done = prod_account.post("/account/fresh/passkey/verify", json={
        "credential": phone.sign(options), "next": "/account/tokens"})
    assert done.json() == {"next": "/account/tokens"}
    assert prod_account.get("/account/tokens", follow_redirects=False).status_code == 200
    # A sign-in challenge can't stand in for the fresh check, nor the reverse.
    clock.advance(601)
    options = new_browser(prod_account).post("/login/passkey/options").json()
    assert prod_account.post("/account/fresh/passkey/verify", json={
        "credential": phone.sign(options)}).status_code == 401


def test_adding_and_removing_passkeys_needs_the_fresh_check(prod_account, clock):
    # source: docs/specs/login-O.md "The account pages" -- adding or removing a passkey needs a second factor in the last 10 minutes
    phone = SoftAuthenticator()
    _register(prod_account, phone)
    with closing(db.connect(prod_account.app.state.db_path)) as conn:
        passkey_id = conn.execute("SELECT id FROM passkeys").fetchone()[0]
    clock.advance(601)
    assert prod_account.get("/account/passkeys/add", follow_redirects=False).status_code == 303
    assert prod_account.post("/account/passkeys/options").status_code == 403
    assert prod_account.post("/account/passkeys/verify", json={
        "credential": phone.register({"challenge": "AAAA"})}).status_code == 403
    removal = prod_account.post(f"/account/passkeys/{passkey_id}/remove", follow_redirects=False)
    assert removal.status_code == 303 and removal.headers["location"].startswith("/account/fresh")
    with db_conn(prod_account.app.state.db_path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM passkeys").fetchone()[0] == 1


def test_passkeys_are_hidden_on_plain_http(dev_client, outbox):
    # source: docs/specs/login-O.md "Signing in" / "The account pages" -- the passkey button is absent on the plain-HTTP dev server; the section is hidden
    from helpers import sign_up
    assert 'data-passkey' not in dev_client.get("/login").text
    sign_up(dev_client, outbox)
    assert "Passkeys" not in dev_client.get("/account").text
    assert dev_client.get("/account/passkeys/add").status_code == 404


def test_the_passkey_pages_carry_the_one_script(prod_account):
    # source: docs/specs/login-O.md "Passkeys" -- the browser side is passkey.js, the only script the pages carry
    page = prod_account.get("/account/passkeys/add").text
    assert page.count("<script") == 1 and "/static/passkey.js" in page
    assert 'data-passkey="register"' in page
    script = prod_account.get("/static/passkey.js").text
    assert "navigator.credentials" in script and "/login/passkey" in script
