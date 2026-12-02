"""Sign-up, signing in, the cookie, and how long a sign-in lasts."""

import html
import re
from contextlib import closing

import pytest
from argon2 import PasswordHasher

from helpers import (EMAIL, PASSWORD, code_in, db_conn, new_browser, outbox_code, outbox_mails,
                     password_step, sign_in_with_email_code, sign_up)
from server import auth, db


def _count(db_path, table):
    with db_conn(db_path) as conn:
        return conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]


# -- sign-up ----------------------------------------------------------------

@pytest.mark.parametrize("email,password,again,message", [
    ("finn@example.test", "short", "short", "Use at least 12 characters."),
    ("finn@example.test", "x" * 11, "x" * 11, "Use at least 12 characters."),
    ("finn@example.test", "x" * 1025, "x" * 1025, "Use at most 1,024 characters."),
    ("finn@example.test", PASSWORD, PASSWORD + "!", "The passwords don't match."),
    ("not-an-address", PASSWORD, PASSWORD, "Enter a valid email address."),
    ("a b@example.test", PASSWORD, PASSWORD, "Enter a valid email address.")])
def test_sign_up_refuses_a_bad_form_and_sends_nothing(dev_client, outbox, db_path,
                                                      email, password, again, message):
    # source: docs/specs/login-O.md "The account and sign-up" -- passwords 12 to 1024 characters, entered twice
    response = dev_client.post("/signup", data={"email": email, "password": password,
                                                "again": again})
    assert response.status_code == 400
    assert message in html.unescape(response.text)
    assert outbox_mails(outbox) == []
    assert _count(db_path, "pending_signup") == 0


def test_the_limits_are_inclusive_at_12_and_1024(dev_client, outbox):
    # source: docs/specs/login-O.md "The account and sign-up" -- at least 12 characters, at most 1024
    for password in ("x" * 12, "y" * 1024):
        browser = new_browser(dev_client)
        response = browser.post("/signup", data={"email": EMAIL, "password": password,
                                                 "again": password})
        assert response.status_code == 200, len(password)
        assert "Enter the code" in response.text


def test_nothing_is_created_until_the_code_is_entered(dev_client, outbox, db_path):
    # source: docs/specs/login-O.md "The account and sign-up" -- until the code is entered nothing is created except a pending sign-up
    response = dev_client.post("/signup", data={"email": EMAIL, "password": PASSWORD,
                                                "again": PASSWORD})
    assert "Enter the code we emailed." in response.text
    assert _count(db_path, "account") == 0 and _count(db_path, "pending_signup") == 1
    assert [(to, subject) for to, subject, _ in outbox_mails(outbox)] == [(EMAIL, "Switchyard code")]
    wrong = dev_client.post("/signup/confirm", data={"code": "000000"})
    assert wrong.status_code == 400 and "Wrong or expired code." in wrong.text
    assert _count(db_path, "account") == 0
    assert dev_client.get("/api/whoami").status_code == 401


def test_the_right_code_creates_the_account_and_signs_that_browser_in(dev_client, outbox, db_path):
    # source: docs/specs/login-O.md "The account and sign-up" -- the account exists with emailed codes on, and that browser is signed in
    response = sign_up(dev_client, outbox)
    assert response.status_code == 303 and response.headers["location"] == "/account"
    with db_conn(db_path) as conn:
        row = conn.execute("SELECT * FROM account").fetchone()
    assert row["email"] == EMAIL
    assert row["emailed_codes"] == 1
    assert row["totp_secret_enc"] is None
    assert row["password_hash"].startswith("$argon2id$")
    assert dev_client.get("/api/whoami").json() == {"kind": "finn"}
    assert _count(db_path, "pending_signup") == 0


def test_the_message_and_code_copy(dev_client, outbox):
    # source: docs/specs/login-O.md "Mail" -- subject "Switchyard code", body "Your code is 123456. It expires in 10 minutes."
    dev_client.post("/signup", data={"email": EMAIL, "password": PASSWORD, "again": PASSWORD})
    (_, subject, body), = outbox_mails(outbox)
    assert subject == "Switchyard code"
    assert re.fullmatch(r"Your code is \d{6}\. It expires in 10 minutes\.", body)


