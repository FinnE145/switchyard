"""TOTP, emailed codes, recovery codes, throttling and the fresh check."""

import re
from contextlib import closing

import pyotp
import pytest
from cryptography.exceptions import InvalidTag

from helpers import (EMAIL, PASSWORD, code_in, db_conn, new_browser, outbox_code, outbox_mails,
                     password_step, setup_totp, sign_in_with_email_code, sign_up, totp_now,
                     totp_secret)
from server import account, db, mail


def _second(client, kind, code, next_=None):
    data = {"kind": kind, "code": code, **({"next": next_} if next_ else {})}
    return client.post("/login/second", data=data, follow_redirects=False)


def _totp_login(client, secret, offset=0):
    """Password, then a TOTP code `offset` steps from now; the second response."""
    assert password_step(client).status_code == 303
    return _second(client, "totp", totp_now(secret, offset))


def _signed_in(client):
    return client.get("/api/whoami").status_code == 200


@pytest.fixture
def account_client(clock, dev_client, outbox):
    # The clock first: the sign-up must happen on the frozen one, or the tests
    # that move it would be comparing against real time.
    sign_up(dev_client, outbox)
    return dev_client


# -- TOTP -------------------------------------------------------------------

def test_the_setup_page_shows_a_qr_and_the_secret_and_needs_a_current_code(
        account_client, db_path):
    # source: docs/specs/login-O.md "Second factors" -- setting up shows a QR code (inline SVG) and the secret as text, confirmed by entering a current code
    page = account_client.get("/account/totp")
    assert page.status_code == 200 and "<svg" in page.text
    secret = re.search(r"<code>([A-Z2-7]{32})</code>", page.text).group(1)
    wrong = account_client.post("/account/totp", data={"code": "000000"})
    assert wrong.status_code == 400 and "Wrong code." in wrong.text
    assert secret in wrong.text      # the same secret again, so the QR already scanned still works
    assert "Authenticator app: off" in account_client.get("/account").text
    assert account_client.post("/account/totp", data={"code": totp_now(secret)},
                               follow_redirects=False).headers["location"] == "/account?msg=totp"
    assert "Authenticator app: on" in account_client.get("/account").text
    assert totp_secret(account_client, db_path) == secret


def test_the_stored_secret_is_encrypted_with_a_key_that_is_not_in_the_database(
        account_client, db_path, tmp_path):
    # source: docs/specs/login-O.md "Second factors" -- stored encrypted (AES-GCM) with a key that never enters the database, so a backup can't produce codes
    secret = setup_totp(account_client, db_path)
    with db_conn(db_path) as conn:
        stored = conn.execute("SELECT totp_secret_enc FROM account").fetchone()[0]
        pending = conn.execute("SELECT totp_pending_enc FROM account").fetchone()[0]
        dump = "\n".join(conn.iterdump())
    assert stored != secret and secret not in stored and pending is None
    assert secret not in dump
    key_file = tmp_path / "dev" / "secret-key"
    key = bytes.fromhex(key_file.read_text())
    assert len(key) == 32 and key.hex() not in dump
    assert (key_file.stat().st_mode & 0o777) == 0o600
    assert account.decrypt(key, stored) == secret
    with pytest.raises(InvalidTag):
        account.decrypt(b"\x01" * 32, stored)
    assert account.encrypt(key, secret) != account.encrypt(key, secret)


def test_a_totp_code_signs_in_and_is_refused_the_second_time(account_client, db_path, clock):
    # source: docs/specs/login-O.md "Second factors" -- a code is never accepted twice
    secret = setup_totp(account_client, db_path)
    clock.advance(30)
    code = totp_now(secret)
    first = new_browser(account_client)
    password_step(first)
    assert _second(first, "totp", code).status_code == 303 and _signed_in(first)
    second = new_browser(account_client)
    password_step(second)
    refused = _second(second, "totp", code)
    assert refused.status_code == 401 and "Wrong code." in refused.text
    assert not _signed_in(second)


