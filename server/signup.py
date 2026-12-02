"""Sign-up: the only place an account is created.

Invariants: serves nothing once an account exists (every handler answers 404,
and the gate has already stopped allowing the path), and creation is the
database's own one-row rule, so a stale pending sign-up with a valid code
creates nothing. Nothing in the normal sign-in path carries sign-up logic.
"""

from contextlib import closing

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse

from server import account, auth, db, forms, pages

router = APIRouter(prefix="/signup")


def _gone():
    return JSONResponse({"error": "not found"}, status_code=404)


@router.get("")
def signup_page(request: Request):
    with closing(db.connect(request.app.state.db_path)) as conn:
        if db.account_exists(conn):
            return _gone()
    return HTMLResponse(pages.signup_page())


@router.post("")
async def signup(request: Request):
    form = await forms.read_form(request)
    email = account.clean_email(form.get("email"))
    password, again = form.get("password", ""), form.get("again", "")
    problem = None
    if email is None:
        problem = "Enter a valid email address."
    elif account.password_problem(password):
        problem = account.password_problem(password)
    elif password != again:
        problem = "The passwords don't match."
    if problem:
        return HTMLResponse(pages.signup_page(problem, form.get("email", "")), status_code=400)
    password_hash = account.hash_password(password)
    with closing(db.connect(request.app.state.db_path)) as conn:
        if db.account_exists(conn):
            return _gone()
        db.set_pending_signup(conn, email, password_hash, account.CODE_SECONDS)
        sent = account.send_code(conn, request.app.state.mailer, "sign_up", email)
    if sent != "sent":
        return HTMLResponse(pages.signup_page(pages.NOTICES[sent], email), status_code=503)
    return HTMLResponse(pages.signup_code_page())


@router.post("/confirm")
async def confirm(request: Request):
    form = await forms.read_form(request)
    with closing(db.connect(request.app.state.db_path)) as conn:
        if db.account_exists(conn):
            return _gone()
        pending = db.get_pending_signup(conn)
        if pending is None:
            return HTMLResponse(pages.signup_page("That sign-up expired. Start again."),
                                status_code=400)
        if not account.check_code(conn, "sign_up", form.get("code", "")):
            return HTMLResponse(pages.signup_code_page("Wrong or expired code."), status_code=400)
        if not db.create_account(conn, pending["email"], pending["password_hash"]):
            return _gone()
        db.delete_pending_signup(conn)
        raw = account.start_sign_in(conn, request.headers.get("user-agent"))
    response = RedirectResponse("/account", status_code=303)
    auth.set_session_cookie(response, request.app.state.auth, raw)
    return response