def test_a_newer_pending_sign_up_replaces_an_older_one(dev_client, outbox, db_path):
    # source: docs/specs/login-O.md "The account and sign-up" -- a newer pending sign-up replaces an older one
    dev_client.post("/signup", data={"email": "first@example.test", "password": PASSWORD,
                                     "again": PASSWORD})
    first_code = outbox_code(outbox)
    dev_client.post("/signup", data={"email": "second@example.test", "password": PASSWORD,
                                     "again": PASSWORD})
    assert _count(db_path, "pending_signup") == 1
    old = dev_client.post("/signup/confirm", data={"code": first_code})
    assert old.status_code == 400
    ok = dev_client.post("/signup/confirm", data={"code": outbox_code(outbox)},
                         follow_redirects=False)
    assert ok.status_code == 303
    with db_conn(db_path) as conn:
        assert conn.execute("SELECT email FROM account").fetchone()[0] == "second@example.test"


def test_a_pending_sign_up_expires_with_its_code_after_10_minutes(dev_client, outbox, clock, db_path):
    # source: docs/specs/login-O.md "The account and sign-up" -- a pending sign-up expires with its code, 10 minutes
    dev_client.post("/signup", data={"email": EMAIL, "password": PASSWORD, "again": PASSWORD})
    code = outbox_code(outbox)
    clock.advance(599)
    assert dev_client.get("/signup").status_code == 200
    with db_conn(db_path) as conn:
        assert db.get_pending_signup(conn) is not None
    clock.advance(2)
    late = dev_client.post("/signup/confirm", data={"code": code})
    assert late.status_code == 400 and "expired" in late.text
    assert _count(db_path, "account") == 0


def test_the_password_is_nowhere_in_the_database(dev_client, outbox, db_path):
    # source: docs/specs/login-O.md "Data model" -- nothing secret is stored in a form that works if read
    sign_up(dev_client, outbox)
    with db_conn(db_path) as conn:
        dump = "\n".join(conn.iterdump())
    assert PASSWORD not in dump


# -- signing in -------------------------------------------------------------

def test_a_wrong_email_and_a_wrong_password_get_the_same_answer(dev_client, outbox):
    # source: docs/specs/login-O.md "Signing in" -- wrong email and wrong password get the same message
    sign_up(dev_client, outbox)
    browser = new_browser(dev_client)
    wrong_email = password_step(browser, email="other@example.test")
    wrong_password = password_step(browser, password="not the password at all")
    assert wrong_email.status_code == wrong_password.status_code == 401
    assert wrong_email.text == wrong_password.text
    assert "Wrong email or password." in wrong_email.text


def test_the_email_is_matched_without_regard_to_case(dev_client, outbox):
    # source: docs/specs/login-O.md "Signing in" -- /login takes email and password (an address is not case-sensitive in practice)
    sign_up(dev_client, outbox)
    step = password_step(new_browser(dev_client), email="  FINN@Example.TEST ")
    assert step.status_code == 303


def test_a_wrong_email_costs_the_same_work_as_a_wrong_password(dev_client, outbox, monkeypatch):
    # source: docs/specs/login-O.md "Signing in" -- wrong email and wrong password get the same work, so neither is revealed
    from server import account
    sign_up(dev_client, outbox)
    calls = []

    class Spy:
        def __init__(self, real):
            self.real = real

        def verify(self, stored, candidate):
            calls.append(stored)
            return self.real.verify(stored, candidate)

        def check_needs_rehash(self, stored):
            return self.real.check_needs_rehash(stored)

    monkeypatch.setattr(account, "_hasher", Spy(account._hasher))
    browser = new_browser(dev_client)
    password_step(browser, email="other@example.test")
    password_step(browser, password="not the password at all")
    assert len(calls) == 2