def test_the_code_used_to_confirm_setup_cannot_sign_in(account_client, db_path):
    # source: docs/specs/login-O.md "Second factors" -- the last accepted step is stored and any step at or before it is refused
    secret = setup_totp(account_client, db_path)
    browser = new_browser(account_client)
    assert _totp_login(browser, secret).status_code == 401


def test_a_step_at_or_before_the_last_accepted_one_is_refused(account_client, db_path, clock):
    # source: docs/specs/login-O.md "Second factors" -- accepted one step off; a step at or before the last accepted is refused
    secret = setup_totp(account_client, db_path)
    clock.advance(60)    # now two steps past the one that confirmed setup
    outcomes = []
    for offset in (-1, 0, 0, -1, 1):
        outcomes.append(_signed_in_after(account_client, secret, offset))
    # -1 is accepted (one step back, after the setup step); 0 then is too; a repeat of 0
    # and the now-older -1 are refused; +1 is accepted again.
    assert outcomes == [True, True, False, False, True]


def _signed_in_after(client, secret, offset):
    browser = new_browser(client)
    _totp_login(browser, secret, offset)
    return _signed_in(browser)


def test_two_steps_off_is_refused_either_way(account_client, db_path, clock):
    # source: docs/specs/login-O.md "Second factors" -- one step of drift either way
    secret = setup_totp(account_client, db_path)
    clock.advance(30 * 5)
    assert not _signed_in_after(account_client, secret, -2)
    assert not _signed_in_after(account_client, secret, 2)
    assert _signed_in_after(account_client, secret, -1)


def _rfc6238(secret, step):
    """A TOTP code from RFC 4226/6238 directly (HMAC-SHA1, dynamic truncation,
    6 digits), so the test does not lean on the library the app uses."""
    import base64
    import hashlib
    import hmac
    import struct
    mac = hmac.new(base64.b32decode(secret), struct.pack(">Q", step), hashlib.sha1).digest()
    offset = mac[-1] & 0x0F
    number = struct.unpack(">I", mac[offset:offset + 4])[0] & 0x7FFFFFFF
    return f"{number % 10 ** 6:06d}"


def test_totp_is_sha1_six_digits_thirty_seconds(account_client, db_path, clock):
    # source: docs/specs/login-O.md "Second factors" -- SHA-1, 6 digits, 30-second steps (what every authenticator app supports)
    secret = setup_totp(account_client, db_path)
    clock.advance(30)
    step = int(clock.now.timestamp()) // 30
    browser = new_browser(account_client)
    password_step(browser)
    assert _second(browser, "totp", _rfc6238(secret, step)).status_code == 303
    uri = account.totp_uri(secret, EMAIL)
    assert uri.startswith("otpauth://totp/") and f"secret={secret}" in uri
    assert "issuer=Switchyard" in uri


def test_a_malformed_code_is_refused_not_an_error(account_client, db_path):
    # source: docs/specs/login-O.md "Second factors" -- codes are 6 digits
    secret = setup_totp(account_client, db_path)
    browser = new_browser(account_client)
    password_step(browser)
    # Three wrong tries, then the throttle: never a server error.
    codes = [_second(browser, "totp", junk).status_code
             for junk in ("", "12345", "1234567", "abcdef", "  ")]
    assert codes == [401, 401, 401, 429, 429]
    assert not _signed_in(browser)
    assert secret and totp_secret(account_client, db_path) == secret


def test_a_code_with_spaces_in_it_works(account_client, db_path, clock):
    # source: docs/specs/login-O.md "Second factors" -- authenticator apps show "123 456"
    secret = setup_totp(account_client, db_path)
    clock.advance(30)
    code = totp_now(secret)
    browser = new_browser(account_client)
    password_step(browser)
    assert _second(browser, "totp", code[:3] + " " + code[3:]).status_code == 303


