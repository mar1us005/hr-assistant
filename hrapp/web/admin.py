"""Pentru directoare: jurnal, setări, rapoarte și importul angajaților."""
from __future__ import annotations

from fastapi import APIRouter, File, Request, UploadFile
from fastapi.responses import HTMLResponse, Response

from .. import ai, assistant, importer, reports
from ..config import settings
from .core import conn, need, page

router = APIRouter()


@router.get("/jurnal", response_class=HTMLResponse)
def journal(request: Request, cine: str | None = None, proces: str | None = None):
    need(request, "director", error="Jurnalul complet îl vede directoarea.")
    query, params, where = "SELECT * FROM log", [], []
    if cine in ("auto", "om"):
        where.append("actor = ?")
        params.append(cine)
    if proces:
        where.append("process = ?")
        params.append(proces)
    if where:
        query += " WHERE " + " AND ".join(where)
    rows = conn(request).execute(query + " ORDER BY id DESC LIMIT 400", params).fetchall()
    processes = [r[0] for r in conn(request).execute("SELECT DISTINCT process FROM log ORDER BY process")]
    return page(request, "journal.html", rows=rows, cine=cine, proces=proces, processes=processes)


@router.get("/setari", response_class=HTMLResponse)
def settings_page(request: Request):
    need(request, "director")
    folder = request.app.state.backups
    backups = sorted(folder.glob("hr-*.db"), reverse=True) if folder.exists() else []
    import os
    channels = {"email": bool(os.environ.get("SMTP_HOST")), "telegram": bool(os.environ.get("TELEGRAM_BOT_TOKEN"))}
    return page(request, "settings.html", s=settings(), backups=[b.name for b in backups[:5]], db_path=request.app.state.db_path,
                channels=channels)


@router.get("/rapoarte", response_class=HTMLResponse)
def reports_page(request: Request):
    need(request, "director", error="Rapoartele le vede directoarea.")
    c = conn(request)
    exit_data = assistant.exit_report(c)
    return page(request, "reports.html", r=reports.build(c), exits=exit_data, insights=None, insights_source=None)


@router.post("/rapoarte/plecari", response_class=HTMLResponse)
def exit_insights(request: Request):
    need(request, "director")
    c = conn(request)
    exit_data = assistant.exit_report(c)
    text, source = ai.exit_insights(exit_data["notes"])
    if text is None:
        text = ("Fără AI, aplicația arată doar numărul de plecări pe fiecare motiv (mai sus). Cu o cheie AI în .env, aici apar "
                "temele care se repetă în discuțiile de plecare și ce poate schimba firma.") if exit_data["notes"] else \
            "Încă nu există discuții de plecare notate."
    return page(request, "reports.html", r=reports.build(c), exits=exit_data, insights=text, insights_source=source)


@router.get("/import", response_class=HTMLResponse)
def import_page(request: Request):
    need(request, "director", error="Importul îl face directoarea.")
    return page(request, "import.html", report=None, columns=importer.COLUMNS)


@router.post("/import", response_class=HTMLResponse)
async def import_file(request: Request, file: UploadFile = File(...)):
    v = need(request, "director")
    report = importer.import_employees(conn(request), file.filename or "fisier.csv", await file.read(), v["name"])
    return page(request, "import.html", report=report, columns=importer.COLUMNS)


@router.get("/import/sablon.xlsx")
def import_template(request: Request):
    need(request, "director")
    return Response(importer.template_xlsx(), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"content-disposition": "attachment; filename=sablon-angajati.xlsx"})