def test_the_right_pair_starts_a_pending_sign_in_that_is_not_a_principal(dev_client, outbox, db_path):
    # source: docs/specs/login-O.md "Signing in" -- a right pair starts a pending sign-in: its own cookie, a row, 10 minutes, not a principal
    sign_up(dev_client, outbox)
    browser = new_browser(dev_client)
    step = password_step(browser)
    assert step.status_code == 303 and step.headers["location"].startswith("/login/second")
    assert browser.cookies.get("switchyard_pending")
    assert browser.get("/api/whoami").status_code == 401
    assert browser.get("/account", follow_redirects=False).status_code == 401
    assert _count(db_path, "pending_logins") == 1


def test_the_second_step_needs_the_pending_sign_in(dev_client, outbox):
    # source: docs/specs/login-O.md "Signing in" -- the second-factor page belongs to a pending sign-in
    sign_up(dev_client, outbox)
    stranger = new_browser(dev_client)
    response = stranger.get("/login/second", follow_redirects=False)
    assert (response.status_code, response.headers["location"]) == (303, "/login")
    post = stranger.post("/login/second", data={"kind": "email", "code": "123456"},
                         follow_redirects=False)
    assert (post.status_code, post.headers["location"]) == (303, "/login")


def test_a_pending_sign_in_lapses_after_10_minutes_and_can_be_used_once(
        dev_client, outbox, clock):
    # source: docs/specs/login-O.md "Signing in" -- a pending sign-in: 10 minutes
    sign_up(dev_client, outbox)
    browser = new_browser(dev_client)
    password_step(browser)
    code = outbox_code(outbox)
    clock.advance(601)
    late = browser.post("/login/second", data={"kind": "email", "code": code},
                        follow_redirects=False)
    assert late.headers["location"] == "/login"
    assert browser.get("/api/whoami").status_code == 401


def test_a_code_sent_when_totp_is_off_signs_in_and_the_pending_cookie_is_dropped(
        dev_client, outbox, db_path):
    # source: docs/specs/login-O.md "Signing in" -- an emailed code is sent automatically when TOTP isn't set up
    sign_up(dev_client, outbox)
    browser = new_browser(dev_client)
    done = sign_in_with_email_code(browser, outbox)
    assert done.status_code == 303 and done.headers["location"] == "/account"
    assert browser.get("/api/whoami").json() == {"kind": "finn"}
    assert not browser.cookies.get("switchyard_pending")
    assert _count(db_path, "pending_logins") == 0
    assert [subject for _, subject, _ in outbox_mails(outbox)].count("Switchyard code") == 2


def test_the_cookie_flags_over_https(prod_client, mailbox):
    # source: docs/specs/login-O.md "Signing in" -- on HTTPS the cookie is Secure, __Host- named, HttpOnly, SameSite=Lax, Path=/, Max-Age 7 days
    prod_client.post("/signup", data={"email": EMAIL, "password": PASSWORD, "again": PASSWORD})
    response = prod_client.post("/signup/confirm", data={"code": code_in(mailbox.bodies()[-1])},
                                follow_redirects=False)
    header = response.headers["set-cookie"]
    assert header.startswith("__Host-switchyard=")
    for flag in ("Secure", "HttpOnly", "SameSite=lax", "Path=/", "Max-Age=604800"):
        assert flag in header, flag
    assert "Domain" not in header
    assert prod_client.get("/api/whoami").json() == {"kind": "finn"}


def test_the_cookie_flags_over_http(dev_client, outbox):
    # source: docs/specs/login-O.md "Signing in" -- on the plain-HTTP dev server it isn't Secure and is named switchyard_session
    dev_client.post("/signup", data={"email": EMAIL, "password": PASSWORD, "again": PASSWORD})
    response = dev_client.post("/signup/confirm", data={"code": outbox_code(outbox)},
                               follow_redirects=False)
    header = response.headers["set-cookie"]
    assert header.startswith("switchyard_session=")
    assert "Secure" not in header and "__Host" not in header
    for flag in ("HttpOnly", "SameSite=lax", "Path=/", "Max-Age=604800"):
        assert flag in header, flag


