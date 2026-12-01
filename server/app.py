"""The Switchyard server: routes, startup, and the auth gate wired in.

Invariants: the gate is one middleware over the whole app, so a route added
later is gated without anyone remembering to (a route dependency would not run
for an unmatched path, and an unauthenticated caller would learn which paths
exist). Nothing here runs SQL (db.py) or decides who someone is (auth.py).
Step B writes nothing through the API.
"""

import logging
import os
from contextlib import asynccontextmanager, closing
from dataclasses import dataclass
from urllib.parse import parse_qs

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse
from starlette.exceptions import HTTPException

from server import auth, db

log = logging.getLogger("uvicorn.error")


@dataclass(frozen=True)
class Config:
    db_path: str
    #: Dev mode when set; production mode (no sign-in at all) when None.
    dev_login_file: str | None

    @classmethod
    def from_env(cls):
        db_path = os.environ.get("SWITCHYARD_DB")
        if not db_path:
            raise RuntimeError("SWITCHYARD_DB is not set")
        return cls(db_path, os.environ.get("SWITCHYARD_DEV_LOGIN_FILE") or None)


def _unauthenticated():
    return JSONResponse({"error": "unauthenticated"}, status_code=401)


def _not_found():
    return JSONResponse({"error": "not found"}, status_code=404)


def create_app(config=None):
    @asynccontextmanager
    async def lifespan(app):
        cfg = config or Config.from_env()
        secret = auth.load_or_create_secret(cfg.dev_login_file) if cfg.dev_login_file else None
        db.migrate(cfg.db_path)
        app.state.db_path = cfg.db_path
        # Set last: until startup has finished the gate has no auth config and
        # refuses everything but /health.
        app.state.auth = auth.AuthConfig(secret)
        log.info("switchyard: %s mode, database %s",
                 "dev" if secret else "production", cfg.db_path)
        yield

    # No API docs page (Finn): the API is documented in the specs.
    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)

    # Every error body is {"error": ...}, the shape the gate and the routes use,
    # not FastAPI's {"detail": ...}: an unknown path, a wrong method, a bad id.
    @app.exception_handler(HTTPException)
    async def http_error(request, exc):
        return JSONResponse({"error": str(exc.detail).lower()},
                            status_code=exc.status_code, headers=exc.headers)

    @app.exception_handler(RequestValidationError)
    async def invalid_request(request, exc):
        return JSONResponse({"error": "invalid request"}, status_code=422)

    @app.middleware("http")
    async def gate(request: Request, call_next):
        config_ = getattr(request.app.state, "auth", None)
        if config_ is None:
            # Not started: fail closed, except the route that does no work.
            config_ = auth.AuthConfig(None)
        path = request.url.path
        if auth.is_allowed_without_principal(config_, path):
            return await call_next(request)
        principal = auth.resolve_principal(config_, request.headers, request.cookies)
        if principal is None:
            return _unauthenticated()
        request.state.principal = principal
        return await call_next(request)

    @app.get("/health")
    def health():
        # Does no work: never opens the database, makes no outbound request.
        return {"ok": True}

    @app.get("/dev-login")
    def dev_login_page(request: Request):
        signed_in = auth.resolve_principal(
            request.app.state.auth, request.headers, request.cookies) is not None
        return HTMLResponse(auth.page(signed_in))

    @app.post("/dev-login")
    async def dev_login(request: Request):
        body = await request.body()
        if len(body) > 4096:
            return HTMLResponse(auth.page(False, "Wrong secret."), status_code=401)
        form = parse_qs(body.decode("utf-8", errors="replace"))
        cookie_flags = dict(httponly=True, samesite="strict", path="/", secure=False)
        if form.get("action") == ["signout"]:
            response = HTMLResponse(auth.page(False))
            response.set_cookie(auth.COOKIE_NAME, "", max_age=0, **cookie_flags)
            return response
        secret = form.get("secret", [""])[0]
        if not secret or not auth.secret_matches(request.app.state.auth, secret):
            return HTMLResponse(auth.page(False, "Wrong secret."), status_code=401)
        response = HTMLResponse(auth.page(True))
        # Not Secure: the dev server is plain HTTP on the tailnet.
        response.set_cookie(
            auth.COOKIE_NAME, auth.cookie_value(request.app.state.auth.dev_secret),
            max_age=auth.COOKIE_MAX_AGE, **cookie_flags)
        return response

    @app.get("/api/whoami")
    def whoami(request: Request):
        return {"kind": request.state.principal.kind}

    @app.get("/api/projects")
    def projects(request: Request):
        with closing(db.connect(request.app.state.db_path)) as conn:
            return {"projects": db.list_projects(conn)}

    @app.get("/api/projects/{project_id}")
    def project(request: Request, project_id: int):
        with closing(db.connect(request.app.state.db_path)) as conn:
            found = db.get_project(conn, project_id)
        return found if found is not None else _not_found()

    @app.get("/api/sessions/{session_id}")
    def session(request: Request, session_id: int):
        with closing(db.connect(request.app.state.db_path)) as conn:
            found = db.get_session(conn, session_id)
        return found if found is not None else _not_found()

    return app


# The entry point (`uvicorn server.app:app`). Configuration is read from the
# environment at startup, not at import, so importing this module is harmless.
app = create_app()