def test_removing_totp_works_and_turns_emailed_codes_on(account_client, db_path):
    # source: docs/specs/login-O.md "Second factors" -- removing TOTP turns emailed codes back on
    setup_totp(account_client, db_path)
    assert account_client.post("/account/emailed-codes/off", follow_redirects=False
                               ).headers["location"] == "/account?msg=emailed_off"
    with db_conn(db_path) as conn:
        assert conn.execute("SELECT emailed_codes FROM account").fetchone()[0] == 0
    account_client.post("/account/totp/remove")
    with db_conn(db_path) as conn:
        row = conn.execute("SELECT emailed_codes, totp_secret_enc, totp_last_step "
                           "FROM account").fetchone()
    assert tuple(row) == (1, None, None)


# -- emailed codes ----------------------------------------------------------

def test_emailed_codes_cannot_be_turned_off_without_totp(account_client, db_path):
    # source: docs/specs/login-O.md "Second factors" -- emailed codes can be turned off only while TOTP is set up
    response = account_client.post("/account/emailed-codes/off", follow_redirects=False)
    assert response.status_code == 400 and "authenticator app first" in response.text
    with db_conn(db_path) as conn:
        assert conn.execute("SELECT emailed_codes FROM account").fetchone()[0] == 1


def test_with_totp_set_up_no_code_is_emailed_unless_asked(account_client, db_path, outbox):
    # source: docs/specs/login-O.md "Signing in" -- sent automatically when TOTP isn't set up, otherwise on "Email me a code"
    secret = setup_totp(account_client, db_path)
    before = len(outbox_mails(outbox))
    browser = new_browser(account_client)
    password_step(browser)
    assert len(outbox_mails(outbox)) == before
    page = browser.get("/login/second").text
    assert "Authenticator code" in page and "Email me a code" in page
    browser.post("/login/email", data={})
    assert len(outbox_mails(outbox)) == before + 1
    assert _second(browser, "email", outbox_code(outbox)).status_code == 303


def test_emailed_codes_off_means_none_is_sent_shown_or_accepted(account_client, db_path, outbox):
    # source: docs/specs/login-O.md "Second factors" -- emailed codes can be switched off; then they are not a second factor
    setup_totp(account_client, db_path)
    account_client.post("/account/emailed-codes/off")
    before = len(outbox_mails(outbox))
    browser = new_browser(account_client)
    password_step(browser)
    page = browser.get("/login/second").text
    assert "Emailed code" not in page and "Email me a code" not in page
    browser.post("/login/email", data={})
    assert len(outbox_mails(outbox)) == before
    # A code that was already out when it was switched off is not honoured.
    with closing(db.connect(db_path)) as conn:
        account.send_code(conn, mail.OutboxMailer(outbox), "sign_in", EMAIL)
    assert _second(browser, "email", outbox_code(outbox)).status_code == 401


@pytest.fixture
def conn_and_mailer(account_client, db_path, outbox):
    with closing(db.connect(db_path)) as conn:
        yield conn, mail.OutboxMailer(outbox)


def test_an_emailed_code_expires_after_10_minutes(conn_and_mailer, outbox, clock):
    # source: docs/specs/login-O.md "Second factors" -- emailed codes: valid 10 minutes
    conn, mailer = conn_and_mailer
    account.send_code(conn, mailer, "sign_in", EMAIL)
    code = outbox_code(outbox)
    clock.advance(599)
    assert account.check_code(conn, "sign_in", code) is True
    account.send_code(conn, mailer, "sign_in", EMAIL)
    code = outbox_code(outbox)
    clock.advance(601)
    assert account.check_code(conn, "sign_in", code) is False


def test_an_emailed_code_dies_at_its_fifth_wrong_try(conn_and_mailer, outbox):
    # source: docs/specs/login-O.md "Second factors" -- at most 5 tries each
    conn, mailer = conn_and_mailer
    account.send_code(conn, mailer, "sign_in", EMAIL)
    code = outbox_code(outbox)
    wrong = "000000" if code != "000000" else "111111"
    for _ in range(5):
        assert account.check_code(conn, "sign_in", wrong) is False
    assert account.check_code(conn, "sign_in", code) is False
    account.send_code(conn, mailer, "sign_in", EMAIL)
    code = outbox_code(outbox)
    for _ in range(4):
        account.check_code(conn, "sign_in", wrong)
    assert account.check_code(conn, "sign_in", code) is True