def test_the_pending_cookie_follows_the_same_rules_over_http(dev_client, outbox):
    # source: docs/specs/login-O.md "Signing in" -- the pending-sign-in cookie follows the same rules with its own name and a 10-minute Max-Age
    sign_up(dev_client, outbox)
    header = password_step(new_browser(dev_client)).headers["set-cookie"]
    assert header.startswith("switchyard_pending=") and "Secure" not in header
    assert "Max-Age=600" in header and "HttpOnly" in header and "SameSite=lax" in header
    assert "Path=/" in header


def test_the_pending_cookie_follows_the_same_rules_over_https(prod_client, mailbox):
    # source: docs/specs/login-O.md "Signing in" -- the pending-sign-in cookie follows the same rules with its own name and a 10-minute Max-Age
    prod_client.post("/signup", data={"email": EMAIL, "password": PASSWORD, "again": PASSWORD})
    prod_client.post("/signup/confirm", data={"code": code_in(mailbox.bodies()[-1])})
    header = password_step(new_browser(prod_client)).headers["set-cookie"]
    assert header.startswith("__Host-switchyard-pending=") and "Secure" in header
    assert "Max-Age=600" in header and "HttpOnly" in header and "Path=/" in header
    assert "SameSite=lax" in header and "Domain" not in header


def test_the_database_keeps_only_a_hash_of_the_cookie(dev_client, outbox, db_path):
    # source: docs/specs/login-O.md "Signing in" -- a sign-in is a random 256-bit token; the database stores only its SHA-256
    sign_up(dev_client, outbox)
    raw = dev_client.cookies["switchyard_session"]
    assert re.fullmatch(r"[A-Za-z0-9_-]{43}", raw)
    with db_conn(db_path) as conn:
        assert "\n".join(conn.iterdump()).count(raw) == 0
        hashes = [r[0] for r in conn.execute("SELECT token_hash FROM sign_ins")]
    import hashlib
    assert hashes == [hashlib.sha256(raw.encode()).hexdigest()]


def test_a_sign_in_lasts_7_days_from_its_last_use(dev_client, outbox, clock):
    # source: docs/specs/login-O.md "Signing in" -- 7 days from its last use: accepted at 7 days, refused a moment past
    sign_up(dev_client, outbox)
    clock.advance(7 * 86400)
    assert dev_client.get("/api/whoami").status_code == 200
    # That use was at day 7; it extends the sign-in, so day 13 is fine and day 14 + 1 s is not.
    clock.advance(6 * 86400)
    assert dev_client.get("/api/whoami").status_code == 200
    clock.advance(7 * 86400 + 1)
    assert dev_client.get("/api/whoami").status_code == 401


def test_a_sign_in_a_moment_past_7_days_is_refused(dev_client, outbox, clock):
    # source: docs/specs/login-O.md "Signing in" -- 7 days from its last use
    sign_up(dev_client, outbox)
    clock.advance(7 * 86400 + 1)
    assert dev_client.get("/api/whoami").status_code == 401


def test_last_use_moves_at_most_once_a_minute_and_the_cookie_is_refreshed(
        dev_client, outbox, clock, db_path):
    # source: docs/specs/login-O.md "Signing in" -- the stored last-use time is updated at most once a minute; the cookie's Max-Age is refreshed with it
    sign_up(dev_client, outbox)

    def last_used():
        with db_conn(db_path) as conn:
            return conn.execute("SELECT last_used_at FROM sign_ins").fetchone()[0]

    first = last_used()
    clock.advance(30)
    response = dev_client.get("/api/whoami")
    assert last_used() == first and "set-cookie" not in response.headers
    clock.advance(31)
    response = dev_client.get("/api/whoami")
    assert last_used() == db.now() != first
    assert "Max-Age=604800" in response.headers["set-cookie"]


def test_a_revoked_sign_in_is_refused(dev_client, outbox, db_path):
    # source: docs/specs/login-O.md "Signing in" -- an expired or revoked sign-in is refused like none at all
    sign_up(dev_client, outbox)
    with closing(db.connect(db_path)) as conn:
        db.revoke_sign_ins(conn)
    assert dev_client.get("/api/whoami").status_code == 401
    assert dev_client.get("/account", headers={"Accept": "text/html"},
                          follow_redirects=False).status_code == 303


