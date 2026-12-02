"""The account's logic, behind the routes: passwords, second factors, recovery
codes, passkeys, sign-ins, the fresh check, throttling, machine tokens.

Invariants: runs no SQL (db.py does) and renders nothing (pages.py does). No
failure branch here is silent: a refused code, a throttled try and a failed mail
all return something the route turns into a sentence. Nothing is ever compared
with `==` where the value is a secret.
"""

import base64
import hmac
import json
import logging
import math
import re
import secrets
from datetime import timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import pyotp
import segno
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from webauthn import (
    generate_authentication_options, generate_registration_options, options_to_json,
    verify_authentication_response, verify_registration_response)
from webauthn.helpers import base64url_to_bytes
from webauthn.helpers.structs import (
    AuthenticatorSelectionCriteria, PublicKeyCredentialDescriptor, ResidentKeyRequirement,
    UserVerificationRequirement)

from server import auth, db

log = logging.getLogger("uvicorn.error")

PASSWORD_MIN = 12
PASSWORD_MAX = 1024
CODE_SECONDS = 600
CODE_TRIES = 5
SENDS_PER_HOUR = 5
RESET_FORGOT_SECONDS = 1800
CHALLENGE_SECONDS = 300
TOTP_STEP = 30
RECOVERY_COUNT = 10
THROTTLE_FREE = 2
THROTTLE_CAP = 300
LEVELS = ("none", "read", "write")
#: What the token form offers for an expiry: its value -> days (None: never).
EXPIRIES = {"never": None, "30": 30, "90": 90, "365": 365}

_hasher = PasswordHasher()
# Verified against when the email is wrong or there is no password, so a wrong
# email costs the same work as a wrong password and neither is revealed.
_DUMMY_HASH = _hasher.hash("not-a-real-password")
_EMAIL = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")
_B32 = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567"


# -- passwords and email ----------------------------------------------------

def clean_email(text):
    """The address, trimmed; None if it isn't plausibly one."""
    email = (text or "").strip()
    return email if len(email) <= 254 and _EMAIL.fullmatch(email) else None


def same_email(a, b):
    return a.strip().lower() == b.strip().lower()


def password_problem(password):
    if len(password) < PASSWORD_MIN:
        return f"Use at least {PASSWORD_MIN} characters."
    if len(password) > PASSWORD_MAX:
        return f"Use at most {PASSWORD_MAX:,} characters."
    return None


def hash_password(password):
    return _hasher.hash(password)


def check_password(stored_hash, candidate):
    """True if `candidate` matches; the same work whether or not there is a hash."""
    candidate = candidate[:PASSWORD_MAX + 1]
    try:
        _hasher.verify(stored_hash or _DUMMY_HASH, candidate)
    except (VerificationError, InvalidHashError):
        return False
    return stored_hash is not None


def rehash_if_old(conn, stored_hash, password):
    if _hasher.check_needs_rehash(stored_hash):
        db.set_account(conn, password_hash=hash_password(password))


# -- throttling -------------------------------------------------------------

def throttle_wait(conn, kind):
    """Seconds still to wait before the next try of `kind`; 0 when it may go."""
    failures, last = db.get_throttle(conn, kind)
    if failures <= THROTTLE_FREE:
        return 0
    delay = min(2 ** min(failures - 3, 12), THROTTLE_CAP)
    elapsed = (db.utcnow() - db.parse_time(last)).total_seconds()
    return max(0, math.ceil(delay - elapsed))


def throttle_message(wait):
    return f"Too many tries. Wait {wait} seconds."


def failed(conn, kind):
    db.add_failure(conn, kind)


def succeeded(conn, kind):
    db.clear_throttle(conn, kind)


# -- the TOTP secret --------------------------------------------------------

def load_key(path):
    """The 32-byte key the TOTP secret is encrypted with. It lives in a file
    and never in the database, so a copy of the database can't produce codes."""
    key = bytes.fromhex(auth.load_or_create_secret(path))
    if len(key) != 32:
        raise ValueError(f"secret key file {path} must hold 32 bytes as hex")
    return key


def encrypt(key, text):
    nonce = secrets.token_bytes(12)
    sealed = AESGCM(key).encrypt(nonce, text.encode("utf-8"), b"switchyard-totp")
    return base64.urlsafe_b64encode(nonce + sealed).decode("ascii")


def decrypt(key, token):
    raw = base64.urlsafe_b64decode(token.encode("ascii"))
    return AESGCM(key).decrypt(raw[:12], raw[12:], b"switchyard-totp").decode("utf-8")


#: What the pages say when the stored secret won't decrypt (see `_readable`).
UNREADABLE = "The authenticator app can't be checked. Use another way."


def _readable(key, token):
    """The secret, or None when this key can't open it: the key file was lost
    or replaced, so every code would fail. Logged, so it is never silent; the
    way back is an emailed or recovery code, or the reset command."""
    try:
        return decrypt(key, token)
    except InvalidTag:
        log.warning("the authenticator secret can't be decrypted: the secret key file changed. "
                    "Sign in another way and set TOTP up again, or run the reset command.")
        return None


