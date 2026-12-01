"""Shared fixtures: a started app on a scratch database, in either mode."""

import pytest
from fastapi.testclient import TestClient

from server.app import Config, create_app


@pytest.fixture
def db_path(tmp_path):
    return str(tmp_path / "t.db")


@pytest.fixture
def secret_path(tmp_path):
    return str(tmp_path / "dev" / "login-secret")


@pytest.fixture
def dev_client(db_path, secret_path):
    with TestClient(create_app(Config(db_path, secret_path))) as client:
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
def prod_client(db_path):
    with TestClient(create_app(Config(db_path, None))) as client:
        yield client