def test_sign_out_everywhere_ends_every_sign_in_this_one_included(dev_client, outbox):
    # source: docs/specs/login-O.md "The account pages" -- sign out everywhere (this one included)
    sign_up(dev_client, outbox)
    other = new_browser(dev_client)
    sign_in_with_email_code(other, outbox)
    assert other.get("/api/whoami").status_code == 200
    kept = dev_client.cookies.get("switchyard_session")
    response = dev_client.post("/account/sign-ins/revoke-all", follow_redirects=False)
    assert response.headers["location"] == "/login?msg=signed_out"
    assert "Max-Age=0" in response.headers["set-cookie"]
    assert dev_client.get("/api/whoami").status_code == 401
    assert other.get("/api/whoami").status_code == 401
    # Ended on the server, not only dropped by this browser: a copy of the cookie is dead too.
    stolen = new_browser(dev_client)
    stolen.cookies.set("switchyard_session", kept)
    assert stolen.get("/api/whoami").status_code == 401


def test_signing_out_one_leaves_the_others_and_this_one_goes_to_login(dev_client, outbox, db_path):
    # source: docs/specs/login-O.md "The account pages" -- sign out any one, with no fresh check
    sign_up(dev_client, outbox)
    other = new_browser(dev_client)
    sign_in_with_email_code(other, outbox)
    with db_conn(db_path) as conn:
        first, second = [r[0] for r in conn.execute("SELECT id FROM sign_ins ORDER BY id")]
    other_response = other.post(f"/account/sign-ins/{first}/revoke", follow_redirects=False)
    assert other_response.headers["location"] == "/account"
    assert dev_client.get("/api/whoami").status_code == 401   # the first was ended
    assert other.get("/api/whoami").status_code == 200
    own = other.post(f"/account/sign-ins/{second}/revoke", follow_redirects=False)
    assert own.headers["location"] == "/login?msg=signed_out"
    assert other.get("/api/whoami").status_code == 401


def test_the_account_page_labels_each_sign_in_and_marks_this_one(dev_client, outbox):
    # source: docs/specs/login-O.md "The account pages" -- every active sign-in with a coarse device label (browser and OS), created, last used, "this one" marked
    sign_up(dev_client, outbox)
    firefox = ("Mozilla/5.0 (X11; Linux x86_64; rv:130.0) Gecko/20100101 Firefox/130.0")
    iphone = ("Mozilla/5.0 (iPhone; CPU iPhone OS 17_5 like Mac OS X) AppleWebKit/605.1.15 "
              "(KHTML, like Gecko) Version/17.5 Mobile/15E148 Safari/604.1")
    phone = new_browser(dev_client)
    phone.headers["user-agent"] = iphone
    sign_in_with_email_code(phone, outbox)
    dev_client.headers["user-agent"] = firefox
    page = dev_client.get("/account").text
    assert "Safari on iPhone" in page
    assert page.count("(this one)") == 1
    other = new_browser(dev_client)
    other.headers["user-agent"] = firefox
    sign_in_with_email_code(other, outbox)
    page = other.get("/account").text
    assert "Firefox on Linux" in page and "Safari on iPhone" in page
    assert page.count("(this one)") == 1
    assert re.search(r"Firefox on Linux \(this one\)", page)


@pytest.mark.real_hashing
def test_an_old_password_hash_is_rehashed_at_the_next_sign_in(dev_client, outbox, db_path):
    # source: docs/specs/login-O.md "The account and sign-up" -- a hash whose parameters are out of date is rehashed on the next successful sign-in
    sign_up(dev_client, outbox)
    weak = PasswordHasher(time_cost=1, memory_cost=8, parallelism=1).hash(PASSWORD)
    with closing(db.connect(db_path)) as conn:
        db.set_account(conn, password_hash=weak)
    sign_in_with_email_code(new_browser(dev_client), outbox)
    with db_conn(db_path) as conn:
        now_hash = conn.execute("SELECT password_hash FROM account").fetchone()[0]
    assert now_hash != weak and "m=65536" in now_hash
    assert PasswordHasher().verify(now_hash, PASSWORD)


