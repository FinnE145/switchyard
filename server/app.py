"""The Switchyard server: routes, startup, and the auth gate wired in.

Invariants: the gate is one middleware over the whole app, so a route added
later is gated without anyone remembering to (a route dependency would not run
for an unmatched path, and an unauthenticated caller would learn which paths
exist). Nothing here runs SQL (db.py) or decides who someone is (auth.py) or
creates an account (signup.py). Writes through the API: the account routes
(finn only), the scratch test notes and the plugin's session events
(permission-checked by auth.allowed, in events.py for the events).
"""

import logging
import os
import re
from contextlib import asynccontextmanager, closing
from dataclasses import dataclass, field
from urllib.parse import parse_qs, quote, urlparse

from fastapi import BackgroundTasks, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException

from server import account, auth, db, events, forms, mail, pages, signup

log = logging.getLogger("uvicorn.error")

STATIC_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")
NOTE_LIMIT = 10_000
#: Forgot-password links sent per hour: the endpoint needs no sign-in, so it must
#: not be a way to fill Finn's inbox or SMTP2GO's daily limit.
RESET_SENDS_PER_HOUR = 5
CSP = ("default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
       "connect-src 'self'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'")


@dataclass(frozen=True)
class Config:
    db_path: str
    #: Dev mode when set (the dev secret's file); production mode when None.
    dev_login_file: str | None = None
    #: The site's origin exactly as a browser sends it, e.g. https://switchyard.fmje.dev.
    origin: str | None = None
    secret_key_file: str | None = None
    # Not in repr: a Config reaches tracebacks and logs.
    smtp2go_key: str | None = field(default=None, repr=False)
    mail_from: str = "Switchyard <switchyard@fmje.dev>"
    mail_outbox: str | None = None

    @classmethod
    def from_env(cls):
        db_path = os.environ.get("SWITCHYARD_DB")
        if not db_path:
            raise RuntimeError("SWITCHYARD_DB is not set")
        env = os.environ.get
        return cls(
            db_path, env("SWITCHYARD_DEV_LOGIN_FILE") or None, env("SWITCHYARD_ORIGIN") or None,
            env("SWITCHYARD_SECRET_KEY_FILE") or None, env("SWITCHYARD_SMTP2GO_KEY") or None,
            env("SWITCHYARD_MAIL_FROM") or cls.mail_from, env("SWITCHYARD_MAIL_OUTBOX") or None)

    def check(self):
        """Refuse to start on a configuration that can't be right. Names the
        variable, never a value."""
        if not self.origin or not re.fullmatch(r"https?://[^/\s?#]+", self.origin):
            raise RuntimeError("SWITCHYARD_ORIGIN must be set, as scheme://host[:port] with no path")
        if not self.secret_key_file:
            raise RuntimeError("SWITCHYARD_SECRET_KEY_FILE is not set")
        if self.dev_login_file is None:
            if not self.smtp2go_key:
                raise RuntimeError("SWITCHYARD_SMTP2GO_KEY is not set (production mode)")
            if self.mail_outbox:
                raise RuntimeError("SWITCHYARD_MAIL_OUTBOX is set, but it is for dev mode only")
        elif not self.mail_outbox:
            raise RuntimeError("SWITCHYARD_MAIL_OUTBOX is not set (dev mode)")


def _unauthenticated():
    return JSONResponse({"error": "unauthenticated"}, status_code=401)


def _forbidden():
    return JSONResponse({"error": "forbidden"}, status_code=403)


def _not_found():
    return JSONResponse({"error": "not found"}, status_code=404)


def _page(html, status=200):
    return HTMLResponse(html, status_code=status)


def _go(url):
    return RedirectResponse(url, status_code=303)


def _no_principal(request):
    """303 to the sign-in page for a browser asking for a page; 401 for the rest.
    Known and unknown paths answer alike, so the redirect reveals nothing."""
    path = request.url.path
    if (request.method == "GET" and not path.startswith("/api/")
            and "text/html" in request.headers.get("accept", "").lower()):
        return _go("/login?next=" + quote(path, safe="/"))
    return _unauthenticated()


def _with_headers(response, path):
    response.headers["X-Content-Type-Options"] = "nosniff"
    # Not no-referrer: a page served with it makes the browser send `Origin: null`
    # on its own form posts, which the origin check (rightly) refuses.
    response.headers["Referrer-Policy"] = "same-origin"
    if not path.startswith("/static/"):
        response.headers["Cache-Control"] = "no-store"
    if response.headers.get("content-type", "").startswith("text/html"):
        response.headers["Content-Security-Policy"] = CSP
    return response


