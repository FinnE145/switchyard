"""The HTML pages. Server-rendered, one stylesheet, and no script but
passkey.js on the pages that need it (login-O spec, "Pages").

Invariants: never decides who someone is (the caller has, and passes data in),
and every value that came from a person or the database goes through `esc`.
Copy is terse and plain; an error or status always carries a word, never colour alone.
"""

from html import escape
from urllib.parse import quote

#: What `?msg=` may name on /account and /login. A fixed table, so a link can
#: only ever select one of these sentences, never put text on the page.
MESSAGES = {
    "password": "Password changed.",
    "totp": "Authenticator app set up.",
    "totp_removed": "Authenticator app removed.",
    "emailed_on": "Emailed codes are on.",
    "emailed_off": "Emailed codes are off.",
    "passkey": "Passkey added.",
    "passkey_removed": "Passkey removed.",
    "recovery": "New recovery codes made.",
    "token_revoked": "Token revoked.",
    "signed_out": "Signed out.",
    "reset": "Password set. Sign in.",
}
NOTICES = {
    "sent": "Code sent.",
    "failed": "Couldn't send the email.",
    "capped": "Too many codes sent. Try again later.",
}


def esc(value):
    return escape(str(value), quote=True)


def when(stamp):
    """"2026-12-02T21:05:00Z" as "2026-12-02 21:05 UTC"; "never" for nothing."""
    return "never" if not stamp else stamp[:16].replace("T", " ") + " UTC"


def layout(title, body, passkeys=False):
    script = '<script src="/static/passkey.js" defer></script>' if passkeys else ""
    return (
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        f'<title>{esc(title)}</title><link rel="stylesheet" href="/static/style.css">{script}'
        f'</head><body><main><h1>{esc(title)}</h1>{body}</main></body></html>')


def error(text):
    return f'<p class="note error"><strong>Error:</strong> {esc(text)}</p>' if text else ""


def note(text):
    return f'<p class="note">{esc(text)}</p>' if text else ""


def _next(value):
    return f'<input type="hidden" name="next" value="{esc(value)}">' if value else ""


def _field(label, name, kind="text", value="", extra=""):
    return (f'<label>{esc(label)}<input type="{kind}" name="{esc(name)}" '
            f'value="{esc(value)}" {extra}></label>')


def _form(inner, action=""):
    action_attr = f' action="{esc(action)}"' if action else ""
    return f'<form method="post"{action_attr}>{inner}</form>'


def _button(label, name="", value="", cls=""):
    attrs = (f' name="{esc(name)}" value="{esc(value)}"' if name else "") + \
            (f' class="{cls}"' if cls else "")
    return f"<button{attrs}>{esc(label)}</button>"


def passkey_button(label, kind, next_=""):
    return (f'<button type="button" data-passkey="{kind}" data-next="{esc(next_)}">'
            f'{esc(label)}</button><p class="note error" data-passkey-error hidden></p>')


# -- signing in -------------------------------------------------------------

def login_page(next_, message="", problem="", passkey=False, signup=False):
    body = note(message) + error(problem) + _form(
        _next(next_) + _field("Email", "email", "email", extra='autocomplete="username" required')
        + _field("Password", "password", "password",
                 extra='autocomplete="current-password" required')
        + _button("Sign in"))
    if passkey:
        body += passkey_button("Sign in with a passkey", "login", next_)
    body += '<p><a href="/forgot">Forgot password</a></p>'
    if signup:
        body += '<p><a href="/signup">Sign up</a></p>'
    return layout("Sign in", body, passkeys=passkey)


def second_factor_page(next_, totp, emailed, problem="", notice="", recovery=False):
    parts = [error(problem), note(NOTICES.get(notice, ""))]
    if recovery:
        parts.append(_form(_next(next_) + '<input type="hidden" name="kind" value="recovery">'
                           + _field("Recovery code", "code", extra='autocomplete="off" required')
                           + _button("Sign in")))
    else:
        if totp:
            parts.append(_form(_next(next_) + '<input type="hidden" name="kind" value="totp">'
                               + _field("Authenticator code", "code", extra=(
                                   'inputmode="numeric" autocomplete="one-time-code" required'))
                               + _button("Sign in")))
        if emailed:
            parts.append(_form(_next(next_) + '<input type="hidden" name="kind" value="email">'
                               + _field("Emailed code", "code", extra=(
                                   'inputmode="numeric" autocomplete="one-time-code" required'))
                               + _button("Sign in")))
            if totp:
                parts.append(_form(_next(next_) + _button("Email me a code"),
                                   "/login/email"))
            else:
                parts.append(_form(_next(next_) + _button("Send a new code"), "/login/email"))
        parts.append(f'<p><a href="/login/second?recovery=1&amp;next={esc(quote(next_, safe="/"))}">'
                     "Use a recovery code</a></p>")
    return layout("Second step", "".join(parts))


