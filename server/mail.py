"""Outgoing mail.

Invariant: this is the only module that sends mail, and it never logs a code,
a link, a key or a message body. A failed send is logged as a status and
SMTP2GO's error code, nothing else, because the body of a code mail is the
code. `send` answers True or False and never raises: the caller decides what
the page says (login-O spec, "Mail").
"""

import itertools
import logging
import os
import time

import httpx

log = logging.getLogger("uvicorn.error")

SMTP2GO_URL = "https://api.smtp2go.com/v3/email/send"
_counter = itertools.count()


class OutboxMailer:
    """Dev mode: one file per message under `directory`, mode 600, so a session
    reads a code without Finn. Dev never sends real mail."""

    def __init__(self, directory):
        self.directory = directory

    def send(self, to, subject, body):
        os.makedirs(self.directory, exist_ok=True)
        name = f"{time.time_ns()}-{next(_counter)}.txt"
        fd = os.open(os.path.join(self.directory, name),
                     os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(f"To: {to}\nSubject: {subject}\n\n{body}\n")
        return True


class Smtp2goMailer:
    """Production: SMTP2GO's HTTP API."""

    def __init__(self, api_key, sender, transport=None):
        self._key = api_key
        self._sender = sender
        # A fake transport in tests; the real network otherwise.
        self._transport = transport

    def send(self, to, subject, body):
        try:
            with httpx.Client(timeout=10, transport=self._transport) as client:
                response = client.post(
                    SMTP2GO_URL, headers={"X-Smtp2go-Api-Key": self._key},
                    json={"sender": self._sender, "to": [to], "subject": subject,
                          "text_body": body})
        except httpx.HTTPError as exc:
            log.warning("mail send failed: %s", type(exc).__name__)
            return False
        try:
            body = response.json()
        except ValueError:
            body = None
        data = body.get("data") if isinstance(body, dict) else None
        if not isinstance(data, dict):
            data = {}
        # SMTP2GO answers 200 even when the send failed: success is a 200 whose
        # data says one succeeded and none failed.
        if response.status_code == 200 and data.get("succeeded") == 1 and data.get("failed") == 0:
            return True
        log.warning("mail send failed: status %s, error %s", response.status_code,
                    data.get("error_code"))
        return False


def make_mailer(cfg, transport=None):
    """The mailer for a configuration: the outbox in dev mode, SMTP2GO otherwise."""
    if cfg.dev_login_file:
        return OutboxMailer(cfg.mail_outbox)
    return Smtp2goMailer(cfg.smtp2go_key, cfg.mail_from, transport)