def test_an_emailed_code_works_once(conn_and_mailer, outbox):
    # source: docs/specs/login-O.md "Second factors" -- emailed codes are single use
    conn, mailer = conn_and_mailer
    account.send_code(conn, mailer, "sign_in", EMAIL)
    code = outbox_code(outbox)
    assert account.check_code(conn, "sign_in", code) is True
    assert account.check_code(conn, "sign_in", code) is False


def test_a_new_code_voids_the_previous_one_for_its_purpose_only(conn_and_mailer, outbox):
    # source: docs/specs/login-O.md "Second factors" -- a new code voids the previous one
    conn, mailer = conn_and_mailer
    account.send_code(conn, mailer, "sign_in", EMAIL)
    first = outbox_code(outbox)
    account.send_code(conn, mailer, "fresh", EMAIL)
    fresh = outbox_code(outbox)
    account.send_code(conn, mailer, "sign_in", EMAIL)
    second = outbox_code(outbox)
    assert account.check_code(conn, "fresh", fresh) is True    # another purpose is untouched
    if first != second:
        assert account.check_code(conn, "sign_in", first) is False
    assert account.check_code(conn, "sign_in", second) is True


def test_a_code_is_for_its_purpose(conn_and_mailer, outbox):
    # source: docs/specs/login-O.md "Mail" -- codes for sign-up, sign-in and the fresh check are separate
    conn, mailer = conn_and_mailer
    account.send_code(conn, mailer, "fresh", EMAIL)
    assert account.check_code(conn, "sign_in", outbox_code(outbox)) is False


def test_at_most_five_codes_an_hour_across_all_purposes(conn_and_mailer, outbox, clock):
    # source: docs/specs/login-O.md "Throttling" -- emailed codes capped at 5 sends per hour across all purposes
    conn, mailer = conn_and_mailer
    already = len(outbox_mails(outbox))           # the sign-up's code counts
    assert already == 1
    results = [account.send_code(conn, mailer, purpose, EMAIL)
               for purpose in ("sign_in", "fresh", "sign_in", "fresh", "sign_in")]
    assert results == ["sent"] * 4 + ["capped"]
    assert len(outbox_mails(outbox)) == 5
    clock.advance(3599)
    assert account.send_code(conn, mailer, "sign_in", EMAIL) == "capped"
    clock.advance(2)
    assert account.send_code(conn, mailer, "sign_in", EMAIL) == "sent"


def test_the_page_says_when_the_cap_is_reached(account_client, outbox, db_path):
    # source: docs/specs/login-O.md "Throttling" -- no failure is silent
    with closing(db.connect(db_path)) as conn:
        for _ in range(4):
            account.send_code(conn, mail.OutboxMailer(outbox), "fresh", EMAIL)
    browser = new_browser(account_client)
    assert password_step(browser).headers["location"].endswith("notice=capped")
    assert "Too many codes sent." in browser.get("/login/second?notice=capped").text


# -- recovery codes ---------------------------------------------------------

def _make_recovery(client):
    page = client.post("/account/recovery").text
    return re.findall(r"<code>([A-Z2-7]{4}(?:-[A-Z2-7]{4}){3})</code>", page)


def test_recovery_codes_are_ten_of_sixteen_base32_characters(account_client):
    # source: docs/specs/login-O.md "Second factors" -- 10 codes, each 16 random base32 characters shown as xxxx-xxxx-xxxx-xxxx
    codes = _make_recovery(account_client)
    assert len(codes) == 10 and len(set(codes)) == 10
    assert "10 left" in account_client.get("/account").text


def test_recovery_codes_are_stored_as_sha256(account_client, db_path):
    # source: docs/specs/login-O.md "Data model" -- recovery codes stored as SHA-256
    import hashlib
    codes = _make_recovery(account_client)
    with db_conn(db_path) as conn:
        stored = {r[0] for r in conn.execute("SELECT code_hash FROM recovery_codes")}
        dump = "\n".join(conn.iterdump())
    plain = [c.replace("-", "") for c in codes]
    assert stored == {hashlib.sha256(c.encode()).hexdigest() for c in plain}
    assert not any(c in dump or c.replace("-", "") in dump for c in codes)