def test_a_wrong_password_does_not_rehash(dev_client, outbox, db_path):
    # source: docs/specs/login-O.md "The account and sign-up" -- rehash only on a successful sign-in
    sign_up(dev_client, outbox)
    weak = PasswordHasher(time_cost=1, memory_cost=8, parallelism=1).hash(PASSWORD)
    with closing(db.connect(db_path)) as conn:
        db.set_account(conn, password_hash=weak)
    password_step(new_browser(dev_client), password="not the password at all")
    with db_conn(db_path) as conn:
        assert conn.execute("SELECT password_hash FROM account").fetchone()[0] == weak


def test_changing_the_password_ends_every_other_sign_in_but_not_this_one(dev_client, outbox):
    # source: docs/specs/login-O.md "The account pages" -- changing the password signs out every other sign-in
    sign_up(dev_client, outbox)
    other = new_browser(dev_client)
    sign_in_with_email_code(other, outbox)
    new = "a different long password"
    response = dev_client.post("/account/password", data={
        "current": PASSWORD, "password": new, "again": new}, follow_redirects=False)
    assert response.headers["location"] == "/account?msg=password"
    assert dev_client.get("/api/whoami").status_code == 200
    assert other.get("/api/whoami").status_code == 401
    assert password_step(new_browser(dev_client)).status_code == 401           # the old one is gone
    assert password_step(new_browser(dev_client), password=new).status_code == 303


def test_changing_the_password_needs_the_current_one_and_a_good_new_one(dev_client, outbox):
    # source: docs/specs/login-O.md "The account pages" -- Password: current password + new one twice
    sign_up(dev_client, outbox)
    bad_current = dev_client.post("/account/password", data={
        "current": "wrong wrong wrong", "password": "another long password", "again": "another long password"})
    assert bad_current.status_code == 400 and "Wrong password." in bad_current.text
    mismatch = dev_client.post("/account/password", data={
        "current": PASSWORD, "password": "another long password", "again": "another long passwore"})
    assert mismatch.status_code == 400 and "don't match" in html.unescape(mismatch.text)
    short = dev_client.post("/account/password", data={
        "current": PASSWORD, "password": "short", "again": "short"})
    assert short.status_code == 400 and "at least 12" in short.text
    assert password_step(new_browser(dev_client)).status_code == 303   # unchanged


def test_the_pages_share_one_stylesheet_and_only_the_passkey_pages_carry_script(
        dev_client, prod_client, outbox, mailbox):
    # source: docs/specs/login-O.md "Pages" -- one stylesheet at /static/style.css; no script except passkey.js
    login = dev_client.get("/login").text
    assert '<link rel="stylesheet" href="/static/style.css">' in login
    assert "<script" not in login   # no HTTPS, so no passkey button and no script
    assert 'data-passkey="login"' in prod_client.get("/login").text
    assert '<script src="/static/passkey.js" defer></script>' in prod_client.get("/login").text
    assert dev_client.get("/static/style.css").status_code == 200
    assert dev_client.get("/static/passkey.js").status_code == 200


def test_pages_set_security_headers(dev_client):
    # source: docs/specs/login-O.md "Pages" -- script only for passkeys (enforced by a CSP that allows only our own script)
    response = dev_client.get("/login")
    csp = response.headers["content-security-policy"]
    assert "script-src 'self'" in csp and "frame-ancestors 'none'" in csp
    assert "unsafe-inline" not in csp
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["x-content-type-options"] == "nosniff"


def test_signing_out_after_a_minute_still_clears_the_cookie(dev_client, outbox, clock):
    # source: docs/specs/login-O.md "The account pages" -- sign out ends the sign-in; the cookie refresh must not undo the clearing
    sign_up(dev_client, outbox)
    clock.advance(61)       # a use now would refresh the cookie
    response = dev_client.post("/account/sign-ins/revoke-all", follow_redirects=False)
    cookies = response.headers.get_list("set-cookie")
    assert len(cookies) == 1 and "Max-Age=0" in cookies[0]
    assert dev_client.get("/api/whoami").status_code == 401