def create_app(config=None, mail_transport=None):
    @asynccontextmanager
    async def lifespan(app):
        cfg = config or Config.from_env()
        cfg.check()
        secret = auth.load_or_create_secret(cfg.dev_login_file) if cfg.dev_login_file else None
        key = account.load_key(cfg.secret_key_file)
        mailer = mail.make_mailer(cfg, mail_transport)
        db.migrate(cfg.db_path)
        app.state.db_path = cfg.db_path
        app.state.key = key
        app.state.mailer = mailer
        app.state.origin = cfg.origin
        app.state.rp_id = urlparse(cfg.origin).hostname
        # In memory only, by design (docs/specs/plugin-skeleton-C.md): what a
        # session is doing right now is never written to the database.
        app.state.activity = events.Activity()
        # Set last: until startup has finished the gate has no auth config and
        # refuses everything but /health.
        app.state.auth = auth.AuthConfig(secret, cfg.db_path, cfg.origin)
        log.info("switchyard: %s mode, database %s, origin %s",
                 "dev" if secret else "production", cfg.db_path, cfg.origin)
        yield

    # No API docs page (Finn): the API is documented in the specs.
    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)

    # Every error body is {"error": ...}, the shape the gate and the routes use,
    # not FastAPI's {"detail": ...}: an unknown path, a wrong method, a bad id.
    @app.exception_handler(HTTPException)
    async def http_error(request, exc):
        return JSONResponse({"error": str(exc.detail).lower()},
                            status_code=exc.status_code, headers=exc.headers)

    @app.exception_handler(RequestValidationError)
    async def invalid_request(request, exc):
        return JSONResponse({"error": "invalid request"}, status_code=422)

    @app.middleware("http")
    async def gate(request: Request, call_next):
        config_ = getattr(request.app.state, "auth", None)
        if config_ is None:
            # Not started: fail closed, except the route that does no work.
            config_ = auth.AuthConfig(None)
        path = request.url.path
        if not auth.origin_ok(config_, request.method, request.headers):
            return _with_headers(_forbidden(), path)
        if auth.is_allowed_without_principal(config_, path):
            return _with_headers(await call_next(request), path)
        principal = auth.resolve_principal(config_, request.headers, request.cookies)
        if principal is None:
            return _with_headers(_no_principal(request), path)
        if auth.is_account_path(path) and principal.kind != "finn":
            return _with_headers(_forbidden(), path)
        request.state.principal = principal
        response = await call_next(request)
        # Unless the route just cleared or replaced it (signing out): a refresh
        # here would undo that.
        if principal.renew and not any(
                header.startswith(config_.session_cookie + "=")
                for header in response.headers.getlist("set-cookie")):
            auth.set_session_cookie(response, config_, principal.renew)
        return _with_headers(response, path)

    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
    app.include_router(signup.router)

    def conn_of(request):
        return closing(db.connect(request.app.state.db_path))

    def principal_of(request):
        """Whoever the request is, for the pages that are open to everyone."""
        return auth.resolve_principal(request.app.state.auth, request.headers, request.cookies)

    @app.get("/health")
    def health():
        # Does no work: never opens the database, makes no outbound request.
        return {"ok": True}

    @app.get("/")
    def home():
        return _go("/account")

    # -- B's dev sign-in, unchanged ------------------------------------------

    @app.get("/dev-login")
    def dev_login_page(request: Request):
        signed_in = auth.resolve_principal(
            request.app.state.auth, request.headers, request.cookies) is not None
        return HTMLResponse(auth.page(signed_in))

    @app.post("/dev-login")
    async def dev_login(request: Request):
        body = await request.body()
        if len(body) > 4096:
            return HTMLResponse(auth.page(False, "Wrong secret."), status_code=401)
        form = parse_qs(body.decode("utf-8", errors="replace"))
        cookie_flags = dict(httponly=True, samesite="strict", path="/", secure=False)
        if form.get("action") == ["signout"]:
            response = HTMLResponse(auth.page(False))
            response.set_cookie(auth.COOKIE_NAME, "", max_age=0, **cookie_flags)
            return response
        secret = form.get("secret", [""])[0]
        if not secret or not auth.secret_matches(request.app.state.auth, secret):
            return HTMLResponse(auth.page(False, "Wrong secret."), status_code=401)
        response = HTMLResponse(auth.page(True))
        # Not Secure: the dev server is plain HTTP on the tailnet.
        response.set_cookie(
            auth.COOKIE_NAME, auth.cookie_value(request.app.state.auth.dev_secret),
            max_age=auth.COOKIE_MAX_AGE, **cookie_flags)
        return response

    # -- signing in -----------------------------------------------------------

    def start_session(request, conn, response, next_):
        """Sign in: a new cookie, the pending one dropped."""
        config_ = request.app.state.auth
        raw = account.start_sign_in(conn, request.headers.get("user-agent"))
        auth.set_session_cookie(response, config_, raw)
        auth.clear_cookie(response, config_, config_.pending_cookie)

    @app.get("/login")
    def login_page(request: Request, next: str = "", msg: str = "", mail: str = ""):
        principal = principal_of(request)
        if principal is not None and principal.kind == "finn":
            return _go(auth.safe_next(next))
        with conn_of(request) as conn:
            no_account = not db.account_exists(conn)
        return _page(pages.login_page(auth.safe_next(next) if next else "",
                                      pages.MESSAGES.get(msg, ""),
                                      problem="Couldn't send the security email." if mail == "0" else "",
                                      passkey=request.app.state.auth.secure,
                                      signup=no_account))

    @app.post("/login")
    async def login(request: Request):
        form = await forms.read_form(request)
        next_ = auth.safe_next(form.get("next"))
        email, password = form.get("email", ""), form.get("password", "")
        with conn_of(request) as conn:
            wait = account.throttle_wait(conn, "password")
            if wait:
                return _page(pages.login_page(next_, problem=account.throttle_message(wait),
                                              passkey=request.app.state.auth.secure), 429)
            row = db.get_account(conn)
            matches = row is not None and account.same_email(row["email"], email)
            stored = row["password_hash"] if matches else None
            if not (account.check_password(stored, password) and matches):
                account.failed(conn, "password")
                return _page(pages.login_page(
                    next_, problem="Wrong email or password.",
                    passkey=request.app.state.auth.secure), 401)
            account.succeeded(conn, "password")
            account.rehash_if_old(conn, stored, password)
            raw = account.start_pending_login(conn)
            notice = ""
            if row["totp_secret_enc"] is None and row["emailed_codes"]:
                notice = account.send_code(conn, request.app.state.mailer, "sign_in", row["email"])
        response = _go(f"/login/second?next={quote(next_, safe='/')}"
                       + (f"&notice={notice}" if notice else ""))
        auth.set_pending_cookie(response, request.app.state.auth, raw)
        return response

    def second_factor_state(request, conn):
        """The account row if this browser has a live pending sign-in, else None."""
        raw = request.cookies.get(request.app.state.auth.pending_cookie, "")
        return db.get_account(conn) if account.pending_login_ok(conn, raw) else None

    @app.get("/login/second")
    def second_factor_page(request: Request, next: str = "", notice: str = "",
                           recovery: str = ""):
        with conn_of(request) as conn:
            row = second_factor_state(request, conn)
        if row is None:
            return _go("/login")
        return _page(pages.second_factor_page(
            auth.safe_next(next), row["totp_secret_enc"] is not None, bool(row["emailed_codes"]),
            notice=notice, recovery=bool(recovery)))

    @app.post("/login/second")
    async def second_factor(request: Request):
        form = await forms.read_form(request)
        next_, kind = auth.safe_next(form.get("next")), form.get("kind", "")
        code = form.get("code", "")
        with conn_of(request) as conn:
            row = second_factor_state(request, conn)
            if row is None:
                return _go("/login")
            totp, emailed = row["totp_secret_enc"] is not None, bool(row["emailed_codes"])

            def retry(problem, status):
                return _page(pages.second_factor_page(
                    next_, totp, emailed, problem=problem, recovery=kind == "recovery"), status)

            wait = account.throttle_wait(conn, "code")
            if wait:
                return retry(account.throttle_message(wait), 429)
            if kind == "totp" and totp:
                good = account.verify_totp(conn, request.app.state.key, code)
                if good is None:
                    # Not a wrong try: no code could pass (account.UNREADABLE).
                    return retry(account.UNREADABLE, 503)
            elif kind == "email" and emailed:
                good = account.check_code(conn, "sign_in", code)
            elif kind == "recovery":
                good = account.use_recovery_code(conn, code)
            else:
                good = False
            if not good:
                account.failed(conn, "code")
                return retry("Wrong code.", 401)
            account.succeeded(conn, "code")
            raw_pending = request.cookies.get(request.app.state.auth.pending_cookie, "")
            if not db.consume_pending_login(conn, auth.digest(raw_pending)):
                return _go("/login")
            mail_failed = False
            if kind == "recovery":
                mail_failed = not account.notify(
                    conn, request.app.state.mailer, "A recovery code was used to sign in")
            response = _go("/account?mail=0" if mail_failed else next_)
            start_session(request, conn, response, next_)
        return response

    @app.post("/login/email")
    async def login_email(request: Request):
        form = await forms.read_form(request)
        next_ = auth.safe_next(form.get("next"))
        with conn_of(request) as conn:
            row = second_factor_state(request, conn)
            if row is None:
                return _go("/login")
            # With emailed codes off nothing is sent (they are not a second factor then).
            notice = (account.send_code(conn, request.app.state.mailer, "sign_in", row["email"])
                      if row["emailed_codes"] else "")
        return _go(f"/login/second?next={quote(next_, safe='/')}&notice={notice}")

    @app.post("/login/passkey/options")
    def login_passkey_options(request: Request):
        with conn_of(request) as conn:
            options = account.assertion_options(conn, request.app.state.rp_id, "login")
        return Response(options, media_type="application/json")

    @app.post("/login/passkey/verify")
    async def login_passkey_verify(request: Request):
        data = await forms.read_json(request)
        if data is None or not isinstance(data.get("credential"), dict):
            return JSONResponse({"error": "invalid request"}, status_code=422)
        with conn_of(request) as conn:
            good = account.verify_assertion(
                conn, request.app.state.rp_id, request.app.state.origin, data["credential"], "login")
            if not good:
                return JSONResponse({"error": "passkey refused"}, status_code=401)
            response = JSONResponse({"next": auth.safe_next(data.get("next"))})
            start_session(request, conn, response, None)
        return response

    # -- forgot password and reset -------------------------------------------

    def send_reset_link(db_path, mailer, origin, address):
        with closing(db.connect(db_path)) as conn:
            if db.count_reset_links_since(conn, db.later(-3600)) >= RESET_SENDS_PER_HOUR:
                return
            token = auth.new_token()
            db.insert_reset_link(conn, auth.digest(token), "forgot", account.RESET_FORGOT_SECONDS)
        mailer.send(address, "Switchyard password reset",
                    f"Reset your password: {origin}/reset/{token}\nThis link lasts 30 minutes.")

    @app.get("/forgot")
    def forgot_page():
        return _page(pages.forgot_page())

    @app.post("/forgot")
    async def forgot(request: Request, background: BackgroundTasks):
        form = await forms.read_form(request)
        with conn_of(request) as conn:
            row = db.get_account(conn)
        if row is not None and account.same_email(row["email"], form.get("email", "")):
            # After the response, so the time it takes doesn't say whether the
            # address was the account's; a failed send is logged by mail.py.
            background.add_task(send_reset_link, request.app.state.db_path,
                                request.app.state.mailer, request.app.state.origin, row["email"])
        return _page(pages.forgot_page(sent=True))

    @app.get("/reset/{token}")
    def reset_page(request: Request, token: str):
        with conn_of(request) as conn:
            valid = db.reset_link_valid(conn, auth.digest(token))
        return _page(pages.reset_page(valid), 200 if valid else 400)

    @app.post("/reset/{token}")
    async def reset(request: Request, token: str):
        form = await forms.read_form(request)
        password, again = form.get("password", ""), form.get("again", "")
        with conn_of(request) as conn:
            if not db.reset_link_valid(conn, auth.digest(token)):
                return _page(pages.reset_page(False), 400)
            problem = account.password_problem(password) or (
                None if password == again else "The passwords don't match.")
            if problem:
                return _page(pages.reset_page(True, problem), 400)
            # The link is spent only by a password that was accepted, so a typo
            # doesn't burn it; and spent atomically, so it can't be used twice.
            if not db.use_reset_link(conn, auth.digest(token)):
                return _page(pages.reset_page(False), 400)
            sent = finish_password_change(conn, request, None, password)
        # A failed security email is shown, never silent (login-O spec, "Mail").
        return _go("/login?msg=reset" + ("" if sent else "&mail=0"))

    def finish_password_change(conn, request, keep_sign_in_id, password):
        """A new password, from any route: every other sign-in ends and any
        outstanding link is void; the security email goes last."""
        db.set_account(conn, password_hash=account.hash_password(password))
        db.revoke_sign_ins(conn, except_id=keep_sign_in_id)
        db.void_reset_links(conn)
        return account.notify(conn, request.app.state.mailer, "Your password was changed")

    # -- the account pages ----------------------------------------------------

    def need_fresh(request, back):
        """None when a second factor was entered in the last 10 minutes on this
        sign-in; else the redirect that asks for one and then returns to `back`."""
        if request.state.principal.fresh:
            return None
        return _go("/account/fresh?next=" + quote(back, safe="/"))

    def need_fresh_json(request):
        if request.state.principal.fresh:
            return None
        return JSONResponse({"error": "Confirm it is you first."}, status_code=403)

    def done(msg, mail_ok, path="/account"):
        return _go(f"{path}?msg={msg}" + ("" if mail_ok else "&mail=0"))

    @app.get("/account")
    def account_home(request: Request, msg: str = "", mail: str = ""):
        with conn_of(request) as conn:
            row = db.get_account(conn)
            passkeys = [dict(p) for p in db.list_passkeys(conn)]
            left = db.count_recovery_codes(conn)
            here = request.state.principal.sign_in_id
            sign_ins = [dict(s, label=account.device_label(s["user_agent"]), this=s["id"] == here)
                        for s in db.list_sign_ins(conn, auth.SIGN_IN_LIFETIME)]
        return _page(pages.account_page(
            row["email"], row["totp_secret_enc"] is not None, bool(row["emailed_codes"]),
            passkeys, request.app.state.auth.secure, left, sign_ins,
            message=pages.MESSAGES.get(msg, ""),
            problem="Couldn't send the security email." if mail == "0" else ""))

    @app.get("/account/password")
    def password_page(request: Request):
        return need_fresh(request, "/account/password") or _page(pages.password_page())

    @app.post("/account/password")
    async def change_password(request: Request):
        if (gate_ := need_fresh(request, "/account/password")):
            return gate_
        form = await forms.read_form(request)
        current, password, again = (form.get(k, "") for k in ("current", "password", "again"))
        with conn_of(request) as conn:
            wait = account.throttle_wait(conn, "password")
            if wait:
                return _page(pages.password_page(account.throttle_message(wait)), 429)
            row = db.get_account(conn)
            if not account.check_password(row["password_hash"], current):
                account.failed(conn, "password")
                return _page(pages.password_page("Wrong password."), 400)
            account.succeeded(conn, "password")
            problem = account.password_problem(password) or (
                None if password == again else "The passwords don't match.")
            if problem:
                return _page(pages.password_page(problem), 400)
            sent = finish_password_change(conn, request, request.state.principal.sign_in_id,
                                          password)
        return done("password", sent)

    @app.get("/account/totp")
    def totp_page(request: Request):
        if (gate_ := need_fresh(request, "/account/totp")):
            return gate_
        with conn_of(request) as conn:
            row = db.get_account(conn)
            if row["totp_secret_enc"] is not None:
                return _go("/account")
            secret = account.begin_totp_setup(conn, request.app.state.key)
            email = row["email"]
        return _page(pages.totp_page(secret, account.qr_svg(account.totp_uri(secret, email))))

    @app.post("/account/totp")
    async def totp_confirm(request: Request):
        if (gate_ := need_fresh(request, "/account/totp")):
            return gate_
        form = await forms.read_form(request)
        key = request.app.state.key
        with conn_of(request) as conn:
            wait = account.throttle_wait(conn, "code")
            secret = account.pending_totp_secret(conn, key)
            row = db.get_account(conn)

            def retry(problem, status):
                return _page(pages.totp_page(secret, account.qr_svg(
                    account.totp_uri(secret, row["email"])), problem), status)

            if secret is None:
                return _go("/account/totp")
            if wait:
                return retry(account.throttle_message(wait), 429)
            if not account.confirm_totp_setup(conn, key, form.get("code", "")):
                account.failed(conn, "code")
                return retry("Wrong code.", 400)
            account.succeeded(conn, "code")
            sent = account.notify(conn, request.app.state.mailer, "An authenticator app was set up")
        return done("totp", sent)

    @app.post("/account/totp/remove")
    def totp_remove(request: Request):
        if (gate_ := need_fresh(request, "/account")):
            return gate_
        with conn_of(request) as conn:
            account.remove_totp(conn)
            sent = account.notify(conn, request.app.state.mailer,
                                  "The authenticator app was removed and emailed codes turned on")
        return done("totp_removed", sent)

    @app.post("/account/emailed-codes/{state}")
    def emailed_codes(request: Request, state: str):
        if state not in ("on", "off"):
            return _not_found()
        if (gate_ := need_fresh(request, "/account")):
            return gate_
        with conn_of(request) as conn:
            if state == "off" and db.get_account(conn)["totp_secret_enc"] is None:
                # Without TOTP they are the only second factor besides a recovery code.
                return _page(pages.message_page("Emailed codes", "Set up an authenticator app first."), 400)
            db.set_account(conn, emailed_codes=int(state == "on"))
            sent = account.notify(conn, request.app.state.mailer,
                                  f"Emailed codes were turned {state}")
        return done(f"emailed_{state}", sent)

    @app.get("/account/passkeys/add")
    def passkey_add_page(request: Request):
        if not request.app.state.auth.secure:
            return _not_found()
        return need_fresh(request, "/account/passkeys/add") or _page(pages.passkey_add_page())

    @app.post("/account/passkeys/options")
    def passkey_options(request: Request):
        if (gate_ := need_fresh_json(request)):
            return gate_
        with conn_of(request) as conn:
            options = account.registration_options(
                conn, request.app.state.rp_id, request.state.principal.sign_in_id)
        return Response(options, media_type="application/json")

    @app.post("/account/passkeys/verify")
    async def passkey_verify(request: Request):
        if (gate_ := need_fresh_json(request)):
            return gate_
        data = await forms.read_json(request)
        if data is None or not isinstance(data.get("credential"), dict):
            return JSONResponse({"error": "invalid request"}, status_code=422)
        name = str(data.get("name") or "").strip()[:60] or "Passkey"
        with conn_of(request) as conn:
            if not account.finish_registration(
                    conn, request.app.state.rp_id, request.app.state.origin,
                    request.state.principal.sign_in_id, data["credential"], name):
                return JSONResponse({"error": "passkey refused"}, status_code=400)
            sent = account.notify(conn, request.app.state.mailer, "A passkey was added")
        return {"next": "/account?msg=passkey" + ("" if sent else "&mail=0")}

    @app.post("/account/passkeys/{passkey_id}/remove")
    def passkey_remove(request: Request, passkey_id: int):
        if (gate_ := need_fresh(request, "/account")):
            return gate_
        with conn_of(request) as conn:
            if not db.delete_passkey(conn, passkey_id):
                return _not_found()
            sent = account.notify(conn, request.app.state.mailer, "A passkey was removed")
        return done("passkey_removed", sent)

    @app.post("/account/recovery")
    def recovery(request: Request):
        if (gate_ := need_fresh(request, "/account")):
            return gate_
        with conn_of(request) as conn:
            codes = account.make_recovery_codes(conn)
            sent = account.notify(conn, request.app.state.mailer, "New recovery codes were made")
        return _page(pages.recovery_page(codes, mail_failed=not sent))

    @app.post("/account/sign-ins/revoke-all")
    def sign_out_everywhere(request: Request):
        with conn_of(request) as conn:
            db.revoke_sign_ins(conn)
        response = _go("/login?msg=signed_out")
        auth.clear_cookie(response, request.app.state.auth, request.app.state.auth.session_cookie)
        return response

    @app.post("/account/sign-ins/{sign_in_id}/revoke")
    def sign_out_one(request: Request, sign_in_id: int):
        # No fresh check: making things safer is never made harder.
        with conn_of(request) as conn:
            db.revoke_sign_in(conn, sign_in_id)
        if sign_in_id != request.state.principal.sign_in_id:
            return _go("/account")
        response = _go("/login?msg=signed_out")
        auth.clear_cookie(response, request.app.state.auth, request.app.state.auth.session_cookie)
        return response

    # -- the fresh check ------------------------------------------------------

    def fresh_state(request, conn):
        row = db.get_account(conn)
        passkeys = request.app.state.auth.secure and bool(db.list_passkeys(conn))
        return row["totp_secret_enc"] is not None, bool(row["emailed_codes"]), passkeys

    @app.get("/account/fresh")
    def fresh_page(request: Request, next: str = "", notice: str = ""):
        with conn_of(request) as conn:
            totp, emailed, passkey = fresh_state(request, conn)
        return _page(pages.fresh_page(auth.safe_next(next), totp, emailed, passkey, notice=notice))

    @app.post("/account/fresh")
    async def fresh(request: Request):
        form = await forms.read_form(request)
        next_, kind = auth.safe_next(form.get("next")), form.get("kind", "")
        with conn_of(request) as conn:
            totp, emailed, passkey = fresh_state(request, conn)

            def retry(problem, status):
                return _page(pages.fresh_page(next_, totp, emailed, passkey, problem), status)

            wait = account.throttle_wait(conn, "code")
            if wait:
                return retry(account.throttle_message(wait), 429)
            if kind == "totp" and totp:
                good = account.verify_totp(conn, request.app.state.key, form.get("code", ""))
                if good is None:
                    return retry(account.UNREADABLE, 503)
            elif kind == "email" and emailed:
                good = account.check_code(conn, "fresh", form.get("code", ""))
            else:
                good = False
            if not good:
                account.failed(conn, "code")
                return retry("Wrong code.", 401)
            account.succeeded(conn, "code")
            db.mark_fresh(conn, request.state.principal.sign_in_id)
        return _go(next_)

    @app.post("/account/fresh/email")
    async def fresh_email(request: Request):
        form = await forms.read_form(request)
        next_ = auth.safe_next(form.get("next"))
        with conn_of(request) as conn:
            row = db.get_account(conn)
            notice = (account.send_code(conn, request.app.state.mailer, "fresh", row["email"])
                      if row["emailed_codes"] else "")
        return _go(f"/account/fresh?next={quote(next_, safe='/')}&notice={notice}")

    @app.post("/account/fresh/passkey/options")
    def fresh_passkey_options(request: Request):
        with conn_of(request) as conn:
            options = account.assertion_options(
                conn, request.app.state.rp_id, "fresh", request.state.principal.sign_in_id)
        return Response(options, media_type="application/json")

    @app.post("/account/fresh/passkey/verify")
    async def fresh_passkey_verify(request: Request):
        data = await forms.read_json(request)
        if data is None or not isinstance(data.get("credential"), dict):
            return JSONResponse({"error": "invalid request"}, status_code=422)
        sign_in_id = request.state.principal.sign_in_id
        with conn_of(request) as conn:
            if not account.verify_assertion(
                    conn, request.app.state.rp_id, request.app.state.origin, data["credential"],
                    "fresh", sign_in_id):
                return JSONResponse({"error": "passkey refused"}, status_code=401)
            db.mark_fresh(conn, sign_in_id)
        return {"next": auth.safe_next(data.get("next"))}

    # -- machine tokens -------------------------------------------------------

    def tokens_response(conn, new_token=None, problem="", status=200):
        return _page(pages.tokens_page(db.list_tokens(conn), db.list_projects(conn),
                                       new_token, problem), status)

    @app.get("/account/tokens")
    def tokens_page(request: Request):
        if (gate_ := need_fresh(request, "/account/tokens")):
            return gate_
        with conn_of(request) as conn:
            return tokens_response(conn)

    @app.post("/account/tokens")
    async def make_token(request: Request):
        if (gate_ := need_fresh(request, "/account/tokens")):
            return gate_
        form = await forms.read_form_lists(request)

        def one(name):
            return (form.get(name) or [""])[0]

        name = one("name").strip()
        levels = [one("everything"), one("projects"), one("own")]
        with conn_of(request) as conn:
            problem = None
            try:
                wanted = [int(v) for v in form.get("project", [])]
            except ValueError:
                wanted = []
                problem = "Unknown project."
            if not name or len(name) > 100:
                problem = "Give the token a name of up to 100 characters."
            elif any(level not in account.LEVELS for level in levels) or one("expiry") not in account.EXPIRIES:
                problem = "Invalid choice."
            elif levels[1] != "none" and db.visible_project_ids(conn, wanted) != sorted(set(wanted)):
                problem = "Unknown project."
            if problem:
                return tokens_response(conn, problem=problem, status=400)
            raw = account.make_token(conn, name, *levels, account.EXPIRIES[one("expiry")], wanted)
            sent = account.notify(conn, request.app.state.mailer, f"A machine token was made: {name}")
            return tokens_response(
                conn, new_token=raw,
                problem="" if sent else "Couldn't send the security email.")

    @app.post("/account/tokens/{token_id}/revoke")
    def revoke_token(request: Request, token_id: int):
        # No fresh check: making things safer is never made harder.
        with conn_of(request) as conn:
            db.revoke_token(conn, token_id)
        return _go("/account?msg=token_revoked")

    # -- the API --------------------------------------------------------------

    @app.get("/api/whoami")
    def whoami(request: Request):
        principal = request.state.principal
        if principal.kind != "machine":
            return {"kind": principal.kind}
        return {"kind": "machine", "token": principal.token_name,
                "permissions": {"everything": principal.level_everything,
                                "projects": principal.level_projects,
                                "project_ids": list(principal.project_ids),
                                "own": principal.level_own}}

    # B's read routes go through the same check as everything else: a token
    # reads only what its permissions reach (B wrote these before tokens
    # existed, and a token with no permissions at all could read every
    # project). B's rows record no creator, so the own area reaches none of
    # them. What a principal can't read answers like what doesn't exist.

    def readable(request, project_id):
        return auth.allowed(request.state.principal, "read", project_id, None)

    @app.get("/api/projects")
    def projects(request: Request):
        with closing(db.connect(request.app.state.db_path)) as conn:
            listed = db.list_projects(conn)
        return {"projects": [p for p in listed if readable(request, p["id"])]}

    @app.get("/api/projects/{project_id}")
    def project(request: Request, project_id: int):
        with closing(db.connect(request.app.state.db_path)) as conn:
            found = db.get_project(conn, project_id)
        if found is None or not readable(request, project_id):
            return _not_found()
        for item in found["sessions"]:
            item["activity"] = request.app.state.activity.get(item["id"])
        return found

    @app.get("/api/sessions/{session_id}")
    def session(request: Request, session_id: int):
        with closing(db.connect(request.app.state.db_path)) as conn:
            found = db.get_session(conn, session_id)
        if found is None or not readable(request, found["project_id"]):
            return _not_found()
        found["activity"] = request.app.state.activity.get(found["id"])
        return found

    @app.post("/api/events")
    async def post_event(request: Request):
        data = await forms.read_json(request)
        event = events.parse(data, db.utcnow())
        if event is None:
            return JSONResponse({"error": "invalid request"}, status_code=422)
        with conn_of(request) as conn:
            outcome = events.apply(conn, request.state.principal, event,
                                   request.app.state.activity)
        return _forbidden() if outcome == "forbidden" else Response(status_code=204)

    def note_json(row):
        return {"id": row["id"], "body": row["body"], "project_id": row["project_id"],
                "created_by_token": row["created_by_token"], "created_at": row["created_at"]}

    @app.post("/api/test-notes")
    async def create_note(request: Request):
        principal = request.state.principal
        data = await forms.read_json(request)
        body, project_id = (data or {}).get("body"), (data or {}).get("project_id")
        if (not isinstance(body, str) or len(body) > NOTE_LIMIT
                or (project_id is not None and (not isinstance(project_id, int)
                                                or isinstance(project_id, bool)))):
            return JSONResponse({"error": "invalid request"}, status_code=422)
        if project_id is None:
            if not auth.allowed_anywhere(principal, "write"):
                return _forbidden()
        elif not auth.allowed(principal, "write", project_id, None):
            return _forbidden()
        with conn_of(request) as conn:
            if project_id is not None and db.get_project(conn, project_id) is None:
                return _not_found()
            note_id = db.insert_note(conn, body, project_id, principal.token_id)
            return JSONResponse(note_json(db.get_note(conn, note_id)), status_code=201)

    @app.get("/api/test-notes")
    def list_notes(request: Request):
        principal = request.state.principal
        with conn_of(request) as conn:
            rows = db.list_notes(conn)
        return {"notes": [note_json(r) for r in rows if auth.allowed(
            principal, "read", r["project_id"], r["created_by_token_id"])]}

    @app.delete("/api/test-notes/{note_id}")
    def delete_note(request: Request, note_id: int):
        principal = request.state.principal
        with conn_of(request) as conn:
            row = db.get_note(conn, note_id)
            if row is None or not auth.allowed(
                    principal, "read", row["project_id"], row["created_by_token_id"]):
                return _not_found()
            if not auth.allowed(principal, "write", row["project_id"], row["created_by_token_id"]):
                return _forbidden()
            db.delete_note(conn, note_id)
        return Response(status_code=204)

    return app


# The entry point (`uvicorn server.app:app`). Configuration is read from the
# environment at startup, not at import, so importing this module is harmless.
app = create_app()