def test_a_recovery_code_signs_in_once(account_client, db_path):
    # source: docs/specs/login-O.md "Second factors" -- a recovery code works as a second factor at sign-in, once
    setup_totp(account_client, db_path)
    codes = _make_recovery(account_client)
    first = new_browser(account_client)
    password_step(first)
    assert _second(first, "recovery", codes[0]).status_code == 303 and _signed_in(first)
    second = new_browser(account_client)
    password_step(second)
    assert _second(second, "recovery", codes[0]).status_code == 401
    assert "9 left" in first.get("/account").text
    # Lower case and no dashes are how people type it.
    assert _second(second, "recovery", codes[1].lower().replace("-", "")).status_code == 303


def test_new_recovery_codes_void_the_old_set(account_client, db_path):
    # source: docs/specs/login-O.md "Second factors" -- "Make new recovery codes" voids the old set
    setup_totp(account_client, db_path)
    old = _make_recovery(account_client)
    new = _make_recovery(account_client)
    assert set(old).isdisjoint(new)
    stale = new_browser(account_client)
    password_step(stale)
    assert _second(stale, "recovery", old[0]).status_code == 401
    assert _second(stale, "recovery", new[0]).status_code == 303
    assert "9 left" in stale.get("/account").text


def test_a_recovery_code_is_not_accepted_for_the_fresh_check_and_is_not_burned(
        account_client, clock):
    # source: docs/specs/login-O.md "Second factors" -- a recovery code works at sign-in, not for the fresh check (it would burn one)
    codes = _make_recovery(account_client)
    clock.advance(601)
    response = account_client.post("/account/fresh", data={
        "kind": "recovery", "code": codes[0], "next": "/account/tokens"})
    assert response.status_code == 401
    assert "10 left" in account_client.get("/account").text
    assert account_client.get("/account/tokens", follow_redirects=False).status_code == 303


# -- throttling -------------------------------------------------------------

def _bad_password(browser):
    return password_step(browser, password="not the password at all")


def test_the_third_consecutive_wrong_password_delays_the_next_try_and_it_grows(
        account_client, clock, db_path):
    # source: docs/specs/login-O.md "Throttling" -- from the 3rd consecutive failure the next try is refused until 2^(n-3) seconds have passed
    browser = new_browser(account_client)
    assert [_bad_password(browser).status_code for _ in range(3)] == [401, 401, 401]
    blocked = _bad_password(browser)
    assert blocked.status_code == 429 and "Too many tries. Wait 1 seconds." in blocked.text
    # Refused unchecked: it did not count as a fourth failure.
    with db_conn(db_path) as conn:
        assert db.get_throttle(conn, "password")[0] == 3
    clock.advance(1)
    assert _bad_password(browser).status_code == 401            # 4th failure: next wait is 2
    assert "Wait 2 seconds." in _bad_password(browser).text
    clock.advance(1)
    assert "Wait 1 seconds." in _bad_password(browser).text
    clock.advance(1)
    assert _bad_password(browser).status_code == 401            # 5th: wait 4
    assert "Wait 4 seconds." in _bad_password(browser).text


def test_the_delay_is_capped_at_five_minutes(account_client, clock):
    # source: docs/specs/login-O.md "Throttling" -- capped at 5 minutes
    browser = new_browser(account_client)
    waits = []
    for _ in range(16):
        response = _bad_password(browser)
        while response.status_code == 429:
            wait = int(re.search(r"Wait (\d+) seconds", response.text).group(1))
            waits.append(wait)
            clock.advance(wait)
            response = _bad_password(browser)
    assert max(waits) == 300
    assert 256 in waits and 128 in waits
    assert all(w <= 300 for w in waits)


