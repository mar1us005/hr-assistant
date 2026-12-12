"""Interfața web. Pornire: python -m hrapp  (sau start.bat / docker compose up)."""
from __future__ import annotations

import calendar
import io
import os
from datetime import date, timedelta
from pathlib import Path
from urllib.parse import quote

from fastapi import FastAPI, File, Form, Request, UploadFile
from fastapi.responses import HTMLResponse, PlainTextResponse, RedirectResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from . import ai, db, rules, seed, services
from .config import ROOT, settings
from .documents import fmt_date, money, to_docx

HERE = Path(__file__).resolve().parent
DB_PATH = os.environ.get("HR_DB", str(ROOT / "hr.db"))

app = FastAPI(title="Asistent HR", docs_url=None, redoc_url=None)
app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")
templates = Jinja2Templates(directory=HERE / "templates")
templates.env.filters["data"] = lambda v: fmt_date(v) if v else "—"
templates.env.filters["lei"] = money
templates.env.filters["json"] = db.loads
templates.env.globals["LEAVE_KINDS"] = rules.LEAVE_KINDS
templates.env.globals["EXIT_REASONS"] = rules.EXIT_REASONS
templates.env.globals["mask"] = rules.mask_idnp

conn = db.connect(DB_PATH)
seed.seed(conn)
BACKUPS = Path(DB_PATH).resolve().parent / "backups"
db.backup(DB_PATH, BACKUPS, settings().keep_backups_days)


# ---- cine se uită: director, șef de departament sau angajat --------------------------------------------------------

def viewer(request: Request) -> dict:
    raw = request.cookies.get("rol", "director")
    role, _, pid = raw.partition(":")
    person = None
    if role in ("sef", "angajat") and pid.isdigit():
        person = conn.execute("SELECT * FROM employees WHERE id = ?", (int(pid),)).fetchone()
    if person is None:
        role = "director"
        person = conn.execute("SELECT * FROM employees WHERE name = ?", (settings().company["director"],)).fetchone()
    labels = {"director": "Directoare", "sef": "Șef de departament", "angajat": "Angajat"}
    return {"role": role, "person": person, "name": person["name"] if person else "Directoarea", "label": labels[role]}


def page(request: Request, template: str, **context) -> HTMLResponse:
    services.run_scheduled(conn)
    v = viewer(request)
    pending = services.waiting_for_people(conn)
    if v["role"] == "sef":
        pending = [p for p in pending if p["who"] in (v["name"], "Șeful de departament", "Directorul sau șeful")]
    elif v["role"] == "angajat":
        pending = []
    switch = {
        "sefi": conn.execute("SELECT id, name, department FROM employees WHERE id IN (SELECT DISTINCT manager_id FROM employees "
                             "WHERE manager_id IS NOT NULL) AND manager_id IS NOT NULL ORDER BY name").fetchall(),
        "angajati": conn.execute("SELECT id, name, department FROM employees WHERE status IN ('activ', 'pleacă') ORDER BY name").fetchall(),
    }
    return templates.TemplateResponse(request, template, {
        "v": v, "company": settings().company, "ai_status": ai.status(), "ai_on": ai.provider() is not None,
        "pending_count": len(pending), "switch": switch, "today": services.today(), "msg": request.query_params.get("mesaj"),
        "err": request.query_params.get("eroare"), "path": request.url.path, **context})


def back(url: str, message: str | None = None, error: str | None = None) -> RedirectResponse:
    sep = "&" if "?" in url else "?"
    if message:
        url += f"{sep}mesaj={quote(message)}"
    elif error:
        url += f"{sep}eroare={quote(error)}"
    return RedirectResponse(url, status_code=303)


def only(request: Request, *roles: str) -> dict | None:
    v = viewer(request)
    return v if v["role"] in roles else None


# ---- panou ---------------------------------------------------------------------------------------------------------

