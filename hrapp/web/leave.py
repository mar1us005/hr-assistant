"""Concedii: cererea, decizia șefului, retragerea și calendarul echipei."""
from __future__ import annotations

import calendar
from datetime import date, timedelta

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse

from .. import services
from ..config import settings
from .core import back, conn, need, page, viewer

router = APIRouter()
MONTHS = ["ianuarie", "februarie", "martie", "aprilie", "mai", "iunie", "iulie", "august", "septembrie", "octombrie", "noiembrie",
          "decembrie"]


def _default_start() -> date:
    day = services.today() + timedelta(days=settings().leave_notice_days + 7)
    return day + timedelta(days=(7 - day.weekday()) % 7)


@router.get("/concedii", response_class=HTMLResponse)
def leaves(request: Request, nou: int | None = None):
    v, c = viewer(request), conn(request)
    base = "SELECT l.*, e.name, e.department, e.position FROM leaves l JOIN employees e ON e.id = l.employee_id "
    mine = c.execute(base + "WHERE l.employee_id = ? ORDER BY l.start DESC", (v["person"]["id"],)).fetchall()
    today = services.today().isoformat()
    if v["role"] == "director":
        pending = c.execute(base + "WHERE l.status = 'la șef' ORDER BY l.start").fetchall()
        recent = c.execute(base + "WHERE l.end >= ? ORDER BY l.id DESC LIMIT 20", (today,)).fetchall()
    elif v["role"] == "sef":
        pending = c.execute(base + "WHERE l.status = 'la șef' AND e.manager_id = ? ORDER BY l.start", (v["person"]["id"],)).fetchall()
        recent = c.execute(base + "WHERE e.department = ? AND l.end >= ? ORDER BY l.id DESC LIMIT 20",
                           (v["person"]["department"], today)).fetchall()
    else:
        pending, recent = [], []
    year = services.today().year
    people = c.execute("SELECT id, name FROM employees WHERE status IN ('activ', 'pleacă', 'nou') ORDER BY name").fetchall()
    start = _default_start()
    return page(request, "leaves.html", mine=mine, pending=pending, recent=recent, people=people, s=settings(), new_id=nou,
                balances=[services.balance(c, v["person"]["id"], y) for y in (year, year + 1)],
                default_start=start, default_end=start + timedelta(days=4))


@router.post("/concedii")
def request_leave(request: Request, kind: str = Form(...), start: str = Form(...), end: str = Form(...), note: str = Form(""),
                  employee_id: int | None = Form(None)):
    v = viewer(request)
    target = employee_id if (v["role"] == "director" and employee_id) else v["person"]["id"]
    try:
        leave_id = services.request_leave(conn(request), target, kind, date.fromisoformat(start), date.fromisoformat(end), note)
    except ValueError as error:
        return back("/concedii", error=str(error))
    status = conn(request).execute("SELECT status FROM leaves WHERE id = ?", (leave_id,)).fetchone()["status"]
    message = ("Concediul a fost aprobat automat. Ordinul e generat." if status == "aprobat automat"
               else "Cererea a ajuns la șef, cu motivul pentru care trebuie să decidă el.")
    return back(f"/concedii?nou={leave_id}", message)


@router.post("/concedii/{leave_id}/decizie")
def leave_decision(request: Request, leave_id: int, approve: int = Form(...), comment: str = Form("")):
    v, c = need(request, "director", "sef", error="Decizia o ia șeful."), conn(request)
    row = c.execute("SELECT e.manager_id FROM leaves l JOIN employees e ON e.id = l.employee_id WHERE l.id = ?", (leave_id,)).fetchone()
    if row is None or (v["role"] == "sef" and row["manager_id"] != v["person"]["id"]):
        return back("/concedii", error="Cererea nu e din echipa ta.")
    try:
        services.decide(c, leave_id, bool(approve), v["name"], comment.strip())
    except ValueError as error:
        return back("/concedii", error=str(error))
    return back("/concedii", "Decizia e salvată, angajatul a fost anunțat." + (" Ordinul e generat." if approve else ""))


@router.post("/concedii/{leave_id}/retrage")
def withdraw(request: Request, leave_id: int):
    try:
        services.cancel_leave(conn(request), leave_id, viewer(request)["person"]["id"])
    except ValueError as error:
        return back("/concedii", error=str(error))
    return back("/concedii", "Cererea e retrasă; șeful a fost anunțat.")


@router.get("/calendar", response_class=HTMLResponse)
def team_calendar(request: Request, luna: str | None = None):
    v, c = viewer(request), conn(request)
    try:
        first = date.fromisoformat((luna or services.today().strftime("%Y-%m")) + "-01")
    except ValueError:
        first = services.today().replace(day=1)
    last = first.replace(day=calendar.monthrange(first.year, first.month)[1])
    query = ("SELECT l.*, e.name, e.department FROM leaves l JOIN employees e ON e.id = l.employee_id "
             "WHERE l.status IN ('aprobat', 'aprobat automat', 'la șef') AND l.start <= ? AND l.end >= ?")
    params: list = [last.isoformat(), first.isoformat()]
    if v["role"] != "director":
        query += " AND e.department = ?"
        params.append(v["person"]["department"])
    days = [first + timedelta(days=i) for i in range(last.day)]
    people: dict = {}
    for r in c.execute(query + " ORDER BY e.department, e.name", params).fetchall():
        span = people.setdefault((r["department"], r["name"]), {})
        s, e = date.fromisoformat(r["start"]), date.fromisoformat(r["end"])
        for d in days:
            if s <= d <= e:
                span[d] = r["status"]
    interviews = []
    if v["role"] in ("director", "sef"):
        interviews = c.execute("SELECT c.name, c.interview_at, c.interview_place, j.title, c.job_id, c.id FROM candidates c "
                               "JOIN jobs j ON j.id = c.job_id WHERE c.status = 'invitat' AND substr(c.interview_at, 1, 7) = ? "
                               + ("AND j.manager_id = ? " if v["role"] == "sef" else "") + "ORDER BY c.interview_at",
                               [first.strftime("%Y-%m")] + ([v["person"]["id"]] if v["role"] == "sef" else [])).fetchall()
    return page(request, "calendar.html", days=days, people=people, holidays=settings().holidays, interviews=interviews,
                month=MONTHS[first.month - 1], year=first.year,
                prev_month=(first - timedelta(days=1)).strftime("%Y-%m"), next_month=(last + timedelta(days=1)).strftime("%Y-%m"))