def test_a_right_password_is_refused_while_the_wait_lasts_then_works_and_resets(
        account_client, clock, db_path):
    # source: docs/specs/login-O.md "Throttling" -- a throttled right password is still refused until the wait is over; a success resets the counter
    browser = new_browser(account_client)
    for _ in range(3):
        _bad_password(browser)
    assert password_step(browser).status_code == 429
    clock.advance(1)
    assert password_step(browser).status_code == 303
    with db_conn(db_path) as conn:
        assert db.get_throttle(conn, "password") == (0, None)
    # Reset: two more failures cost nothing, the third is the first delayed.
    other = new_browser(account_client)
    assert [_bad_password(other).status_code for _ in range(3)] == [401, 401, 401]
    assert _bad_password(other).status_code == 429


def test_wrong_codes_throttle_the_second_step_separately_from_passwords(
        account_client, outbox, clock):
    # source: docs/specs/login-O.md "Throttling" -- failed passwords and failed second-factor codes each have a counter
    browser = new_browser(account_client)
    password_step(browser)
    right = outbox_code(outbox)
    wrong = "000000" if right != "000000" else "111111"
    assert [_second(browser, "email", wrong).status_code for _ in range(3)] == [401] * 3
    blocked = _second(browser, "email", right)
    assert blocked.status_code == 429 and "Too many tries." in blocked.text
    # Passwords have their own counter: a right password still works.
    assert password_step(new_browser(account_client)).status_code == 303
    right = outbox_code(outbox)   # that sign-in sent a newer code, which voided the first
    clock.advance(1)
    assert _second(browser, "email", right).status_code == 303


def test_wrong_passwords_do_not_delay_the_second_step(account_client, outbox):
    # source: docs/specs/login-O.md "Throttling" -- the two counters are separate
    browser = new_browser(account_client)
    password_step(browser)
    for _ in range(3):
        _bad_password(new_browser(account_client))
    assert _second(browser, "email", outbox_code(outbox)).status_code == 303


def test_the_counters_survive_a_restart(account_client, db_path, dev_config):
    # source: docs/specs/login-O.md "Throttling" -- stored in the database, so a restart doesn't reset it
    from fastapi.testclient import TestClient
    from server.app import create_app
    for _ in range(3):
        _bad_password(new_browser(account_client))
    with TestClient(create_app(dev_config), headers={"Origin": dev_config.origin}) as again:
        assert password_step(again).status_code == 429


# -- the fresh check --------------------------------------------------------

def _actions(client):
    """Every action that needs a fresh second factor: (label, method, path, data)."""
    page = {"current": PASSWORD, "password": "another long password",
            "again": "another long password"}
    return [
        ("password page", "GET", "/account/password", None),
        ("change password", "POST", "/account/password", page),
        ("totp page", "GET", "/account/totp", None),
        ("totp confirm", "POST", "/account/totp", {"code": "000000"}),
        ("totp remove", "POST", "/account/totp/remove", None),
        ("emailed on", "POST", "/account/emailed-codes/on", None),
        ("emailed off", "POST", "/account/emailed-codes/off", None),
        ("recovery codes", "POST", "/account/recovery", None),
        ("token page", "GET", "/account/tokens", None),
        ("make token", "POST", "/account/tokens", {"name": "n", "everything": "read",
                                                  "projects": "none", "own": "none",
                                                  "expiry": "never"}),
    ]


def _asks_for_a_second_factor(response):
    return (response.status_code == 303
            and response.headers["location"].startswith("/account/fresh?next="))


def test_each_action_is_refused_without_a_fresh_check(account_client, clock):
    # source: docs/specs/login-O.md "The account pages" -- changing the password, TOTP, emailed codes, passkeys, recovery codes and the token page need a second factor entered in the last 10 minutes
    clock.advance(601)
    for label, method, path, data in _actions(account_client):
        response = account_client.request(method, path, data=data, follow_redirects=False)
        assert _asks_for_a_second_factor(response), label
    assert "password" in account_client.get("/account").text


