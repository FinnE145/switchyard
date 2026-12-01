"""Who is asking: the gate's allowlist, principals, and the dev sign-in.

Invariant: never touches the database in step B. Step O adds its principal
kinds (`finn`, `machine`) inside `resolve_principal` and nowhere else, and the
rule it inherits is that only a `finn` principal may ever answer a task.
"""

import hashlib
import hmac
import os
import secrets
from dataclasses import dataclass

COOKIE_NAME = "switchyard_dev"
COOKIE_MAX_AGE = 7 * 24 * 3600
#: Fixed label the cookie is an HMAC of. The cookie is deterministic so it
#: survives a restart; changing the secret file changes it and signs everyone out.
_COOKIE_LABEL = b"switchyard-dev-cookie-v1"

#: Reachable without a principal. Everything else is gated, and anything not
#: named here (including a path that doesn't exist) is gated by default.
ALLOWED_ALWAYS = frozenset({"/health"})
ALLOWED_IN_DEV = frozenset({"/dev-login"})


@dataclass(frozen=True)
class Principal:
    kind: str


@dataclass(frozen=True)
class AuthConfig:
    #: The dev secret, or None in production mode (no way to sign in at all).
    dev_secret: str | None


def load_or_create_secret(path):
    """The dev secret: the file's contents; created (32 random bytes as hex,
    mode 600, parent directory too) when missing, reused when present so the
    secret survives restarts and --reload."""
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
        raise ValueError(f"dev login file {path} is empty: delete it to get a new secret")
    return secret


def _same(a, b):
    # Bytes, so a non-ASCII value is a mismatch rather than a TypeError.
    return hmac.compare_digest(a.encode("utf-8"), b.encode("utf-8"))


def cookie_value(secret):
    return hmac.new(secret.encode("utf-8"), _COOKIE_LABEL, hashlib.sha256).hexdigest()


def secret_matches(auth, candidate):
    return auth.dev_secret is not None and _same(candidate, auth.dev_secret)


def is_allowed_without_principal(auth, path):
    if path in ALLOWED_ALWAYS:
        return True
    return auth.dev_secret is not None and path in ALLOWED_IN_DEV


def resolve_principal(auth, headers, cookies):
    """The one place a request becomes a principal; None means unauthenticated."""
    if auth.dev_secret is None:
        return None
    scheme, _, token = headers.get("authorization", "").partition(" ")
    if scheme.lower() == "bearer" and token and _same(token, auth.dev_secret):
        return Principal("dev")
    cookie = cookies.get(COOKIE_NAME, "")
    if cookie and _same(cookie, cookie_value(auth.dev_secret)):
        return Principal("dev")
    return None


# Server-rendered, no script, no styling beyond the browser's (spec, "Dev sign-in").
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