def new_totp_secret():
    return pyotp.random_base32()


def totp_uri(secret, email):
    return pyotp.TOTP(secret).provisioning_uri(name=email, issuer_name="Switchyard")


def qr_svg(text):
    return segno.make(text, error="m").svg_inline(scale=5, border=2, dark="#000", light="#fff")


def _digits(code):
    code = re.sub(r"\s", "", code or "")
    return code if re.fullmatch(r"\d{6}", code) else None


def _totp_step(secret, code):
    """The 30-second step `code` is valid for, within one step of drift either
    way; None if it matches none."""
    code = _digits(code)
    if code is None:
        return None
    totp = pyotp.TOTP(secret)
    now_step = int(db.utcnow().timestamp() // TOTP_STEP)
    for step in (now_step - 1, now_step, now_step + 1):
        if hmac.compare_digest(totp.at(step * TOTP_STEP), code):
            return step
    return None


def verify_totp(conn, key, code):
    """True once per code: the accepted step is stored, and a step at or before
    it is refused. None when the secret can't be decrypted (no code could pass)."""
    row = db.get_account(conn)
    if row is None or row["totp_secret_enc"] is None:
        return False
    secret = _readable(key, row["totp_secret_enc"])
    if secret is None:
        return None
    step = _totp_step(secret, code)
    return step is not None and db.advance_totp_step(conn, step)


def begin_totp_setup(conn, key):
    """A fresh secret held (encrypted) until a current code confirms it; returns it."""
    secret = new_totp_secret()
    db.set_account(conn, totp_pending_enc=encrypt(key, secret))
    return secret


def pending_totp_secret(conn, key):
    row = db.get_account(conn)
    # Unreadable is the same as none: the setup page starts a new one.
    return _readable(key, row["totp_pending_enc"]) if row and row["totp_pending_enc"] else None


def confirm_totp_setup(conn, key, code):
    secret = pending_totp_secret(conn, key)
    step = _totp_step(secret, code) if secret else None
    if step is None:
        return False
    db.set_account(conn, totp_secret_enc=encrypt(key, secret), totp_pending_enc=None,
                   totp_last_step=step)
    return True


def remove_totp(conn):
    """Removing TOTP turns emailed codes back on: a sign-in must always have a
    second factor."""
    db.set_account(conn, totp_secret_enc=None, totp_pending_enc=None,
                   totp_last_step=None, emailed_codes=1)


# -- emailed codes ----------------------------------------------------------

def send_code(conn, mailer, purpose, to):
    """"sent", "capped" (the hourly cap) or "failed" (the mail didn't go)."""
    if db.count_codes_since(conn, db.later(-3600)) >= SENDS_PER_HOUR:
        return "capped"
    code = f"{secrets.randbelow(10 ** 6):06d}"
    db.insert_code(conn, purpose, auth.digest(code), CODE_SECONDS)
    sent = mailer.send(to, "Switchyard code",
                       f"Your code is {code}. It expires in {CODE_SECONDS // 60} minutes.")
    return "sent" if sent else "failed"


def check_code(conn, purpose, code):
    """Every try counts, right or wrong; the live code dies at its fifth."""
    code = _digits(code)
    row = db.spend_code_try(conn, purpose, CODE_TRIES)
    if row is None or code is None:
        return False
    return hmac.compare_digest(auth.digest(code), row["code_hash"]) and db.use_code(conn, row["id"])


# -- recovery codes ---------------------------------------------------------

def _normalize_recovery(text):
    return re.sub(r"[\s-]", "", text or "").upper()


def make_recovery_codes(conn):
    """Ten new codes (the old set is void); returned for showing once."""
    plain = ["".join(secrets.choice(_B32) for _ in range(16)) for _ in range(RECOVERY_COUNT)]
    db.replace_recovery_codes(conn, [auth.digest(code) for code in plain])
    return ["-".join(code[i:i + 4] for i in range(0, 16, 4)) for code in plain]


def use_recovery_code(conn, text):
    code = _normalize_recovery(text)
    if len(code) != 16 or any(c not in _B32 for c in code):
        return False
    return db.use_recovery_code(conn, auth.digest(code))


# -- sign-ins ---------------------------------------------------------------

def start_sign_in(conn, user_agent):
    """A new sign-in (which counts as a fresh check); returns the raw cookie value."""
    raw = auth.new_token()
    db.insert_sign_in(conn, auth.digest(raw), (user_agent or "")[:300])
    return raw


def start_pending_login(conn):
    raw = auth.new_token()
    db.insert_pending_login(conn, auth.digest(raw), auth.PENDING_LIFETIME)
    return raw


def pending_login_ok(conn, raw):
    return bool(raw) and db.pending_login_valid(conn, auth.digest(raw))


def device_label(user_agent):
    """A coarse "Browser on OS" from a User-Agent; it is only a label."""
    ua = user_agent or ""
    browser = next((name for needle, name in (
        ("Edg/", "Edge"), ("OPR/", "Opera"), ("Firefox/", "Firefox"), ("Chrome/", "Chrome"),
        ("CriOS/", "Chrome"), ("Safari/", "Safari")) if needle in ua), "Browser")
    system = next((name for needle, name in (
        ("iPhone", "iPhone"), ("iPad", "iPad"), ("Android", "Android"), ("Windows", "Windows"),
        ("Mac OS X", "macOS"), ("CrOS", "ChromeOS"), ("Linux", "Linux")) if needle in ua),
        "unknown system")
    return f"{browser} on {system}"


# -- security email ---------------------------------------------------------

def toronto(moment):
    try:
        local = moment.astimezone(ZoneInfo("America/Toronto"))
    except ZoneInfoNotFoundError:
        # A slim image without tz data: say UTC rather than fail the mail.
        return moment.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    return local.strftime("%Y-%m-%d %H:%M %Z")


def notify(conn, mailer, what):
    """The security email for one event; True if it went. The action it reports
    is already done and never waits on this or fails because of it."""
    row = db.get_account(conn)
    if row is None:
        return False
    body = (f"{what} at {toronto(db.utcnow())}.\n"
            "If this wasn't you, run the reset command on fe-pro.")
    return mailer.send(row["email"], "Switchyard security", body)


# -- passkeys ---------------------------------------------------------------

_USER_HANDLE = b"switchyard-account-1"


def _challenge_of(credential):
    """The challenge the browser signed, from the client data it sent back."""
    data = json.loads(base64url_to_bytes(credential["response"]["clientDataJSON"]))
    return base64url_to_bytes(data["challenge"])


def registration_options(conn, rp_id, sign_in_id):
    row = db.get_account(conn)
    options = generate_registration_options(
        rp_id=rp_id, rp_name="Switchyard", user_name=row["email"], user_id=_USER_HANDLE,
        authenticator_selection=AuthenticatorSelectionCriteria(
            resident_key=ResidentKeyRequirement.REQUIRED,
            user_verification=UserVerificationRequirement.REQUIRED),
        exclude_credentials=[PublicKeyCredentialDescriptor(id=p["credential_id"])
                             for p in db.list_passkeys(conn)])
    db.insert_challenge(conn, options.challenge, "register", sign_in_id, CHALLENGE_SECONDS)
    return options_to_json(options)


def finish_registration(conn, rp_id, origin, sign_in_id, credential, name):
    """True if the passkey was verified and stored."""
    try:
        challenge = _challenge_of(credential)
        if not db.claim_challenge(conn, challenge, "register", sign_in_id):
            return False
        verified = verify_registration_response(
            credential=credential, expected_challenge=challenge, expected_rp_id=rp_id,
            expected_origin=origin, require_user_verification=True)
    except Exception as exc:  # the library raises many types for hostile input
        log.info("passkey registration refused: %s", type(exc).__name__)
        return False
    db.insert_passkey(conn, verified.credential_id, verified.credential_public_key,
                      verified.sign_count, name)
    return True


def assertion_options(conn, rp_id, ceremony, sign_in_id=None):
    # No allowed credentials: the passkey is discoverable, so nobody types an
    # email first.
    options = generate_authentication_options(
        rp_id=rp_id, user_verification=UserVerificationRequirement.REQUIRED)
    db.insert_challenge(conn, options.challenge, ceremony, sign_in_id, CHALLENGE_SECONDS)
    return options_to_json(options)


def verify_assertion(conn, rp_id, origin, credential, ceremony, sign_in_id=None):
    """True if a stored passkey signed a live challenge for this ceremony."""
    try:
        challenge = _challenge_of(credential)
        # Claimed before verifying, so a failed attempt burns it too.
        if not db.claim_challenge(conn, challenge, ceremony, sign_in_id):
            return False
        passkey = db.get_passkey(conn, base64url_to_bytes(credential["rawId"]))
        if passkey is None:
            return False
        verified = verify_authentication_response(
            credential=credential, expected_challenge=challenge, expected_rp_id=rp_id,
            expected_origin=origin, credential_public_key=bytes(passkey["public_key"]),
            credential_current_sign_count=passkey["sign_count"], require_user_verification=True)
    except Exception as exc:
        log.info("passkey sign-in refused: %s", type(exc).__name__)
        return False
    return db.use_passkey(conn, passkey["id"], passkey["sign_count"], verified.new_sign_count)


# -- machine tokens ---------------------------------------------------------

def make_token(conn, name, everything, projects, own, expiry_days, project_ids):
    """A new machine token; returns the raw value, shown once and kept nowhere."""
    raw = "sy_" + auth.new_token()
    expires = None if expiry_days is None else db.later(expiry_days * 86400)
    db.insert_token(conn, auth.digest(raw), name, everything, projects, own, expires,
                    project_ids if projects != "none" else [])
    return raw
