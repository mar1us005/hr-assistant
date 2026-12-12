"""Aplicația web: o conexiune la baza de date pe fiecare cerere, autentificare, rutele pe procese."""
from __future__ import annotations

import os
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles

from .. import auth, db, seed, telegram_bot
from ..config import ROOT, settings
from .core import HERE, Redirect, scheduled

PUBLIC = ("/login", "/static", "/health", "/limba")


def create_app(db_path: str | None = None) -> FastAPI:
    db_path = db_path or os.environ.get("HR_DB", str(ROOT / "hr.db"))
    setup = db.connect(db_path)
    seed.seed(setup)
    setup.close()
    backups = Path(db_path).resolve().parent / "backups"
    db.backup(db_path, backups, settings().keep_backups_days)

    app = FastAPI(title="Asistent HR", docs_url=None, redoc_url=None, openapi_url=None)
    app.state.db_path, app.state.backups = db_path, backups
    app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")

    @app.middleware("http")
    async def per_request(request: Request, call_next):
        c = db.connect(db_path)
        request.state.conn = c
        try:
            request.state.viewer = auth.viewer(c, request.cookies.get(auth.SESSION_COOKIE))
            path = request.url.path
            if not path.startswith(PUBLIC):
                if request.state.viewer is None:
                    return RedirectResponse("/login" + (f"?next={path}" if path != "/" else ""), status_code=303)
                if request.state.viewer["must_change"] and not path.startswith(("/cont", "/logout")):
                    return RedirectResponse("/cont?prima=1", status_code=303)
                scheduled(c)
            response = await call_next(request)
            response.headers.setdefault("x-content-type-options", "nosniff")
            response.headers.setdefault("x-frame-options", "DENY")
            response.headers.setdefault("referrer-policy", "same-origin")
            return response
        finally:
            c.close()

    @app.exception_handler(Redirect)
    async def redirect(_: Request, exc: Redirect):
        return RedirectResponse(exc.url, status_code=303)

    from . import account, admin, documents, hiring, home, leave, people
    for module in (account, home, hiring, people, leave, documents, admin):
        app.include_router(module.router)

    @app.get("/health")
    def health():
        from .. import ai
        return {"status": "ok", "ai": ai.status()}

    @app.on_event("startup")
    def start_bot() -> None:
        telegram_bot.start(db_path)

    return app
