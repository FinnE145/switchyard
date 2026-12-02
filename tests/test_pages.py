"""What the pages do with input: escaping, bounds, and what they never reflect."""

from helpers import EMAIL, PASSWORD, SoftAuthenticator, code_in, new_browser, outbox_code, sign_up
from server import pages


def test_an_address_with_markup_in_it_is_shown_as_text(dev_client, outbox):
    # source: docs/specs/login-O.md "Pages" -- server-rendered HTML; what a person typed never becomes markup
    nasty = '"><svg/onload=alert(1)>@example.test'
    dev_client.post("/signup", data={"email": nasty, "password": PASSWORD, "again": PASSWORD})
    dev_client.post("/signup/confirm", data={"code": outbox_code(outbox)})
    page = dev_client.get("/account").text
    assert "<svg" not in page and "&lt;svg/onload=alert(1)&gt;@example.test" in page


def test_a_signup_form_that_fails_gives_the_address_back_escaped(dev_client):
    # source: docs/specs/login-O.md "Pages" -- values are escaped
    nasty = '"><script>alert(1)</script>@example.test'
    page = dev_client.post("/signup", data={"email": nasty, "password": "short",
                                            "again": "short"}).text
    assert "<script>alert" not in page and "&lt;script&gt;alert(1)" in page


def test_a_token_name_is_shown_as_text(dev_client, outbox):
    # source: docs/specs/login-O.md "Pages" -- values are escaped
    sign_up(dev_client, outbox)
    name = "<script>alert(1)</script>"
    made = dev_client.post("/account/tokens", data={"name": name, "everything": "read",
                                                    "projects": "none", "own": "none",
                                                    "expiry": "never"})
    for page in (made.text, dev_client.get("/account/tokens").text):
        assert "<script>alert" not in page and "&lt;script&gt;alert(1)&lt;/script&gt;" in page


def test_a_passkey_name_is_shown_as_text(clock, prod_client, mailbox):
    # source: docs/specs/login-O.md "Pages" -- values are escaped
    prod_client.post("/signup", data={"email": EMAIL, "password": PASSWORD, "again": PASSWORD})
    prod_client.post("/signup/confirm", data={"code": code_in(mailbox.bodies()[-1])})
    options = prod_client.post("/account/passkeys/options").json()
    phone = SoftAuthenticator()
    prod_client.post("/account/passkeys/verify", json={
        "name": "<img src=x onerror=alert(1)>", "credential": phone.register(options)})
    page = prod_client.get("/account").text
    assert "<img" not in page and "&lt;img src=x onerror=alert(1)&gt;" in page


def test_next_and_the_status_words_in_a_link_are_never_reflected_raw(dev_client):
    # source: docs/specs/login-O.md "The gate after O" -- next is a path, and the status words come from a fixed table
    page = dev_client.get('/login?next=/"><script>alert(1)</script>&msg=<script>alert(2)</script>').text
    assert "<script>alert" not in page and "alert(2)" not in page
    second = new_browser(dev_client).get('/login/second?notice=<script>alert(3)</script>')
    assert "alert(3)" not in second.text
    fresh = dev_client.get("/account/fresh?notice=<script>alert(4)</script>", follow_redirects=False)
    assert "alert(4)" not in fresh.text


def test_the_status_tables_are_plain_sentences_without_markup():
    # source: docs/specs/login-O.md "Pages" -- copy is terse and plain (no em dashes)
    for text in [*pages.MESSAGES.values(), *pages.NOTICES.values()]:
        assert "<" not in text and "—" not in text and text.endswith(".")


def test_a_form_over_its_size_bound_is_refused_unread(dev_client, outbox):
    # source: docs/specs/login-O.md "Configuration" / B spec -- bodies are bounded (parse_qs, bounded body)
    sign_up(dev_client, outbox)
    stranger = new_browser(dev_client)
    padded = {"email": EMAIL, "password": PASSWORD, "pad": "x" * 9000}
    response = stranger.post("/login", data=padded, follow_redirects=False)
    assert response.status_code == 401
    assert "set-cookie" not in response.headers
    fits = {"email": EMAIL, "password": PASSWORD, "pad": "x" * 5000}
    assert stranger.post("/login", data=fits, follow_redirects=False).status_code == 303


def test_a_body_too_large_is_refused_while_streaming(dev_client, outbox):
    # source: docs/specs/login-O.md "Configuration" / B spec -- bounded body, also with no Content-Length
    sign_up(dev_client, outbox)
    stranger = new_browser(dev_client)

    def chunks():
        yield b"email=finn%40example.test&password=" + PASSWORD.encode().replace(b" ", b"+")
        yield b"&pad=" + b"x" * 20000

    response = stranger.post("/login", content=chunks(), follow_redirects=False,
                             headers={"Content-Type": "application/x-www-form-urlencoded"})
    assert response.status_code == 401


def test_a_json_body_over_its_bound_is_refused(clock, prod_client, mailbox):
    # source: docs/specs/login-O.md "Passkeys" -- the JSON the script posts is a few kilobytes
    big = {"credential": {"x": "y" * 70000}}
    assert prod_client.post("/login/passkey/verify", json=big).status_code == 422
    assert prod_client.post("/login/passkey/verify", content=b"[1]",
                            headers={"Content-Type": "application/json"}).status_code == 422


def test_html_error_pages_are_never_cached(dev_client):
    # source: docs/specs/login-O.md "Pages" -- sign-in pages hold nothing that should be stored
    assert dev_client.get("/login").headers["cache-control"] == "no-store"
    assert dev_client.get("/static/style.css").headers.get("cache-control") != "no-store"


def test_a_quote_in_a_reflected_value_cannot_leave_its_attribute(dev_client):
    # source: docs/specs/login-O.md "Pages" -- values are escaped
    page = dev_client.post("/signup", data={"email": 'a" autofocus x="@example.test',
                                            "password": "short", "again": "short"}).text
    assert 'value="a&quot; autofocus x=&quot;@example.test"' in page


def test_an_error_carries_a_word_not_only_a_style(dev_client):
    # source: docs/specs/login-O.md "Pages" -- every error and status that matters carries text, never colour alone
    page = dev_client.post("/login", data={"email": EMAIL, "password": "wrong"}).text
    assert "<strong>Error:</strong> Wrong email or password." in page


def test_the_sign_in_page_offers_sign_up_only_while_no_account_exists(dev_client, outbox):
    # source: docs/specs/login-O.md "The account and sign-up" -- sign-up is reachable only while no account exists
    assert 'href="/signup"' in dev_client.get("/login").text
    sign_up(dev_client, outbox)
    assert 'href="/signup"' not in new_browser(dev_client).get("/login").text


def test_emailed_codes_are_offered_off_only_with_totp(dev_client, outbox):
    # source: docs/specs/login-O.md "Second factors" -- emailed codes can be turned off only while TOTP is set up
    sign_up(dev_client, outbox)
    page = dev_client.get("/account").text
    assert "Emailed codes: on" in page and "Turn emailed codes off" not in page