def signup_page(problem="", email=""):
    return layout("Sign up", error(problem) + _form(
        _field("Email", "email", "email", email, 'autocomplete="username" required')
        + _field("Password", "password", "password",
                 extra='autocomplete="new-password" required minlength="12"')
        + _field("Password again", "again", "password",
                 extra='autocomplete="new-password" required')
        + _button("Sign up")))


def signup_code_page(problem=""):
    return layout("Sign up", error(problem) + note("Enter the code we emailed.") + _form(
        _field("Code", "code", extra='inputmode="numeric" autocomplete="one-time-code" required')
        + _button("Confirm"), "/signup/confirm"))


def forgot_page(sent=False, problem=""):
    if sent:
        return layout("Forgot password", note(
            "If that is the account's address, a link is on its way. It lasts 30 minutes."))
    return layout("Forgot password", error(problem) + _form(
        _field("Email", "email", "email", extra="required") + _button("Send link")))


def reset_page(valid, problem=""):
    if not valid:
        return layout("Set password", error("This link is not valid."))
    return layout("Set password", error(problem) + _form(
        _field("New password", "password", "password",
               extra='autocomplete="new-password" required minlength="12"')
        + _field("New password again", "again", "password",
                 extra='autocomplete="new-password" required')
        + _button("Set password")))


def fresh_page(next_, totp, emailed, passkey, problem="", notice=""):
    parts = [error(problem), note(NOTICES.get(notice, ""))]
    if totp:
        parts.append(_form(_next(next_) + '<input type="hidden" name="kind" value="totp">'
                           + _field("Authenticator code", "code", extra=(
                               'inputmode="numeric" autocomplete="one-time-code" required'))
                           + _button("Confirm")))
    if emailed:
        parts.append(_form(_next(next_) + '<input type="hidden" name="kind" value="email">'
                           + _field("Emailed code", "code", extra=(
                               'inputmode="numeric" autocomplete="one-time-code" required'))
                           + _button("Confirm")))
        parts.append(_form(_next(next_) + _button("Email me a code"), "/account/fresh/email"))
    if passkey:
        parts.append(passkey_button("Use a passkey", "fresh", next_))
    return layout("Confirm it is you", "".join(parts), passkeys=passkey)


# -- the account ------------------------------------------------------------

def account_page(email, totp, emailed, passkeys, passkey_enabled, recovery_left, sign_ins,
                 message="", problem=""):
    """`passkeys` and `sign_ins` are lists of dicts the route has shaped (the
    sign-ins carry a `label`, and `this` for the current one)."""
    out = [note(message), error(problem), f"<p>{esc(email)}</p>", '<nav><a href="/account/tokens">Machine tokens</a></nav>']
    out.append('<section><h2>Password</h2><p><a href="/account/password">Change password</a></p></section>')

    two = [f"<p>Authenticator app: {'on' if totp else 'off'}</p>"]
    if totp:
        two.append(_form(_button("Remove authenticator app"), "/account/totp/remove"))
    else:
        two.append('<p><a href="/account/totp">Set up authenticator app</a></p>')
    two.append(f"<p>Emailed codes: {'on' if emailed else 'off'}</p>")
    if emailed and totp:
        two.append(_form(_button("Turn emailed codes off"), "/account/emailed-codes/off"))
    elif not emailed:
        two.append(_form(_button("Turn emailed codes on"), "/account/emailed-codes/on"))
    out.append("<section><h2>Two-factor</h2>" + "".join(two) + "</section>")

    if passkey_enabled:
        rows = "".join(
            f"<tr><td>{esc(p['name'])}</td><td>{when(p['created_at'])}</td>"
            f"<td>{when(p['last_used_at'])}</td><td>"
            + _form(_button("Remove"), f"/account/passkeys/{int(p['id'])}/remove")
            + "</td></tr>" for p in passkeys)
        table = ("<table><tr><th>Name</th><th>Created</th><th>Last used</th><th></th></tr>"
                 f"{rows}</table>") if passkeys else "<p>No passkeys.</p>"
        out.append(f'<section><h2>Passkeys</h2>{table}'
                   '<p><a href="/account/passkeys/add">Add a passkey</a></p></section>')

    out.append("<section><h2>Recovery codes</h2>"
               f"<p>{int(recovery_left)} left</p>"
               + _form(_button("Make new recovery codes"), "/account/recovery") + "</section>")

    rows = "".join(
        f"<tr><td>{esc(s['label'])}{' (this one)' if s['this'] else ''}</td>"
        f"<td>{when(s['created_at'])}</td><td>{when(s['last_used_at'])}</td><td>"
        + _form(_button("Sign out"), f"/account/sign-ins/{int(s['id'])}/revoke")
        + "</td></tr>" for s in sign_ins)
    out.append("<section><h2>Sign-ins</h2><table><tr><th>Device</th><th>Created</th>"
               f"<th>Last used</th><th></th></tr>{rows}</table>"
               + _form(_button("Sign out everywhere"), "/account/sign-ins/revoke-all")
               + "</section>")
    return layout("Account", "".join(out))


