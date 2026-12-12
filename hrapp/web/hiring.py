"""Angajări: posturi, candidați, evaluarea CV-urilor, interviuri, angajarea."""
from __future__ import annotations

import io
import re
from datetime import date, datetime, timedelta
from pathlib import Path

from fastapi import APIRouter, File, Form, Request, UploadFile
from fastapi.responses import HTMLResponse

from .. import services
from ..config import settings
from .core import back, conn, need, page

router = APIRouter()
MAX_FILES = 20
EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
PHONE = re.compile(r"\+?\d[\d\s()-]{7,}\d")


def _visible_job(request: Request, job_id: int):
    v = need(request, "director", "sef")
    job = conn(request).execute("SELECT j.*, e.name AS manager FROM jobs j LEFT JOIN employees e ON e.id = j.manager_id WHERE j.id = ?",
                                (job_id,)).fetchone()
    if job is None or (v["role"] == "sef" and job["manager_id"] != v["person"]["id"]):
        from .core import Redirect
        raise Redirect("/angajari?eroare=Postul+nu+exist%C4%83+sau+nu+e+al+departamentului+t%C4%83u.")
    return v, job


def _managers(c):
    return c.execute("SELECT id, name, department FROM employees WHERE status IN ('activ', 'pleacă') ORDER BY name").fetchall()


@router.get("/angajari", response_class=HTMLResponse)
def jobs(request: Request):
    v, c = need(request, "director", "sef"), conn(request)
    query = ("SELECT j.*, e.name AS manager, (SELECT COUNT(*) FROM candidates c WHERE c.job_id = j.id) AS n, "
             "(SELECT MAX(score) FROM candidates c WHERE c.job_id = j.id AND c.status != 'respins') AS best FROM jobs j "
             "LEFT JOIN employees e ON e.id = j.manager_id")
    params: tuple = ()
    if v["role"] == "sef":
        query += " WHERE j.manager_id = ?"
        params = (v["person"]["id"],)
    rows = c.execute(query + " ORDER BY CASE j.status WHEN 'deschis' THEN 0 ELSE 1 END, j.id DESC", params).fetchall()
    return page(request, "jobs.html", jobs=rows, managers=_managers(c))


@router.post("/angajari")
def new_job(request: Request, title: str = Form(...), department: str = Form(...), manager_id: int = Form(...),
            salary: float = Form(...), requirements: str = Form(...)):
    v = need(request, "director", error="Doar directoarea poate deschide un post nou.")
    try:
        job_id = services.create_job(conn(request), v["name"], title, department, manager_id, salary, requirements)
    except ValueError as error:
        return back("/angajari", error=str(error))
    return back(f"/angajari/{job_id}", "Postul e deschis. Adaugă CV-urile candidaților.")


@router.get("/angajari/{job_id}", response_class=HTMLResponse)
def job(request: Request, job_id: int, c: int | None = None):
    _, j = _visible_job(request, job_id)
    cn = conn(request)
    candidates = cn.execute("SELECT * FROM candidates WHERE job_id = ? ORDER BY CASE status WHEN 'angajat' THEN 0 WHEN 'respins' THEN 2 "
                            "ELSE 1 END, score DESC", (job_id,)).fetchall()
    selected = next((x for x in candidates if x["id"] == c), None) or (candidates[0] if candidates else None)
    emails = cn.execute("SELECT * FROM documents WHERE candidate_id = ? ORDER BY id DESC", (selected["id"],)).fetchall() if selected else []
    hired = cn.execute("SELECT id FROM employees WHERE candidate_id = ?", (selected["id"],)).fetchone() if selected else None
    ad = cn.execute("SELECT * FROM documents WHERE job_id = ? AND kind = 'anunt' ORDER BY id DESC", (job_id,)).fetchone()
    start = services.today() + timedelta(days=14)
    interview = services.today() + timedelta(days=2)
    while interview.weekday() >= 5:
        interview += timedelta(days=1)
    return page(request, "job.html", job=j, candidates=candidates, selected=selected, requirements=services.requirements(j),
                emails=emails, hired=hired, ad=ad, s=settings(), default_start=start,
                default_interview=f"{interview.isoformat()}T10:00", company_place=f"sediul {settings().company['nume']}, {settings().company['oras']}")


@router.get("/angajari/{job_id}/editeaza", response_class=HTMLResponse)
def edit_job_form(request: Request, job_id: int):
    need(request, "director", error="Doar directoarea modifică posturile.")
    _, j = _visible_job(request, job_id)
    return page(request, "job_edit.html", job=j, managers=_managers(conn(request)))


@router.post("/angajari/{job_id}/editeaza")
def edit_job(request: Request, job_id: int, title: str = Form(...), department: str = Form(...), manager_id: int = Form(...),
             salary: float = Form(...), requirements: str = Form(...)):
    v = need(request, "director", error="Doar directoarea modifică posturile.")
    try:
        services.update_job(conn(request), job_id, v["name"], title, department, manager_id, salary, requirements)
    except ValueError as error:
        return back(f"/angajari/{job_id}/editeaza", error=str(error))
    return back(f"/angajari/{job_id}", "Postul e actualizat.")


