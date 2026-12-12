"""Angajați: lista, fișa, editarea, parola, plecările și discuția de plecare."""
from __future__ import annotations

from datetime import date, timedelta

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse

from .. import auth, db, rules, services
from ..config import settings
from .core import Redirect, back, conn, need, page, viewer

router = APIRouter()


def _can_see(v: dict, employee) -> bool:
    if v["role"] == "director" or v["person"]["id"] == employee["id"]:
        return True
    return v["role"] == "sef" and employee["department"] == v["person"]["department"]


def _employee(request: Request, employee_id: int):
    v, c = viewer(request), conn(request)
    e = c.execute("SELECT e.*, m.name AS manager FROM employees e LEFT JOIN employees m ON m.id = e.manager_id WHERE e.id = ?",
                  (employee_id,)).fetchone()
    if e is None or not _can_see(v, e):
        raise Redirect(f"/angajati/{v['person']['id']}?eroare=Nu+ai+acces+la+aceast%C4%83+fi%C8%99%C4%83.")
    return v, e


@router.get("/angajati", response_class=HTMLResponse)
def employees(request: Request, arata: str = "activi"):
    v, c = viewer(request), conn(request)
    if v["role"] == "angajat":
        raise Redirect(f"/angajati/{v['person']['id']}")
    query, params = "SELECT e.*, m.name AS manager FROM employees e LEFT JOIN employees m ON m.id = e.manager_id WHERE 1 = 1", []
    if v["role"] == "sef":
        query += " AND e.department = ?"
        params.append(v["person"]["department"])
    if arata != "toti":
        query += " AND e.status != 'plecat'"
    rows = c.execute(query + " ORDER BY e.department, e.name", params).fetchall()
    year = services.today().year
    balances = {r["id"]: services.balance(c, r["id"], year) for r in rows}
    return page(request, "employees.html", employees=rows, balances=balances, arata=arata)


@router.get("/angajati/{employee_id}", response_class=HTMLResponse)
def employee(request: Request, employee_id: int):
    v, e = _employee(request, employee_id)
    c = conn(request)
    tasks = c.execute("SELECT * FROM tasks WHERE employee_id = ? ORDER BY process DESC, done, owner DESC, due", (employee_id,)).fetchall()
    docs = c.execute("SELECT * FROM documents WHERE employee_id = ? ORDER BY id", (employee_id,)).fetchall()
    leaves = c.execute("SELECT * FROM leaves WHERE employee_id = ? ORDER BY start DESC", (employee_id,)).fetchall()
    year = services.today().year
    settlement = None
    if e["last_day"]:
        last = date.fromisoformat(e["last_day"])
        settlement = rules.exit_settlement(e["exit_reason"], date.fromisoformat(e["notified_on"]), last, e["salary"],
                                           date.fromisoformat(e["hire_date"]), services.used_days(c, e["id"], last.year))
    user = c.execute("SELECT username, telegram_chat_id FROM users WHERE employee_id = ?", (employee_id,)).fetchone()
    return page(request, "employee.html", e=e, tasks=tasks, docs=docs, leaves=leaves, bal=services.balance(c, employee_id, year),
                bal_next=services.balance(c, employee_id, year + 1), settlement=settlement, user=user,
                can_see_salary=v["role"] == "director" or v["person"]["id"] == employee_id)


@router.get("/angajati/{employee_id}/editeaza", response_class=HTMLResponse)
def edit_form(request: Request, employee_id: int):
    need(request, "director", error="Doar directoarea modifică fișele.")
    _, e = _employee(request, employee_id)
    managers = conn(request).execute("SELECT id, name, department FROM employees WHERE status IN ('activ', 'pleacă') AND id != ? "
                                     "ORDER BY name", (employee_id,)).fetchall()
    return page(request, "employee_edit.html", e=e, managers=managers)


