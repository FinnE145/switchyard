"""Who is asking: the gate's allowlist, principals, cookies, the origin check
and the permission check every write endpoint calls.

Invariants: never runs SQL (it calls db.py). `resolve_principal` is the one
place a request becomes a principal, so step G's OAuth kind is added there and
nowhere else. Only a `finn` principal may ever answer a task: `can_answer` is
the question J must ask, and a machine token's permissions never include it.
"""

import hashlib
import hmac
import os
import secrets
from contextlib import closing
from dataclasses import dataclass

from server import db

COOKIE_NAME = "switchyard_dev"
COOKIE_MAX_AGE = 7 * 24 * 3600
#: Fixed label the dev cookie is an HMAC of. The cookie is deterministic so it
#: survives a restart; changing the secret file changes it and signs everyone out.
_COOKIE_LABEL = b"switchyard-dev-cookie-v1"

SIGN_IN_LIFETIME = 7 * 24 * 3600
PENDING_LIFETIME = 600
#: last-use times are written at most this often (seconds).
TOUCH_GAP = 60
FRESH_SECONDS = 600

#: Reachable without a principal, besides the path families below. Everything
#: else, including a path that doesn't exist, is gated by default.
ALLOWED_ALWAYS = frozenset({"/health", "/login", "/forgot"})
ALLOWED_PREFIXES = ("/login/", "/reset/", "/static/")
SIGNUP_PATH = "/signup"
ALLOWED_IN_DEV = frozenset({"/dev-login"})

LEVEL_RANK = {"none": 0, "read": 1, "write": 2}
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
#: What a sign-in may redirect to after the sign-in pages themselves.
_NOT_A_NEXT = ("/login", "/signup", "/forgot", "/reset")


@dataclass(frozen=True)
class Principal:
    kind: str
    sign_in_id: int | None = None
    #: A second factor was entered in the last FRESH_SECONDS on this sign-in.
    fresh: bool = False
    #: The raw cookie, when this request moved the sign-in's last use, so the
    #: response can refresh the cookie's Max-Age with it.
    renew: str | None = None
    token_id: int | None = None
    token_name: str | None = None
    level_everything: str = "none"
    level_projects: str = "none"
    level_own: str = "none"
    project_ids: tuple = ()


@dataclass(frozen=True)
class AuthConfig:
    #: The dev secret, or None in production mode.
    dev_secret: str | None
    db_path: str | None = None
    #: The configured origin, exactly as browsers send it in `Origin`.
    origin: str | None = None

    @property
    def secure(self):
        return bool(self.origin) and self.origin.startswith("https://")

    @property
    def session_cookie(self):
        # __Host- makes the browser refuse the cookie unless it is Secure, has
        # Path=/ and no Domain; it can't be Secure on the plain-HTTP dev server.
        return "__Host-switchyard" if self.secure else "switchyard_session"

    @property
    def pending_cookie(self):
        return "__Host-switchyard-pending" if self.secure else "switchyard_pending"


def digest(text):
    """SHA-256 of a random token, code or link: what the database keeps."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def new_token():
    """256 random bits, URL-safe (43 characters)."""
    return secrets.token_urlsafe(32)


def load_or_create_secret(path):
    """A secret file's contents; created (32 random bytes as hex, mode 600,
    parent directory too) when missing, reused when present so the secret
    survives restarts and --reload."""
    if not os.path.exists(path):
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        # O_EXCL with the mode in the same call: the file is never readable by
        # anyone else, not even for an instant.
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as fh:
            fh.write(secrets.token_hex(32))
    with open(path, encoding="utf-8") as fh:
        # Stripped so an editor's trailing newline doesn't change the secret.
        secret = fh.read().strip()
    if not secret:
        # An empty secret would let an empty bearer token in.
        raise ValueError(f"secret file {path} is empty: delete it to get a new secret")
    return secret


def _same(a, b):
    # Bytes, so a non-ASCII value is a mismatch rather than a TypeError.
    return hmac.compare_digest(a.encode("utf-8"), b.encode("utf-8"))


def cookie_value(secret):
    return hmac.new(secret.encode("utf-8"), _COOKIE_LABEL, hashlib.sha256).hexdigest()


def secret_matches(auth, candidate):
    return auth.dev_secret is not None and _same(candidate, auth.dev_secret)


def is_account_path(path):
    return path == "/account" or path.startswith("/account/")


def is_allowed_without_principal(auth, path):
    if path in ALLOWED_ALWAYS or path.startswith(ALLOWED_PREFIXES):
        return True
    if path == SIGNUP_PATH or path.startswith(SIGNUP_PATH + "/"):
        # The page goes away once the account exists, so nothing on the normal
        # sign-in path carries sign-up logic. The handlers check again.
        if auth.db_path is None:
            return False
        with closing(db.connect(auth.db_path)) as conn:
            return not db.account_exists(conn)
    return auth.dev_secret is not None and path in ALLOWED_IN_DEV


def origin_ok(auth, method, headers):
    """The CSRF defence for everything that changes state, signed in or not
    (login CSRF included): an `Origin` equal to the configured one or, with no
    `Origin`, `Sec-Fetch-Site: same-origin`. A bearer request is exempt: it
    carries no ambient credential for another site to ride."""
    if method.upper() in SAFE_METHODS:
        return True
    if headers.get("authorization", "")[:7].lower() == "bearer ":
        return True
    origin = headers.get("origin")
    if origin is not None:
        return auth.origin is not None and origin == auth.origin
    return headers.get("sec-fetch-site") == "same-origin"


def safe_next(value):
    """Where to go after signing in: a local path, else /account. `//x` and
    `/\\x` are other hosts to a browser; control characters could split a header."""
    if (not isinstance(value, str) or not value.startswith("/")
            or value.startswith(("//", "/\\")) or any(ord(c) < 32 or ord(c) == 127 for c in value)
            or len(value) > 2048):
        return "/account"
    if value.startswith(_NOT_A_NEXT):
        return "/account"
    return value


def resolve_principal(auth, headers, cookies):
    """The one place a request becomes a principal; None means unauthenticated.

    A request with an Authorization header is decided by it alone and never by
    a cookie: the origin check exempts bearer requests, so a bearer request must
    never also be able to use the browser's sign-in."""
    authorization = headers.get("authorization")
    if authorization is not None:
        scheme, _, token = authorization.partition(" ")
        if scheme.lower() != "bearer" or not token:
            return None
        if auth.dev_secret is not None and _same(token, auth.dev_secret):
            return Principal("dev")
        if token.startswith("sy_"):
            return _machine(auth, token)
        return None
    if auth.dev_secret is not None:
        cookie = cookies.get(COOKIE_NAME, "")
        if cookie and _same(cookie, cookie_value(auth.dev_secret)):
            return Principal("dev")
    raw = cookies.get(auth.session_cookie, "")
    if raw:
        return _finn(auth, raw)
    return None


