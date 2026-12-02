"""Things several test files need: reading mail, walking the sign-up and
sign-in flows the way a browser would, and a software authenticator."""

import json
import re
from pathlib import Path

import httpx

EMAIL = "finn@example.test"
PASSWORD = "correct horse battery staple"


class MailBox:
    """A fake SMTP2GO: records what the app sends and answers as it does."""

    def __init__(self):
        self.sent = []
        self.answer = {"data": {"succeeded": 1, "failed": 0}}
        self.status = 200
        self.transport = httpx.MockTransport(self._handle)

    def _handle(self, request):
        self.sent.append({"url": str(request.url), "headers": dict(request.headers),
                          "timeout": request.extensions.get("timeout"),
                          "json": json.loads(request.content)})
        return httpx.Response(self.status, json=self.answer)

    def bodies(self):
        return [m["json"]["text_body"] for m in self.sent]

    def subjects(self):
        return [m["json"]["subject"] for m in self.sent]


def outbox_mails(outbox):
    """The dev outbox's messages, oldest first, as (to, subject, body)."""
    out = []
    for path in sorted(Path(outbox).glob("*.txt")):
        head, _, body = path.read_text().partition("\n\n")
        fields = dict(line.split(": ", 1) for line in head.splitlines())
        out.append((fields["To"], fields["Subject"], body.strip()))
    return out


def code_in(text):
    return re.search(r"Your code is (\d{6})\.", text).group(1)


def outbox_code(outbox):
    return code_in(outbox_mails(outbox)[-1][2])


def sign_up(client, outbox, email=EMAIL, password=PASSWORD):
    """The real two-step sign-up; returns the confirm response (a redirect)."""
    client.post("/signup", data={"email": email, "password": password, "again": password})
    return client.post("/signup/confirm", data={"code": outbox_code(outbox)},
                       follow_redirects=False)


def link_in(text):
    return re.search(r"https?://\S+/reset/(\S+)", text).group(1)


def new_browser(client):
    """Another browser on the same running app: its own cookie jar."""
    from fastapi.testclient import TestClient
    return TestClient(client.app, base_url=str(client.base_url),
                      headers={"Origin": client.headers["origin"]})


def password_step(client, email=EMAIL, password=PASSWORD, next_=None):
    data = {"email": email, "password": password}
    if next_ is not None:
        data["next"] = next_
    return client.post("/login", data=data, follow_redirects=False)


def sign_in_with_email_code(client, outbox, next_=None):
    """Password, then the emailed code that went out by itself (TOTP off)."""
    step = password_step(client, next_=next_)
    assert step.status_code == 303, step.text
    return client.post("/login/second", data={
        "kind": "email", "code": outbox_code(outbox), **({"next": next_} if next_ else {})},
        follow_redirects=False)


def db_conn(db_path):
    from server import db
    return db.connect(db_path)


def totp_secret(client, db_path):
    """The account's base32 TOTP secret, decrypted the way the app does."""
    from server import account
    with db_conn(db_path) as conn:
        row = conn.execute("SELECT totp_secret_enc FROM account").fetchone()
    return account.decrypt(client.app.state.key, row[0])


def setup_totp(client, db_path):
    """Set TOTP up through the pages; returns the base32 secret."""
    import pyotp
    from server import db
    page = client.get("/account/totp")
    assert page.status_code == 200, page.status_code
    secret = re.search(r"<code>([A-Z2-7]+)</code>", page.text).group(1)
    code = pyotp.TOTP(secret).at(int(db.utcnow().timestamp()))
    done = client.post("/account/totp", data={"code": code}, follow_redirects=False)
    assert done.headers["location"].startswith("/account?msg=totp"), done.headers
    return secret


def totp_now(secret, offset=0):
    import pyotp
    from server import db
    return pyotp.TOTP(secret).at(int(db.utcnow().timestamp()) + 30 * offset)


def _b64u(data):
    import base64
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


class SoftAuthenticator:
    """A P-256 software authenticator building real WebAuthn responses
    (attestation `none`, ES256), so the server's verification is exercised
    against the format it will see from a phone, not against a mock."""

    def __init__(self, rp_id="switchyard.fmje.dev", origin="https://switchyard.fmje.dev"):
        import os
        from cryptography.hazmat.primitives.asymmetric import ec
        self.rp_id, self.origin = rp_id, origin
        self.key = ec.generate_private_key(ec.SECP256R1())
        self.credential_id = os.urandom(32)
        self.counter = 0

    def _client_data(self, kind, challenge, origin):
        return json.dumps({"type": kind, "challenge": challenge, "origin": origin or self.origin,
                           "crossOrigin": False}).encode()

    def _rp_hash(self):
        import hashlib
        return hashlib.sha256(self.rp_id.encode()).digest()

    def register(self, options, origin=None, user_verified=True):
        import cbor2
        import struct
        numbers = self.key.public_key().public_numbers()
        cose = cbor2.dumps({1: 2, 3: -7, -1: 1, -2: numbers.x.to_bytes(32, "big"),
                            -3: numbers.y.to_bytes(32, "big")})
        # flags: user present, user verified (optional), attested credential data
        flags = 0x01 | (0x04 if user_verified else 0) | 0x40
        auth_data = (self._rp_hash() + bytes([flags]) + struct.pack(">I", self.counter)
                     + b"\x00" * 16 + struct.pack(">H", len(self.credential_id))
                     + self.credential_id + cose)
        attestation = cbor2.dumps({"fmt": "none", "attStmt": {}, "authData": auth_data})
        client_data = self._client_data("webauthn.create", options["challenge"], origin)
        return {"id": _b64u(self.credential_id), "rawId": _b64u(self.credential_id),
                "type": "public-key",
                "response": {"clientDataJSON": _b64u(client_data),
                             "attestationObject": _b64u(attestation)}}

    def sign(self, options, origin=None, counter=None, user_verified=True):
        import hashlib
        import struct
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.asymmetric import ec
        self.counter = self.counter + 1 if counter is None else counter
        flags = 0x01 | (0x04 if user_verified else 0)
        auth_data = self._rp_hash() + bytes([flags]) + struct.pack(">I", self.counter)
        client_data = self._client_data("webauthn.get", options["challenge"], origin)
        signature = self.key.sign(auth_data + hashlib.sha256(client_data).digest(),
                                  ec.ECDSA(hashes.SHA256()))
        return {"id": _b64u(self.credential_id), "rawId": _b64u(self.credential_id),
                "type": "public-key",
                "response": {"clientDataJSON": _b64u(client_data),
                             "authenticatorData": _b64u(auth_data), "signature": _b64u(signature),
                             "userHandle": _b64u(b"switchyard-account-1")}}
