"""Panoul principal și „Sarcinile mele”."""
from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from .. import services
from .core import conn, page, viewer

router = APIRouter()


@router.get("/", response_class=HTMLResponse)
def dashboard(request: Request):
    v, c = viewer(request), conn(request)
    if v["role"] == "angajat":
        return RedirectResponse("/concedii", status_code=303)
    items = services.waiting_for_people(c, v)
    auto = c.execute("SELECT * FROM log WHERE actor = 'auto' ORDER BY id DESC LIMIT 12").fetchall()
    today = services.today().isoformat()
    stats = {
        "active": c.execute("SELECT COUNT(*) FROM employees WHERE status IN ('activ', 'nou', 'pleacă')").fetchone()[0],
        "candidates": c.execute("SELECT COUNT(*) FROM candidates WHERE status IN ('evaluat', 'invitat')").fetchone()[0],
        "away": c.execute("SELECT COUNT(*) FROM leaves WHERE status IN ('aprobat', 'aprobat automat') AND start <= ? AND end >= ?",
                          (today, today)).fetchone()[0],
        "auto_total": c.execute("SELECT COUNT(*) FROM log WHERE actor = 'auto'").fetchone()[0],
        "human_total": c.execute("SELECT COUNT(*) FROM log WHERE actor = 'om'").fetchone()[0],
        "docs": c.execute("SELECT COUNT(*) FROM documents").fetchone()[0],
    }
    return page(request, "dashboard.html", items=items, auto=auto, stats=stats)


@router.get("/sarcini", response_class=HTMLResponse)
def my_tasks(request: Request):
    v, c = viewer(request), conn(request)
    # Doar sarcinile date pe numele meu (sau departamentului meu, ex. Contabilitatea), oricare ar fi rolul.
    items = [i for i in services.waiting_for_people(c, {**v, "role": "personal"}) if i.get("task_id")]
    return page(request, "tasks.html", items=items)