@router.post("/angajati/{employee_id}/editeaza")
def edit(request: Request, employee_id: int, name: str = Form(...), email: str = Form(...), phone: str = Form(""),
         idnp: str = Form(""), position: str = Form(...), department: str = Form(...), manager_id: int = Form(0),
         salary: float = Form(...)):
    v = need(request, "director", error="Doar directoarea modifică fișele.")
    try:
        services.update_employee(conn(request), employee_id, v["name"], name=name, email=email, phone=phone, idnp=idnp,
                                 position=position, department=department, manager_id=manager_id or None, salary=salary)
    except ValueError as error:
        return back(f"/angajati/{employee_id}/editeaza", error=str(error))
    return back(f"/angajati/{employee_id}", "Fișa e actualizată.")


@router.post("/angajati/{employee_id}/parola")
def reset_password(request: Request, employee_id: int):
    v = need(request, "director", error="Doar directoarea resetează parolele.")
    _, e = _employee(request, employee_id)
    c = conn(request)
    if not c.execute("SELECT 1 FROM users WHERE employee_id = ?", (employee_id,)).fetchone():
        username, password = auth.create_user(c, employee_id)
    else:
        username = c.execute("SELECT username FROM users WHERE employee_id = ?", (employee_id,)).fetchone()["username"]
        password = auth.reset_password(c, employee_id)
    db.log(c, "om", "sistem", f"{v['name']} a resetat parola lui {e['name']}.", f"/angajati/{employee_id}")
    c.commit()
    return back(f"/angajati/{employee_id}", f"Utilizator: {username}. Parolă temporară: {password} (se schimbă la prima intrare).")


@router.post("/angajati/{employee_id}/discutie")
def exit_notes(request: Request, employee_id: int, category: str = Form(...), notes: str = Form("")):
    v = need(request, "director", "sef")
    _, e = _employee(request, employee_id)
    try:
        services.save_exit_notes(conn(request), employee_id, category, notes, v["name"])
    except ValueError as error:
        return back(f"/angajati/{employee_id}", error=str(error))
    return back(f"/angajati/{employee_id}", "Discuția de plecare e notată.")


@router.post("/sarcini/{task_id}/gata")
def task_done(request: Request, task_id: int, next_url: str = Form("/")):
    v, c = viewer(request), conn(request)
    t = c.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
    from ..notify import recipients
    allowed = t and (v["role"] == "director" or v["person"]["id"] in recipients(c, t["who"]))
    if not allowed:
        return back(next_url if next_url.startswith("/") else "/", error="Sarcina o bifează cel care o are în grijă.")
    try:
        services.complete_task(c, task_id, v["name"])
    except ValueError as error:
        return back(next_url, error=str(error))
    return back(next_url if next_url.startswith("/") else "/", "Sarcina e bifată.")


@router.get("/plecari", response_class=HTMLResponse)
def exits(request: Request, angajat: int | None = None):
    v, c = need(request, "director", "sef"), conn(request)
    where, params = "", []
    if v["role"] == "sef":
        where, params = " AND department = ?", [v["person"]["department"]]
    leaving = c.execute("SELECT * FROM employees WHERE status IN ('pleacă', 'plecat')" + where + " ORDER BY last_day DESC", params).fetchall()
    progress = {e["id"]: tuple(c.execute("SELECT COALESCE(SUM(done), 0), COUNT(*) FROM tasks WHERE employee_id = ? AND process = 'plecare'",
                                         (e["id"],)).fetchone()) for e in leaving}
    active = c.execute("SELECT id, name, position FROM employees WHERE status = 'activ' AND name != ?" + where + " ORDER BY name",
                       [settings().company["director"], *params]).fetchall()
    return page(request, "exits.html", leaving=leaving, progress=progress, active=active, preselect=angajat,
                default_last=services.today() + timedelta(days=settings().resignation_notice_days),
                notice=settings().resignation_notice_days)


@router.post("/plecari")
def register_exit(request: Request, employee_id: int = Form(...), reason: str = Form(...), notified: str = Form(...),
                  last_day: str = Form(...)):
    v = need(request, "director", "sef")
    _employee(request, employee_id)
    try:
        services.register_exit(conn(request), employee_id, reason, date.fromisoformat(notified), date.fromisoformat(last_day), v["name"])
    except ValueError as error:
        return back("/plecari", error=str(error))
    return back(f"/angajati/{employee_id}", "Plecarea e înregistrată. Documentele, calculul și sarcinile sunt gata.")