def _machine(auth, raw):
    if auth.db_path is None:
        return None
    with closing(db.connect(auth.db_path)) as conn:
        token = db.get_live_token(conn, digest(raw))
        if token is None:
            return None
        db.touch_token(conn, token["id"], TOUCH_GAP)
    return Principal(
        "machine", token_id=token["id"], token_name=token["name"],
        level_everything=token["level_everything"], level_projects=token["level_projects"],
        level_own=token["level_own"], project_ids=tuple(token["project_ids"]))


def _finn(auth, raw):
    if auth.db_path is None:
        return None
    with closing(db.connect(auth.db_path)) as conn:
        row = db.get_sign_in(conn, digest(raw), SIGN_IN_LIFETIME)
        if row is None:
            return None
        touched = db.touch_sign_in(conn, row["id"], TOUCH_GAP)
    fresh = (row["last_fresh_at"] is not None
             and row["last_fresh_at"] > db.later(-FRESH_SECONDS))
    return Principal("finn", sign_in_id=row["id"], fresh=fresh, renew=raw if touched else None)


def can_answer(principal):
    """True only for `finn`: anything that can answer a task can steer a session
    with that session's permissions, so a token never can, whatever it holds."""
    return principal.kind == "finn"


def allowed(principal, need, project_id, created_by_token_id):
    """The one check every endpoint calls. `need` is "read" or "write" (write
    includes read); `project_id` and `created_by_token_id` are those of the
    thing touched, or of the project a new thing goes into (None for no
    project, or a thing nobody token made). `finn` and `dev` pass everything; a
    token passes if ANY of its areas allows it."""
    if principal.kind in ("finn", "dev"):
        return True
    if principal.kind != "machine":
        return False
    wanted = LEVEL_RANK[need]
    if LEVEL_RANK[principal.level_everything] >= wanted:
        return True
    if (LEVEL_RANK[principal.level_projects] >= wanted and project_id is not None
            and project_id in principal.project_ids):
        return True
    return (LEVEL_RANK[principal.level_own] >= wanted and created_by_token_id is not None
            and created_by_token_id == principal.token_id)


def allowed_anywhere(principal, need):
    """Whether any area of the principal reaches `need`, for creating a thing
    that goes into no project."""
    if principal.kind in ("finn", "dev"):
        return True
    if principal.kind != "machine":
        return False
    wanted = LEVEL_RANK[need]
    return any(LEVEL_RANK[level] >= wanted for level in (
        principal.level_everything, principal.level_projects, principal.level_own))


def cookie_flags(auth, max_age):
    return dict(httponly=True, samesite="lax", path="/", secure=auth.secure, max_age=max_age)


def set_session_cookie(response, auth, raw):
    response.set_cookie(auth.session_cookie, raw, **cookie_flags(auth, SIGN_IN_LIFETIME))


def set_pending_cookie(response, auth, raw):
    response.set_cookie(auth.pending_cookie, raw, **cookie_flags(auth, PENDING_LIFETIME))


def clear_cookie(response, auth, name):
    response.set_cookie(name, "", **cookie_flags(auth, 0))


# Server-rendered, no script, no styling beyond the browser's (B spec, "Dev sign-in").
def page(signed_in, message=""):
    if signed_in:
        body = ('<p>Signed in (dev).</p>'
                '<form method="post"><button name="action" value="signout">Sign out</button></form>')
    else:
        body = ((f"<p>{message}</p>" if message else "") +
                '<form method="post"><label>Secret <input type="password" name="secret"></label> '
                '<button>Sign in</button></form>')
    return ("<!doctype html><html><head><meta charset=\"utf-8\">"
            "<title>Switchyard dev sign-in</title></head><body>"
            f"<h1>Switchyard dev sign-in</h1>{body}</body></html>")
