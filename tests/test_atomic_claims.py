"""The use-once and try-limit rules, one level down: each is a single UPDATE
whose row count says who won, so these call the queries directly. The routes
check the same things first, so a route-level test can't tell a missing atomic
guard from a present one; only two claims at once could, and these are the
sequential form of that."""

from contextlib import closing

import pytest

from server import db


@pytest.fixture
def conn(db_path, clock):
    db.migrate(db_path)
    with closing(db.connect(db_path)) as connection:
        yield connection


def test_a_reset_link_is_claimed_once_and_not_after_its_expiry(conn, clock):
    # source: docs/specs/login-O.md "Recovery, in order" -- single use (the claim itself, not only the check before it), 30 minutes
    db.insert_reset_link(conn, "h1", "forgot", 1800)
    assert db.use_reset_link(conn, "h1") is True
    assert db.use_reset_link(conn, "h1") is False
    db.insert_reset_link(conn, "h2", "forgot", 1800)
    clock.advance(1801)
    assert db.use_reset_link(conn, "h2") is False
    assert db.reset_link_valid(conn, "h2") is False


def test_a_pending_sign_in_is_consumed_once_and_not_after_its_expiry(conn, clock):
    # source: docs/specs/login-O.md "Signing in" -- a pending sign-in: 10 minutes, and it is spent by the second factor that completes it
    db.insert_pending_login(conn, "p1", 600)
    assert db.consume_pending_login(conn, "p1") is True
    assert db.consume_pending_login(conn, "p1") is False
    db.insert_pending_login(conn, "p2", 600)
    clock.advance(601)
    assert db.consume_pending_login(conn, "p2") is False


def test_a_pending_sign_up_expires(conn, clock):
    # source: docs/specs/login-O.md "The account and sign-up" -- a pending sign-up expires with its code, 10 minutes
    db.set_pending_signup(conn, "a@example.test", "hash", 600)
    assert db.get_pending_signup(conn)["email"] == "a@example.test"
    clock.advance(601)
    assert db.get_pending_signup(conn) is None


def test_a_passkey_use_is_claimed_against_the_count_it_was_read_at(conn):
    # source: docs/specs/login-O.md "Passkeys" -- a sign count that moved under us is refused (two sign-ins racing on one credential)
    passkey = db.insert_passkey(conn, b"c", b"k", 0, "Phone")
    assert db.use_passkey(conn, passkey, 0, 5) is True
    assert db.use_passkey(conn, passkey, 0, 6) is False
    assert conn.execute("SELECT sign_count FROM passkeys").fetchone()[0] == 5


def test_a_recovery_code_is_claimed_once(conn):
    # source: docs/specs/login-O.md "Second factors" -- single use
    db.replace_recovery_codes(conn, ["aaa", "bbb"])
    assert db.use_recovery_code(conn, "aaa") is True
    assert db.use_recovery_code(conn, "aaa") is False
    assert db.use_recovery_code(conn, "zzz") is False
    assert db.count_recovery_codes(conn) == 1


def test_an_emailed_code_try_is_counted_in_the_update_and_stops_at_the_limit(conn):
    # source: docs/specs/login-O.md "Second factors" -- at most 5 tries each, single use
    db.insert_code(conn, "sign_in", "hash", 600)
    assert [bool(db.spend_code_try(conn, "sign_in", 5)) for _ in range(7)] == [True] * 5 + [False] * 2
    assert conn.execute("SELECT tries FROM email_codes").fetchone()[0] == 5


def test_a_voided_code_stays_dead_even_when_the_newer_one_is_used_up(conn):
    # source: docs/specs/login-O.md "Second factors" -- a new code voids the previous one
    db.insert_code(conn, "sign_in", "old", 600)
    db.insert_code(conn, "sign_in", "new", 600)
    for _ in range(5):
        db.spend_code_try(conn, "sign_in", 5)
    assert db.spend_code_try(conn, "sign_in", 5) is None   # not the old one, which was voided


def test_a_challenge_is_claimed_once_for_its_ceremony_and_sign_in(conn, clock):
    # source: docs/specs/login-O.md "Passkeys" -- single use, bound to the ceremony (and the sign-in) that asked for it
    sign_in = db.insert_sign_in(conn, "t", "ua")
    db.insert_challenge(conn, b"c1", "register", sign_in, 300)
    assert db.claim_challenge(conn, b"c1", "login", sign_in) is False
    assert db.claim_challenge(conn, b"c1", "register", None) is False
    assert db.claim_challenge(conn, b"c1", "register", sign_in + 1) is False
    assert db.claim_challenge(conn, b"c1", "register", sign_in) is True
    assert db.claim_challenge(conn, b"c1", "register", sign_in) is False
    db.insert_challenge(conn, b"c2", "login", None, 300)
    clock.advance(301)
    assert db.claim_challenge(conn, b"c2", "login", None) is False


def test_a_totp_step_only_moves_forward(conn):
    # source: docs/specs/login-O.md "Second factors" -- the last accepted step is stored; a step at or before it is refused
    db.create_account(conn, "a@example.test", "hash")
    assert [db.advance_totp_step(conn, s) for s in (10, 10, 9, 11)] == [True, False, False, True]


def test_an_emailed_code_is_used_once_even_when_two_tries_matched_it(conn):
    # source: docs/specs/login-O.md "Second factors" -- emailed codes are single use
    db.insert_code(conn, "sign_in", "hash", 600)
    first, second = db.spend_code_try(conn, "sign_in", 5), db.spend_code_try(conn, "sign_in", 5)
    assert first["id"] == second["id"]
    assert db.use_code(conn, first["id"]) is True
    assert db.use_code(conn, second["id"]) is False