@router.post("/angajari/{job_id}/inchide")
def close_job(request: Request, job_id: int):
    need(request, "director", error="Doar directoarea închide posturile.")
    v, _ = _visible_job(request, job_id)
    n = services.close_job(conn(request), job_id, v["name"])
    return back(f"/angajari/{job_id}", f"Postul e închis; {n} candidați au primit răspuns.")


@router.post("/angajari/{job_id}/redeschide")
def reopen_job(request: Request, job_id: int):
    need(request, "director", error="Doar directoarea redeschide posturile.")
    v, _ = _visible_job(request, job_id)
    services.reopen_job(conn(request), job_id, v["name"])
    return back(f"/angajari/{job_id}", "Postul e deschis din nou.")


@router.post("/angajari/{job_id}/anunt")
def job_ad(request: Request, job_id: int):
    _visible_job(request, job_id)
    services.write_job_ad(conn(request), job_id)
    return back(f"/angajari/{job_id}", "Anunțul e scris. Verifică-l și copiază-l pe rabota.md.")


def _text_of(filename: str, data: bytes) -> str:
    if filename.lower().endswith(".pdf"):
        from pypdf import PdfReader
        return "\n".join(p.extract_text() or "" for p in PdfReader(io.BytesIO(data)).pages)
    if filename.lower().endswith(".docx"):
        from docx import Document
        return "\n".join(p.text for p in Document(io.BytesIO(data)).paragraphs)
    return data.decode("utf-8", errors="ignore")


def _guess_name(text: str, filename: str) -> str:
    for line in text.splitlines():
        line = line.strip(" ,;·•-")
        words = line.split()
        if 2 <= len(words) <= 4 and all(w[:1].isupper() and w.replace("-", "").isalpha() for w in words):
            return line
    return Path(filename).stem.replace("_", " ").replace("-", " ").title()


@router.post("/angajari/{job_id}/candidati")
async def add_candidates(request: Request, job_id: int, name: str = Form(""), email: str = Form(""), phone: str = Form(""),
                         cv_text: str = Form(""), cv_files: list[UploadFile] = File(default=[])):
    _visible_job(request, job_id)
    c = conn(request)
    files = [f for f in cv_files if f.filename]
    if len(files) > MAX_FILES:
        return back(f"/angajari/{job_id}", error=f"Cel mult {MAX_FILES} fișiere deodată.")
    added, failed = [], []
    try:
        if cv_text.strip():
            if not name.strip() or not email.strip():
                return back(f"/angajari/{job_id}", error="Pentru CV-ul lipit, scrie numele și emailul.")
            added.append(services.add_candidate(c, job_id, name, email, phone, cv_text))
        for f in files:
            text = _text_of(f.filename, await f.read())
            if not text.strip():
                failed.append(f.filename)
                continue
            found_email = EMAIL.search(text)
            found_phone = PHONE.search(text)
            only_one = len(files) == 1 and not cv_text.strip()
            added.append(services.add_candidate(
                c, job_id, name.strip() if only_one and name.strip() else _guess_name(text, f.filename),
                email.strip() if only_one and email.strip() else (found_email.group(0) if found_email else "fara-email@necunoscut"),
                phone.strip() if only_one and phone.strip() else (found_phone.group(0) if found_phone else ""), text))
    except ValueError as error:
        return back(f"/angajari/{job_id}", error=str(error))
    if not added:
        return back(f"/angajari/{job_id}", error="Lipește textul CV-ului sau încarcă fișiere PDF sau Word." +
                    (f" Fișiere fără text (scanate?): {', '.join(failed)}." if failed else ""))
    message = "CV-ul a fost evaluat automat." if len(added) == 1 else f"{len(added)} CV-uri evaluate automat și puse în clasament."
    if failed:
        message += f" Nu am putut citi: {', '.join(failed)} (probabil scanate ca imagine)."
    return back(f"/angajari/{job_id}" + (f"?c={added[0]}" if len(added) == 1 else ""), message)


@router.post("/candidati/{candidate_id}/{action}")
def candidate_action(request: Request, candidate_id: int, action: str, start: str = Form(""), salary: float = Form(0),
                     idnp: str = Form(""), when: str = Form(""), place: str = Form("")):
    c = conn(request)
    row = c.execute("SELECT * FROM candidates WHERE id = ?", (candidate_id,)).fetchone()
    if row is None:
        return back("/angajari", error="Candidatul nu există.")
    v, _ = _visible_job(request, row["job_id"])
    target = f"/angajari/{row['job_id']}?c={candidate_id}"
    try:
        if action == "invita":
            services.invite(c, candidate_id, v["name"], datetime.fromisoformat(when), place)
            return back(target, f"Invitația cu data și fișierul pentru calendar a fost trimisă lui {row['name']}.")
        if action == "respinge":
            services.reject(c, candidate_id, v["name"])
            return back(target, f"{row['name']} a primit un răspuns politicos de refuz.")
        if action == "angajeaza":
            employee_id, username, password = services.hire(c, candidate_id, date.fromisoformat(start), salary, idnp.strip(), v["name"])
            return back(f"/angajati/{employee_id}", f"{row['name']} e angajat. Documentele și sarcinile sunt gata. Contul: {username}, "
                        f"parola temporară {password} (o dai în prima zi; la prima intrare se schimbă).")
    except ValueError as error:
        return back(target, error=str(error))
    return back(target)