@app.get("/", response_class=HTMLResponse)
def dashboard(request: Request):
    v = viewer(request)
    if v["role"] == "angajat":
        return RedirectResponse("/concedii", status_code=303)
    items = services.waiting_for_people(conn)
    if v["role"] == "sef":
        items = [i for i in items if i["who"] in (v["name"], "Șeful de departament", "Directorul sau șeful")]
    auto = conn.execute("SELECT * FROM log WHERE actor = 'auto' ORDER BY id DESC LIMIT 12").fetchall()
    stats = {
        "active": conn.execute("SELECT COUNT(*) FROM employees WHERE status IN ('activ', 'nou', 'pleacă')").fetchone()[0],
        "candidates": conn.execute("SELECT COUNT(*) FROM candidates WHERE status IN ('evaluat', 'invitat')").fetchone()[0],
        "leaves": conn.execute("SELECT COUNT(*) FROM leaves WHERE status = 'la șef'").fetchone()[0],
        "away": conn.execute("SELECT COUNT(*) FROM leaves WHERE status IN ('aprobat', 'aprobat automat') AND start <= ? AND end >= ?",
                             (services.today().isoformat(), services.today().isoformat())).fetchone()[0],
        "auto_total": conn.execute("SELECT COUNT(*) FROM log WHERE actor = 'auto'").fetchone()[0],
        "human_total": conn.execute("SELECT COUNT(*) FROM log WHERE actor = 'om'").fetchone()[0],
        "docs": conn.execute("SELECT COUNT(*) FROM documents").fetchone()[0],
    }
    return page(request, "dashboard.html", items=items, auto=auto, stats=stats)


# ---- angajări ------------------------------------------------------------------------------------------------------

@app.get("/angajari", response_class=HTMLResponse)
def jobs(request: Request):
    rows = conn.execute(
        "SELECT j.*, e.name AS manager, (SELECT COUNT(*) FROM candidates c WHERE c.job_id = j.id) AS n, "
        "(SELECT MAX(score) FROM candidates c WHERE c.job_id = j.id) AS best FROM jobs j "
        "LEFT JOIN employees e ON e.id = j.manager_id ORDER BY j.status, j.id DESC").fetchall()
    managers = conn.execute("SELECT id, name, department FROM employees WHERE status = 'activ' ORDER BY name").fetchall()
    return page(request, "jobs.html", jobs=rows, managers=managers)