def test_signing_in_counts_as_a_fresh_check_for_ten_minutes(account_client, clock):
    # source: docs/specs/login-O.md "The account pages" -- signing in counts as a fresh check; allowed within 10 minutes, refused after
    clock.advance(599)
    for label, method, path, data in _actions(account_client):
        if label in ("change password", "totp remove", "emailed off", "recovery codes",
                     "make token", "totp confirm"):
            continue     # these change the state the others look at; checked separately
        response = account_client.request(method, path, data=data, follow_redirects=False)
        assert not _asks_for_a_second_factor(response), label
    clock.advance(2)
    assert _asks_for_a_second_factor(account_client.get("/account/password", follow_redirects=False))


def test_a_state_changing_action_runs_inside_the_window_and_not_after(account_client, clock):
    # source: docs/specs/login-O.md "The account pages" -- the same check guards the POSTs, not only the pages
    clock.advance(599)
    ok = account_client.post("/account/recovery", follow_redirects=False)
    assert ok.status_code == 200 and "Recovery codes" in ok.text
    clock.advance(2)
    refused = account_client.post("/account/recovery", follow_redirects=False)
    assert _asks_for_a_second_factor(refused)
    assert "10 left" in _after_fresh(account_client, clock)


def _after_fresh(client, clock):
    clock.advance(0)
    return client.get("/account").text


def test_a_totp_code_renews_the_check_and_it_returns_to_where_it_was_going(
        account_client, db_path, clock):
    # source: docs/specs/login-O.md "The account pages" -- without one, the page asks for it first and then continues to where Finn was going
    secret = setup_totp(account_client, db_path)
    clock.advance(601)
    asked = account_client.get("/account/tokens", follow_redirects=False)
    assert asked.headers["location"] == "/account/fresh?next=/account/tokens"
    assert "Authenticator code" in account_client.get(asked.headers["location"]).text
    wrong = account_client.post("/account/fresh", data={
        "kind": "totp", "code": "000000", "next": "/account/tokens"})
    assert wrong.status_code == 401
    clock.advance(30)
    done = account_client.post("/account/fresh", data={
        "kind": "totp", "code": totp_now(secret), "next": "/account/tokens"},
        follow_redirects=False)
    assert done.headers["location"] == "/account/tokens"
    assert account_client.get("/account/tokens", follow_redirects=False).status_code == 200
    clock.advance(599)
    assert account_client.get("/account/tokens", follow_redirects=False).status_code == 200
    clock.advance(2)
    assert account_client.get("/account/tokens", follow_redirects=False).status_code == 303


def test_an_emailed_code_renews_the_check_when_there_is_no_totp(account_client, outbox, clock):
    # source: docs/specs/login-O.md "The account pages" -- a second factor: a TOTP code, an emailed code or a passkey
    clock.advance(601)
    sent = account_client.post("/account/fresh/email", data={"next": "/account/password"},
                               follow_redirects=False)
    assert sent.headers["location"] == "/account/fresh?next=/account/password&notice=sent"
    done = account_client.post("/account/fresh", data={
        "kind": "email", "code": outbox_code(outbox), "next": "/account/password"},
        follow_redirects=False)
    assert done.headers["location"] == "/account/password"
    assert account_client.get("/account/password", follow_redirects=False).status_code == 200


def test_a_fresh_check_belongs_to_one_sign_in(account_client, outbox, clock):
    # source: docs/specs/login-O.md "The account pages" -- a second factor entered in the last 10 minutes on this sign-in
    clock.advance(601)
    other = new_browser(account_client)
    sign_in_with_email_code(other, outbox)
    assert other.get("/account/password", follow_redirects=False).status_code == 200
    assert _asks_for_a_second_factor(account_client.get("/account/password",
                                                        follow_redirects=False))


