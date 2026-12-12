"""Ce folosesc toate paginile: șabloanele, traducerea, cine e logat, redirecționările și verificarea drepturilor."""
from __future__ import annotations

import time
from pathlib import Path
from urllib.parse import quote

from fastapi import Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

from .. import ai, db, rules, services
from ..config import settings
from ..documents import fmt_date, money
from ..i18n import translate

HERE = Path(__file__).resolve().parent.parent
templates = Jinja2Templates(directory=HERE / "templates")
templates.env.filters["data"] = lambda v: fmt_date(v) if v else "—"
templates.env.filters["lei"] = money
templates.env.filters["json"] = db.loads
templates.env.globals.update(LEAVE_KINDS=rules.LEAVE_KINDS, EXIT_REASONS=rules.EXIT_REASONS, EXIT_CATEGORIES=rules.EXIT_CATEGORIES,
                             mask=rules.mask_idnp)

_last_run = 0.0


class Redirect(Exception):  # noqa: N818 - nu e o eroare, ci un salt la altă pagină
    def __init__(self, url: str):
        self.url = url


def conn(request: Request):
    return request.state.conn


def viewer(request: Request) -> dict:
    return request.state.viewer


def lang(request: Request) -> str:
    v = getattr(request.state, "viewer", None)
    return (v or {}).get("lang") or request.cookies.get("limba", "ro")


def back(url: str, message: str | None = None, error: str | None = None) -> RedirectResponse:
    sep = "&" if "?" in url else "?"
    if message:
        url += f"{sep}mesaj={quote(message)}"
    elif error:
        url += f"{sep}eroare={quote(error)}"
    return RedirectResponse(url, status_code=303)


def need(request: Request, *roles: str, error: str = "Nu ai acces la această pagină.") -> dict:
    v = viewer(request)
    if v["role"] not in roles:
        raise Redirect("/?" + "eroare=" + quote(translate(error, lang(request))) if v["role"] != "angajat"
                       else "/concedii?eroare=" + quote(translate(error, lang(request))))
    return v


def scheduled(c) -> None:
    """Treburile zilnice rulează cel mult o dată pe minut, la prima cerere."""
    global _last_run
    if time.time() - _last_run > 60:
        services.run_scheduled(c)
        _last_run = time.time()


def page(request: Request, template: str, **context) -> HTMLResponse:
    c, v = conn(request), viewer(request)
    language = lang(request)
    unread = c.execute("SELECT COUNT(*) FROM notifications WHERE employee_id = ? AND read = 0", (v["person"]["id"],)).fetchone()[0]
    pending = len(services.waiting_for_people(c, v)) if v["role"] != "angajat" else 0
    my_tasks = c.execute("SELECT COUNT(*) FROM tasks WHERE owner = 'om' AND done = 0 AND who = ?", (v["name"],)).fetchone()[0]

    def _(text: str, **values) -> str:
        out = translate(text, language)
        return out.format(**values) if values else out

    return templates.TemplateResponse(request, template, {
        "v": v, "_": _, "lang": language, "company": settings().company, "ai_status": ai.status(), "ai_on": ai.provider() is not None,
        "pending_count": pending, "unread": unread, "my_tasks": my_tasks, "today": services.today(), "path": request.url.path,
        "msg": request.query_params.get("mesaj"), "err": request.query_params.get("eroare"), **context})
