"""Documente: lista, vizualizarea și descărcarea în Word sau ca invitație de calendar."""
from __future__ import annotations

import io
from urllib.parse import quote

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, PlainTextResponse, StreamingResponse

from ..documents import to_docx
from .core import back, conn, page, viewer

router = APIRouter()
WORD = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


def _allowed(request: Request, d) -> bool:
    v = viewer(request)
    if v["role"] == "director":
        return True
    if d["employee_id"] == v["person"]["id"]:
        return True
    if v["role"] == "sef":
        owner = conn(request).execute("SELECT department FROM employees WHERE id = ?", (d["employee_id"],)).fetchone() if d["employee_id"] else None
        job = conn(request).execute("SELECT j.manager_id FROM jobs j LEFT JOIN candidates c ON c.job_id = j.id "
                                    "WHERE c.id = ? OR j.id = ?", (d["candidate_id"], d["job_id"])).fetchone()
        return bool((owner and owner["department"] == v["person"]["department"]) or (job and job["manager_id"] == v["person"]["id"]))
    return False


def _document(request: Request, doc_id: int):
    d = conn(request).execute("SELECT d.*, e.name FROM documents d LEFT JOIN employees e ON e.id = d.employee_id WHERE d.id = ?",
                              (doc_id,)).fetchone()
    return d if d is not None and _allowed(request, d) else None


@router.get("/documente", response_class=HTMLResponse)
def documents(request: Request, tip: str | None = None):
    v, c = viewer(request), conn(request)
    query, params, where = "SELECT d.*, e.name FROM documents d LEFT JOIN employees e ON e.id = d.employee_id", [], []
    if tip:
        where.append("d.kind = ?")
        params.append(tip)
    if v["role"] == "angajat":
        where.append("d.employee_id = ?")
        params.append(v["person"]["id"])
    elif v["role"] == "sef":
        where.append("(e.department = ? OR d.candidate_id IN (SELECT c.id FROM candidates c JOIN jobs j ON j.id = c.job_id WHERE j.manager_id = ?) "
                     "OR d.job_id IN (SELECT id FROM jobs WHERE manager_id = ?))")
        params += [v["person"]["department"], v["person"]["id"], v["person"]["id"]]
    if where:
        query += " WHERE " + " AND ".join(where)
    rows = c.execute(query + " ORDER BY d.id DESC LIMIT 300", params).fetchall()
    return page(request, "documents.html", docs=rows, tip=tip)


@router.get("/documente/{doc_id}", response_class=HTMLResponse)
def document(request: Request, doc_id: int):
    d = _document(request, doc_id)
    if d is None:
        return back("/documente", error="Documentul nu există sau nu ai acces la el.")
    return page(request, "document.html", d=d)


@router.get("/documente/{doc_id}/word")
def word(request: Request, doc_id: int):
    d = _document(request, doc_id)
    if d is None:
        return PlainTextResponse("Nu ai acces la acest document.", status_code=403)
    return StreamingResponse(io.BytesIO(to_docx(d["title"], d["body"])), media_type=WORD,
                             headers={"content-disposition": f"attachment; filename*=UTF-8''{quote(d['title'] + '.docx')}"})


@router.get("/documente/{doc_id}/ics")
def calendar_file(request: Request, doc_id: int):
    d = _document(request, doc_id)
    if d is None or d["kind"] != "invitatie":
        return PlainTextResponse("Nu ai acces la acest document.", status_code=403)
    return StreamingResponse(io.BytesIO(d["body"].encode()), media_type="text/calendar",
                             headers={"content-disposition": "attachment; filename=interviu.ics"})