def test_making_things_safer_is_never_made_harder(account_client, outbox, db_path, clock):
    # source: docs/specs/login-O.md "The account pages" -- revoking a token or signing out a sign-in needs no fresh check
    other = new_browser(account_client)
    sign_in_with_email_code(other, outbox)
    with closing(db.connect(db_path)) as conn:
        account.make_token(conn, "t", "read", "none", "none", None, [])
        raw_id = conn.execute("SELECT id FROM machine_tokens").fetchone()[0]
        other_id = conn.execute("SELECT MAX(id) FROM sign_ins").fetchone()[0]
    clock.advance(601)
    revoked = account_client.post(f"/account/tokens/{raw_id}/revoke", follow_redirects=False)
    assert revoked.headers["location"] == "/account?msg=token_revoked"
    out = account_client.post(f"/account/sign-ins/{other_id}/revoke", follow_redirects=False)
    assert out.headers["location"] == "/account"
    with db_conn(db_path) as conn:
        assert conn.execute("SELECT revoked_at FROM machine_tokens").fetchone()[0] is not None
        assert conn.execute("SELECT revoked_at FROM sign_ins WHERE id = ?",
                            (other_id,)).fetchone()[0] is not None
    everywhere = account_client.post("/account/sign-ins/revoke-all", follow_redirects=False)
    assert everywhere.status_code == 303


def test_a_successful_second_step_resets_the_code_counter(account_client, outbox, clock):
    # source: docs/specs/login-O.md "Throttling" -- a success resets that counter
    first = new_browser(account_client)
    password_step(first)
    right = outbox_code(outbox)
    wrong = "000000" if right != "000000" else "111111"
    assert [_second(first, "email", wrong).status_code for _ in range(2)] == [401, 401]
    assert _second(first, "email", right).status_code == 303
    second = new_browser(account_client)
    password_step(second)
    # With the counter reset three wrong tries are all checked; without it the second would be refused unchecked.
    assert [_second(second, "email", wrong).status_code for _ in range(3)] == [401, 401, 401]
    assert _second(second, "email", wrong).status_code == 429


def test_an_unknown_emailed_codes_state_changes_nothing(account_client, db_path):
    # source: docs/specs/login-O.md "The account pages" -- the emailed-codes switch is on or off
    assert account_client.post("/account/emailed-codes/maybe").status_code == 404
    assert account_client.post("/account/emailed-codes/ON").status_code == 404
    with db_conn(db_path) as conn:
        assert conn.execute("SELECT emailed_codes FROM account").fetchone()[0] == 1


def test_a_voided_emailed_code_does_not_come_back_when_the_newer_one_is_spent(
        account_client, db_path, outbox):
    # source: docs/specs/login-O.md "Second factors" -- a new code voids the previous one
    with closing(db.connect(db_path)) as conn:
        mailer = mail.OutboxMailer(outbox)
        account.send_code(conn, mailer, "sign_in", EMAIL)
        older = outbox_code(outbox)
        account.send_code(conn, mailer, "sign_in", EMAIL)
        wrong = "000000" if older != "000000" else "111111"
        for _ in range(5):
            account.check_code(conn, "sign_in", wrong)
        assert account.check_code(conn, "sign_in", older) is False


def test_a_secret_the_key_cannot_open_is_refused_clearly_and_logged(account_client, db_path, outbox,
                                                                    clock, caplog):
    # source: docs/specs/login-O.md "Second factors" -- losing the key only means TOTP must be set up again; CLAUDE.md "no failure is silent"
    secret = setup_totp(account_client, db_path)
    account_client.app.state.key = bytes(32)          # the key file was lost and a new one made
    clock.advance(30)
    browser = new_browser(account_client)
    refused = _totp_login(browser, secret)
    assert refused.status_code == 503
    assert account.UNREADABLE in refused.text.replace("&#x27;", "'")
    assert "secret key file changed" in caplog.text
    assert db.get_throttle(db_conn(db_path), "code") == (0, None)   # not counted as a wrong try
    # The way back still works: an emailed code signs in.
    browser.post("/login/email", data={})
    assert _second(browser, "email", outbox_code(outbox)).status_code == 303
    assert _signed_in(browser)
    clock.advance(601)
    fresh = browser.post("/account/fresh", data={"kind": "totp", "code": totp_now(secret),
                                                 "next": "/account"})
    assert fresh.status_code == 503 and "can&#x27;t be checked" in fresh.text
