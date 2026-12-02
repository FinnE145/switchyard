"""Shared fixtures: a started app on a scratch database, in either mode.

The clients send the configured Origin by default, as a browser does for a
form post: the cross-site check refuses a state-changing request without one,
and the tests that check that refusal remove or change it explicitly.
"""

import socket
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from argon2 import PasswordHasher
from helpers import MailBox
from server import account, db
from server.app import Config, create_app

DEV_ORIGIN = "http://100.64.132.111:45651"
PROD_ORIGIN = "https://switchyard.fmje.dev"


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    # Nothing in the suite may reach a real host (SMTP2GO in particular): the
    # app talks to the test client in-process, and mail goes to a fake transport.
    def refuse(self, *args, **kwargs):
        raise RuntimeError("the suite must not open a network connection")
    monkeypatch.setattr(socket.socket, "connect", refuse)


@pytest.fixture(autouse=True)
def cheap_hashing(request, monkeypatch):
    # Argon2id at its real cost is ~50 ms and 64 MB a hash, and most tests sign
    # in at least once; a mutation run multiplies that by a hundred workers-worth
    # of runs. Tests of the real parameters ask for them with the marker.
    if request.node.get_closest_marker("real_hashing"):
        return
    cheap = PasswordHasher(time_cost=1, memory_cost=8, parallelism=1)
    monkeypatch.setattr(account, "_hasher", cheap)
    monkeypatch.setattr(account, "_DUMMY_HASH", cheap.hash("not-a-real-password"))


class Clock:
    def __init__(self):
        self.now = datetime(2026, 12, 2, 12, 0, 0, tzinfo=timezone.utc)

    def advance(self, seconds):
        self.now += timedelta(seconds=seconds)


@pytest.fixture
def clock(monkeypatch):
    """A frozen clock for everything that asks db.utcnow()."""
    frozen = Clock()
    monkeypatch.setattr(db, "utcnow", lambda: frozen.now)
    return frozen


@pytest.fixture
def mailbox():
    return MailBox()


@pytest.fixture
def db_path(tmp_path):
    return str(tmp_path / "t.db")


@pytest.fixture
def secret_path(tmp_path):
    return str(tmp_path / "dev" / "login-secret")


@pytest.fixture
def outbox(tmp_path):
    return str(tmp_path / "outbox")


@pytest.fixture
def dev_config(db_path, secret_path, tmp_path, outbox):
    return Config(db_path, secret_path, DEV_ORIGIN, str(tmp_path / "dev" / "secret-key"),
                  None, mail_outbox=outbox)


@pytest.fixture
def prod_config(db_path, tmp_path):
    return Config(db_path, None, PROD_ORIGIN, str(tmp_path / "data" / "secret-key"),
                  "api-key-for-tests")


@pytest.fixture
def dev_client(dev_config):
    with TestClient(create_app(dev_config), headers={"Origin": DEV_ORIGIN}) as client:
        yield client


@pytest.fixture
def secret(dev_client, secret_path):
    # Read after startup, which is what creates the file.
    with open(secret_path, encoding="utf-8") as fh:
        return fh.read().strip()


@pytest.fixture
def auth_header(secret):
    return {"Authorization": f"Bearer {secret}"}


@pytest.fixture
def prod_client(prod_config, mailbox):
    # https, so the Secure cookies the app sets are sent back.
    with TestClient(create_app(prod_config, mailbox.transport), base_url=PROD_ORIGIN,
                    headers={"Origin": PROD_ORIGIN}) as client:
        yield client
