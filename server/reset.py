"""The reset command: Finn's last resort ("contacting support"), run on fe-pro.

    docker compose -f /srv/stacks/switchyard/repo/deploy/docker-compose.yml \
        exec switchyard python -m server.reset

Invariants: run only as a command, never imported by the app, and never reached
through the web or by an agent (`stackctl` must never gain an `exec` verb for
this stack: that would put the reset in an agent's reach). It removes the
password, the authenticator, every passkey and recovery code, turns emailed
codes on, ends every sign-in, keeps machine tokens, mails the security email,
and prints a 15-minute single-use link that sets a new password.
"""

import sys
from contextlib import closing

from server import account, auth, db, mail
from server.app import Config

LINK_SECONDS = 15 * 60


def run(cfg, mailer, out=print):
    """Returns the exit status."""
    cfg.check()
    with closing(db.connect(cfg.db_path)) as conn:
        if db.get_account(conn) is None:
            out("There is no account. Nothing was changed.")
            return 0
        token = auth.new_token()
        db.reset_account(conn, auth.digest(token), LINK_SECONDS)
        sent = account.notify(conn, mailer, "The reset command was run")
    out("The account is reset: password, authenticator app, passkeys and recovery codes "
        "removed, every sign-in ended. Machine tokens were kept.")
    out(f"Set a new password within {LINK_SECONDS // 60} minutes (the link works once):")
    out(f"{cfg.origin}/reset/{token}")
    if not sent:
        out("Couldn't send the security email.")
    return 0


def main():
    cfg = Config.from_env()
    return run(cfg, mail.make_mailer(cfg))


if __name__ == "__main__":
    sys.exit(main())