@app.post("/angajari")
def new_job(request: Request, title: str = Form(...), department: str = Form(...), manager_id: int = Form(...),
            salary: float = Form(...), requirements: str = Form(...)):
    if not only(request, "director"):
        return back("/angajari", error="Doar directoarea poate deschide un post nou.")
    cur = conn.execute("INSERT INTO jobs (title, department, manager_id, requirements, salary, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                       (title.strip(), department.strip(), manager_id, requirements.strip(), salary, db.now()))
    db.log(conn, "om", "angajare", f"{viewer(request)['name']} a deschis postul „{title.strip()}”.", f"/angajari/{cur.lastrowid}")
    conn.commit()
    return back(f"/angajari/{cur.lastrowid}", "Postul e deschis. Adaugă CV-urile candidaților.")


@app.get("/angajari/{job_id}", response_class=HTMLResponse)
def job(request: Request, job_id: int, c: int | None = None):
    j = conn.execute("SELECT j.*, e.name AS manager FROM jobs j LEFT JOIN employees e ON e.id = j.manager_id WHERE j.id = ?", (job_id,)).fetchone()
    if j is None:
        return back("/angajari", error="Postul nu există.")
    candidates = conn.execute("SELECT * FROM candidates WHERE job_id = ? ORDER BY CASE status WHEN 'angajat' THEN 0 WHEN 'respins' THEN 2 "
                              "ELSE 1 END, score DESC", (job_id,)).fetchall()
    selected = None
    if candidates:
        selected = next((x for x in candidates if x["id"] == c), None) or candidates[0]
    emails = []
    if selected:
        emails = conn.execute("SELECT * FROM documents WHERE candidate_id = ? ORDER BY id DESC", (selected["id"],)).fetchall()
    hired = conn.execute("SELECT id FROM employees WHERE candidate_id = ?", (selected["id"],)).fetchone() if selected else None
    return page(request, "job.html", job=j, candidates=candidates, selected=selected, requirements=services.requirements(j),
                emails=emails, hired=hired, s=settings(), default_start=services.today() + timedelta(days=14))


@app.post("/angajari/{job_id}/candidati")
async def add_candidate(request: Request, job_id: int, name: str = Form(...), email: str = Form(...), phone: str = Form(""),
                        cv_text: str = Form(""), cv_file: UploadFile | None = File(None)):
    if not only(request, "director", "sef"):
        return back(f"/angajari/{job_id}", error="Doar directoarea și șefii adaugă candidați.")
    text = cv_text.strip()
    if cv_file is not None and cv_file.filename:
        data = await cv_file.read()
        if cv_file.filename.lower().endswith(".pdf"):
            from pypdf import PdfReader
            text = "\n".join(page.extract_text() or "" for page in PdfReader(io.BytesIO(data)).pages)
        else:
            text = data.decode("utf-8", errors="ignore")
    if not text.strip():
        return back(f"/angajari/{job_id}", error="Lipește textul CV-ului sau încarcă un fișier PDF.")
    candidate_id = services.add_candidate(conn, job_id, name, email, phone, text)
    return back(f"/angajari/{job_id}?c={candidate_id}", "CV-ul a fost evaluat automat.")


@app.post("/candidati/{candidate_id}/{action}")
def candidate_action(request: Request, candidate_id: int, action: str, start: str = Form(""), salary: float = Form(0),
                     idnp: str = Form("")):
    v = only(request, "director", "sef")
    c = conn.execute("SELECT * FROM candidates WHERE id = ?", (candidate_id,)).fetchone()
    target = f"/angajari/{c['job_id']}?c={candidate_id}"
    if not v:
        return back(target, error="Decizia o iau directoarea sau șeful.")
    try:
        if action == "invita":
            services.invite(conn, candidate_id, v["name"])
            return back(target, f"Invitația a fost trimisă lui {c['name']}.")
        if action == "respinge":
            services.reject(conn, candidate_id, v["name"])
            return back(target, f"{c['name']} a primit un răspuns politicos de refuz.")
        if action == "angajeaza":
            employee_id = services.hire(conn, candidate_id, date.fromisoformat(start), salary, idnp.strip(), v["name"])
            return back(f"/angajati/{employee_id}", f"{c['name']} e angajat. Documentele și sarcinile pentru prima zi sunt gata.")
    except ValueError as error:
        return back(target, error=str(error))
    return back(target)


# ---- angajați ------------------------------------------------------------------------------------------------------

@app.get("/angajati", response_class=HTMLResponse)
def employees(request: Request):
    v = viewer(request)
    if v["role"] == "angajat":
        return RedirectResponse(f"/angajati/{v['person']['id']}", status_code=303)
    query = "SELECT e.*, m.name AS manager FROM employees e LEFT JOIN employees m ON m.id = e.manager_id"
    params: tuple = ()
    if v["role"] == "sef":
        query += " WHERE e.department = ?"
        params = (v["person"]["department"],)
    rows = conn.execute(query + " ORDER BY CASE e.status WHEN 'plecat' THEN 1 ELSE 0 END, e.department, e.name", params).fetchall()
    balances = {r["id"]: services.balance(conn, r["id"]) for r in rows}
    return page(request, "employees.html", employees=rows, balances=balances)


@app.get("/angajati/{employee_id}", response_class=HTMLResponse)
def employee(request: Request, employee_id: int):
    v = viewer(request)
    if v["role"] == "angajat" and v["person"]["id"] != employee_id:
        return back(f"/angajati/{v['person']['id']}", error="Un angajat își vede doar propria fișă.")
    e = conn.execute("SELECT e.*, m.name AS manager FROM employees e LEFT JOIN employees m ON m.id = e.manager_id WHERE e.id = ?",
                     (employee_id,)).fetchone()
    if e is None:
        return back("/angajati", error="Angajatul nu există.")
    tasks = conn.execute("SELECT * FROM tasks WHERE employee_id = ? ORDER BY process DESC, done, owner DESC, due", (employee_id,)).fetchall()
    docs = conn.execute("SELECT * FROM documents WHERE employee_id = ? ORDER BY id", (employee_id,)).fetchall()
    leaves = conn.execute("SELECT * FROM leaves WHERE employee_id = ? ORDER BY start DESC", (employee_id,)).fetchall()
    return page(request, "employee.html", e=e, tasks=tasks, docs=docs, leaves=leaves, bal=services.balance(conn, employee_id),
                bal_next=services.balance(conn, employee_id, services.today().year + 1),
                settlement=_settlement(e))


def _settlement(e):
    if not e["last_day"]:
        return None
    return rules.exit_settlement(e["exit_reason"], date.fromisoformat(e["notified_on"]), date.fromisoformat(e["last_day"]),
                                 e["salary"], date.fromisoformat(e["hire_date"]), services.used_days(conn, e["id"], date.fromisoformat(e["last_day"]).year))


@app.post("/sarcini/{task_id}/gata")
def task_done(request: Request, task_id: int, next_url: str = Form("/")):
    v = viewer(request)
    if v["role"] == "angajat":
        return back(next_url, error="Sarcinile le bifează cei responsabili.")
    services.complete_task(conn, task_id, v["name"])
    return back(next_url, "Sarcina e bifată.")


# ---- plecări -------------------------------------------------------------------------------------------------------

@app.get("/plecari", response_class=HTMLResponse)
def exits(request: Request):
    if not only(request, "director", "sef"):
        return back("/concedii", error="Plecările le gestionează directoarea și șefii.")
    leaving = conn.execute("SELECT * FROM employees WHERE status IN ('pleacă', 'plecat') ORDER BY last_day DESC").fetchall()
    progress = {}
    for e in leaving:
        total, done = conn.execute("SELECT COUNT(*), COALESCE(SUM(done), 0) FROM tasks WHERE employee_id = ? AND process = 'plecare'",
                                   (e["id"],)).fetchone()
        progress[e["id"]] = (done, total)
    active = conn.execute("SELECT id, name, position, department FROM employees WHERE status = 'activ' ORDER BY name").fetchall()
    return page(request, "exits.html", leaving=leaving, progress=progress, active=active,
                default_last=services.today() + timedelta(days=settings().resignation_notice_days),
                notice=settings().resignation_notice_days)


@app.post("/plecari")
def register_exit(request: Request, employee_id: int = Form(...), reason: str = Form(...), notified: str = Form(...),
                  last_day: str = Form(...)):
    v = only(request, "director", "sef")
    if not v:
        return back("/plecari", error="Plecările le înregistrează directoarea sau șeful.")
    try:
        services.register_exit(conn, employee_id, reason, date.fromisoformat(notified), date.fromisoformat(last_day), v["name"])
    except ValueError as error:
        return back("/plecari", error=str(error))
    return back(f"/angajati/{employee_id}", "Plecarea e înregistrată. Documentele, calculul și sarcinile sunt gata.")


# ---- concedii ------------------------------------------------------------------------------------------------------

@app.get("/concedii", response_class=HTMLResponse)
def leaves(request: Request):
    v = viewer(request)
    base = ("SELECT l.*, e.name, e.department, e.position FROM leaves l JOIN employees e ON e.id = l.employee_id ")
    mine = conn.execute(base + "WHERE l.employee_id = ? ORDER BY l.start DESC", (v["person"]["id"],)).fetchall()
    if v["role"] == "director":
        pending = conn.execute(base + "WHERE l.status = 'la șef' ORDER BY l.start").fetchall()
        recent = conn.execute(base + "WHERE l.end >= ? ORDER BY l.created_at DESC, l.id DESC LIMIT 15", (services.today().isoformat(),)).fetchall()
    elif v["role"] == "sef":
        pending = conn.execute(base + "WHERE l.status = 'la șef' AND e.manager_id = ? ORDER BY l.start", (v["person"]["id"],)).fetchall()
        recent = conn.execute(base + "WHERE e.department = ? AND l.end >= ? ORDER BY l.id DESC LIMIT 15",
                              (v["person"]["department"], services.today().isoformat())).fetchall()
    else:
        pending, recent = [], []
    people = conn.execute("SELECT id, name FROM employees WHERE status IN ('activ', 'pleacă') ORDER BY name").fetchall()
    year = services.today().year
    balances = [services.balance(conn, v["person"]["id"], y) for y in (year, year + 1)]
    return page(request, "leaves.html", mine=mine, pending=pending, recent=recent, balances=balances,
                people=people, s=settings(), default_start=_default_start(), default_end=_default_start() + timedelta(days=4))


def _default_start() -> date:
    day = services.today() + timedelta(days=settings().leave_notice_days + 7)
    return day + timedelta(days=(7 - day.weekday()) % 7)  # următoarea zi de luni


@app.post("/concedii")
def request_leave(request: Request, kind: str = Form(...), start: str = Form(...), end: str = Form(...), note: str = Form(""),
                  employee_id: int | None = Form(None)):
    v = viewer(request)
    target = employee_id if (v["role"] == "director" and employee_id) else v["person"]["id"]
    try:
        leave_id = services.request_leave(conn, target, kind, date.fromisoformat(start), date.fromisoformat(end), note)
    except ValueError as error:
        return back("/concedii", error=str(error))
    status = conn.execute("SELECT status FROM leaves WHERE id = ?", (leave_id,)).fetchone()["status"]
    message = ("Concediul a fost aprobat automat. Ordinul e generat." if status == "aprobat automat"
               else "Cererea a ajuns la șef, cu motivul pentru care trebuie să decidă el.")
    return back(f"/concedii?nou={leave_id}", message)


@app.post("/concedii/{leave_id}/decizie")
def leave_decision(request: Request, leave_id: int, approve: int = Form(...), comment: str = Form("")):
    v = only(request, "director", "sef")
    if not v:
        return back("/concedii", error="Decizia o ia șeful.")
    try:
        services.decide(conn, leave_id, bool(approve), v["name"], comment.strip())
    except ValueError as error:
        return back("/concedii", error=str(error))
    return back("/concedii", "Decizia e salvată, angajatul a fost anunțat." + (" Ordinul e generat." if approve else ""))


@app.get("/calendar", response_class=HTMLResponse)
def team_calendar(request: Request, luna: str | None = None):
    first = date.fromisoformat((luna or services.today().strftime("%Y-%m")) + "-01")
    days_in_month = calendar.monthrange(first.year, first.month)[1]
    last = first.replace(day=days_in_month)
    v = viewer(request)
    query = ("SELECT l.*, e.name, e.department FROM leaves l JOIN employees e ON e.id = l.employee_id "
             "WHERE l.status IN ('aprobat', 'aprobat automat', 'la șef') AND l.start <= ? AND l.end >= ?")
    params: list = [last.isoformat(), first.isoformat()]
    if v["role"] != "director":
        query += " AND e.department = ?"
        params.append(v["person"]["department"])
    rows = conn.execute(query + " ORDER BY e.department, e.name", params).fetchall()
    days = [first + timedelta(days=i) for i in range(days_in_month)]
    people: dict = {}
    for r in rows:
        key = (r["department"], r["name"])
        span = people.setdefault(key, {})
        s, e = date.fromisoformat(r["start"]), date.fromisoformat(r["end"])
        for d in days:
            if s <= d <= e:
                span[d] = r["status"]
    prev_month = (first - timedelta(days=1)).strftime("%Y-%m")
    next_month = (last + timedelta(days=1)).strftime("%Y-%m")
    months = ["ianuarie", "februarie", "martie", "aprilie", "mai", "iunie", "iulie", "august", "septembrie", "octombrie",
              "noiembrie", "decembrie"]
    return page(request, "calendar.html", days=days, people=people, holidays=settings().holidays,
                title=f"{months[first.month - 1].capitalize()} {first.year}", prev_month=prev_month, next_month=next_month)


# ---- documente, jurnal, setări -------------------------------------------------------------------------------------

@app.get("/documente", response_class=HTMLResponse)
def documents(request: Request, tip: str | None = None):
    v = viewer(request)
    query, params = "SELECT d.*, e.name FROM documents d LEFT JOIN employees e ON e.id = d.employee_id", []
    where = []
    if tip:
        where.append("d.kind = ?")
        params.append(tip)
    if v["role"] == "angajat":
        where.append("d.employee_id = ?")
        params.append(v["person"]["id"])
    if where:
        query += " WHERE " + " AND ".join(where)
    rows = conn.execute(query + " ORDER BY d.id DESC LIMIT 200", params).fetchall()
    return page(request, "documents.html", docs=rows, tip=tip)


@app.get("/documente/{doc_id}", response_class=HTMLResponse)
def document(request: Request, doc_id: int):
    d = conn.execute("SELECT d.*, e.name FROM documents d LEFT JOIN employees e ON e.id = d.employee_id WHERE d.id = ?", (doc_id,)).fetchone()
    v = viewer(request)
    if d is None or (v["role"] == "angajat" and d["employee_id"] != v["person"]["id"]):
        return back("/documente", error="Documentul nu există sau nu ai acces la el.")
    return page(request, "document.html", d=d)


@app.get("/documente/{doc_id}/word")
def document_word(request: Request, doc_id: int):
    d = conn.execute("SELECT * FROM documents WHERE id = ?", (doc_id,)).fetchone()
    v = viewer(request)
    if d is None or (v["role"] == "angajat" and d["employee_id"] != v["person"]["id"]):
        return PlainTextResponse("Nu ai acces la acest document.", status_code=403)
    data = to_docx(d["title"], d["body"])
    name = quote(f"{d['title']}.docx")
    return StreamingResponse(io.BytesIO(data), media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                             headers={"content-disposition": f"attachment; filename*=UTF-8''{name}"})


@app.get("/jurnal", response_class=HTMLResponse)
def journal(request: Request, cine: str | None = None):
    if not only(request, "director"):
        return back("/", error="Jurnalul complet îl vede directoarea.")
    query, params = "SELECT * FROM log", []
    if cine in ("auto", "om"):
        query += " WHERE actor = ?"
        params.append(cine)
    rows = conn.execute(query + " ORDER BY id DESC LIMIT 300", params).fetchall()
    return page(request, "journal.html", rows=rows, cine=cine)


@app.get("/setari", response_class=HTMLResponse)
def settings_page(request: Request):
    backups = sorted(BACKUPS.glob("hr-*.db"), reverse=True) if BACKUPS.exists() else []
    return page(request, "settings.html", s=settings(), backups=[b.name for b in backups[:5]], db_path=DB_PATH)


@app.post("/rol")
def switch_role(request: Request, rol: str = Form(...), next_url: str = Form("/")):
    response = RedirectResponse(next_url if next_url.startswith("/") else "/", status_code=303)
    response.set_cookie("rol", rol, httponly=True, samesite="lax", max_age=60 * 60 * 24 * 30)
    return response


@app.get("/health")
def health():
    return {"status": "ok", "ai": ai.status()}