def password_page(problem=""):
    return layout("Change password", error(problem) + _form(
        _field("Current password", "current", "password",
               extra='autocomplete="current-password" required')
        + _field("New password", "password", "password",
                 extra='autocomplete="new-password" required minlength="12"')
        + _field("New password again", "again", "password",
                 extra='autocomplete="new-password" required')
        + _button("Change password")))


def totp_page(secret, svg, problem=""):
    return layout("Authenticator app", error(problem) + f'<div class="qr">{svg}</div>'
                  f"<p>Secret: <code>{esc(secret)}</code></p>" + _form(
                      _field("Code", "code", extra=(
                          'inputmode="numeric" autocomplete="one-time-code" required'))
                      + _button("Confirm")))


def recovery_page(codes, mail_failed=False):
    items = "".join(f"<li><code>{esc(code)}</code></li>" for code in codes)
    return layout("Recovery codes", error("Couldn't send the security email." if mail_failed else "")
                  + note("Each works once. They are not shown again.")
                  + f"<ol>{items}</ol>" + '<p><a href="/account">Done</a></p>')


def passkey_add_page(problem=""):
    return layout("Add a passkey", error(problem) + _field(
        "Name", "name", value="", extra='id="passkey-name" maxlength="60" placeholder="Phone"')
        + passkey_button("Add passkey", "register"), passkeys=True)


def tokens_page(tokens, projects, new_token=None, problem=""):
    """`tokens` are the live tokens (db shape); `projects` the ones to choose from."""
    names = {p["id"]: p["name"] for p in projects}
    out = [error(problem)]
    if new_token:
        out.append(note("Copy the token now. It is not shown again.")
                   + f"<p><code>{esc(new_token)}</code></p>")
    rows = "".join(
        f"<tr><td>{esc(t['name'])}</td>"
        f"<td>everything: {esc(t['level_everything'])}; "
        f"projects: {esc(t['level_projects'])}"
        + (f" ({esc(', '.join(str(names.get(i, i)) for i in t['project_ids']))})"
           if t["project_ids"] else "")
        + f"; own: {esc(t['level_own'])}</td>"
        f"<td>{when(t['created_at'])}</td><td>{when(t['expires_at']) if t['expires_at'] else 'never'}</td>"
        f"<td>{when(t['last_used_at'])}</td><td>"
        + _form(_button("Revoke"), f"/account/tokens/{int(t['id'])}/revoke") + "</td></tr>"
        for t in tokens)
    out.append(("<table><tr><th>Name</th><th>Permissions</th><th>Created</th><th>Expires</th>"
                f"<th>Last used</th><th></th></tr>{rows}</table>") if tokens else "<p>No tokens.</p>")

    def level(name, label):
        options = "".join(f'<option value="{v}">{v}</option>' for v in ("none", "read", "write"))
        return f'<label>{label}<select name="{name}">{options}</select></label>'

    choices = "".join(
        f'<label class="inline"><input type="checkbox" name="project" value="{int(p["id"])}"> '
        f"{esc(p['name'])}</label>" for p in projects)
    expiry = "".join(f'<option value="{v}">{label}</option>' for v, label in (
        ("never", "never"), ("30", "30 days"), ("90", "90 days"), ("365", "365 days")))
    out.append("<h2>New token</h2>" + _form(
        _field("Name", "name", extra='maxlength="100" required')
        + level("everything", "Everything") + level("projects", "Chosen projects")
        + (f"<fieldset><legend>Projects</legend>{choices}</fieldset>" if projects else "")
        + level("own", "Only what this token created")
        + f'<label>Expires<select name="expiry">{expiry}</select></label>'
        + _button("Make token")))
    return layout("Machine tokens", "".join(out))


def message_page(title, text):
    return layout(title, note(text))