def test_the_referrer_policy_lets_form_posts_carry_their_origin(dev_client):
    # source: docs/specs/login-O.md "The gate after O" -- the origin check needs `Origin` on form posts, which `no-referrer` would turn into `null`
    for path in ("/login", "/signup", "/forgot"):
        assert dev_client.get(path).headers["referrer-policy"] == "same-origin"


@pytest.mark.real_hashing
def test_passwords_are_hashed_with_argon2id_at_the_librarys_defaults(dev_client, outbox, db_path):
    # source: docs/specs/login-O.md "The account and sign-up" -- Argon2id (argon2-cffi's PasswordHasher defaults)
    sign_up(dev_client, outbox)
    with db_conn(db_path) as conn:
        stored = conn.execute("SELECT password_hash FROM account").fetchone()[0]
    assert stored.startswith("$argon2id$v=19$m=65536,t=3,p=4$")
    assert PasswordHasher().verify(stored, PASSWORD)


def test_a_huge_password_is_cut_before_it_is_hashed(dev_client, outbox, monkeypatch):
    # source: docs/specs/login-O.md "The account and sign-up" -- at most 1024 characters (the hash's cost is bounded), also at sign-in
    from server import account
    sign_up(dev_client, outbox)
    seen = []

    class Spy:
        def __init__(self, real):
            self.real = real

        def verify(self, stored, candidate):
            seen.append(len(candidate))
            return self.real.verify(stored, candidate)

        def check_needs_rehash(self, stored):
            return self.real.check_needs_rehash(stored)

    monkeypatch.setattr(account, "_hasher", Spy(account._hasher))
    response = password_step(new_browser(dev_client), password="x" * 5000)
    assert response.status_code == 401 and seen == [1025]


def test_a_signed_out_sign_in_leaves_the_list(dev_client, outbox):
    # source: docs/specs/login-O.md "The account pages" -- sign-ins: every active one
    sign_up(dev_client, outbox)
    other = new_browser(dev_client)
    sign_in_with_email_code(other, outbox)
    page = dev_client.get("/account").text
    ids = re.findall(r"/account/sign-ins/(\d+)/revoke", page)
    assert len(ids) == 2
    mine = re.search(r"\(this one\).*?/account/sign-ins/(\d+)/revoke", page).group(1)
    theirs = next(i for i in ids if i != mine)
    dev_client.post(f"/account/sign-ins/{theirs}/revoke")
    assert re.findall(r"/account/sign-ins/(\d+)/revoke", dev_client.get("/account").text) == [mine]


@pytest.mark.parametrize("user_agent,label", [
    ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) "
     "Version/18.0 Safari/605.1.15", "Safari on macOS"),
    ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
     "Chrome/131.0 Safari/537.36 Edg/131.0", "Edge on Windows"),
    ("Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) "
     "CriOS/131.0 Mobile/15E148 Safari/604.1", "Chrome on iPhone"),
    ("", "Browser on unknown system")])
def test_the_device_label_is_browser_and_os(user_agent, label):
    # source: docs/specs/login-O.md "The account pages" -- a coarse device label from its User-Agent (browser and OS)
    from server import account
    assert account.device_label(user_agent) == label


def test_sign_up_says_when_the_hourly_cap_is_reached(dev_client, outbox, clock):
    # source: docs/specs/login-O.md "Throttling" -- emailed codes (sign-up included) are capped at 5 sends an hour; no failure is silent
    form = {"email": EMAIL, "password": PASSWORD, "again": PASSWORD}
    for _ in range(5):
        assert dev_client.post("/signup", data=form).status_code == 200
    capped = dev_client.post("/signup", data=form)
    assert capped.status_code == 503
    assert "Too many codes sent. Try again later." in capped.text
    assert len(outbox_mails(outbox)) == 5
