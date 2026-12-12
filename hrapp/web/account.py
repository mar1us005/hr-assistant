"""Login, contul meu, notificări, „Întreabă HR”, limba."""
from __future__ import annotations

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from .. import assistant, auth, db, telegram_bot
from ..config import settings
from ..i18n import translate
from .core import back, conn, lang, page, templates, viewer

router = APIRouter()


def _safe(url: str) -> str:
    return url if url.startswith("/") and not url.startswith("//") else "/"


@router.get("/login", response_class=HTMLResponse)
def login_page(request: Request, next: str = "/", eroare: str | None = None):  # noqa: A002
    c = conn(request)
    demo = []
    if settings().demo_logins:
        rows = c.execute("SELECT e.*, u.username FROM employees e JOIN users u ON u.employee_id = e.id "
                         "WHERE e.status IN ('activ', 'pleacă') AND u.active = 1 ORDER BY e.department, e.name").fetchall()
        for r in rows:
            role = auth.role_of(c, r)
            demo.append({"id": r["id"], "name": r["name"], "position": r["position"], "role": role})
        demo.sort(key=lambda d: ({"director": 0, "sef": 1, "angajat": 2}[d["role"]], d["name"]))
    language = request.cookies.get("limba", "ro")
    return templates.TemplateResponse(request, "login.html", {
        "_": lambda t, **v: translate(t, language).format(**v) if v else translate(t, language), "lang": language,
        "company": settings().company, "next": _safe(next), "err": eroare, "demo": demo, "demo_password": auth.DEMO_PASSWORD})


def _start_session(user_id: int, url: str) -> RedirectResponse:
    response = RedirectResponse(_safe(url), status_code=303)
    response.set_cookie(auth.SESSION_COOKIE, auth.sign(user_id), httponly=True, samesite="lax", max_age=auth.SESSION_DAYS * 86400)
    return response


@router.post("/login")
def login(request: Request, username: str = Form(...), password: str = Form(...), next: str = Form("/")):  # noqa: A002
    user_id = auth.login(conn(request), username, password)
    if user_id is None:
        return back(f"/login?next={_safe(next)}", error=translate("Utilizator sau parolă greșită.", request.cookies.get("limba", "ro")))
    return _start_session(user_id, next)


@router.post("/login/demo")
def login_demo(request: Request, employee_id: int = Form(...)):
    if not settings().demo_logins:
        return back("/login", error="Intrarea rapidă e oprită.")
    row = conn(request).execute("SELECT id FROM users WHERE employee_id = ? AND active = 1", (employee_id,)).fetchone()
    return _start_session(row["id"], "/") if row else back("/login", error="Contul nu există.")


@router.post("/logout")
def logout():
    response = RedirectResponse("/login", status_code=303)
    response.delete_cookie(auth.SESSION_COOKIE)
    return response


@router.post("/limba")
def set_language(request: Request, limba: str = Form(...), next_url: str = Form("/")):
    limba = limba if limba in ("ro", "ru") else "ro"
    v = getattr(request.state, "viewer", None)
    if v:
        conn(request).execute("UPDATE users SET lang = ? WHERE id = ?", (limba, v["user_id"]))
        conn(request).commit()
    response = RedirectResponse(_safe(next_url), status_code=303)
    response.set_cookie("limba", limba, max_age=365 * 86400, samesite="lax")
    return response


@router.get("/cont", response_class=HTMLResponse)
def account(request: Request, prima: int = 0):
    return page(request, "account.html", first=bool(prima), code=None)


@router.post("/cont/parola")
def change_password(request: Request, current: str = Form(...), new: str = Form(...), repeat: str = Form(...)):
    v, c = viewer(request), conn(request)
    stored = c.execute("SELECT password_hash FROM users WHERE id = ?", (v["user_id"],)).fetchone()["password_hash"]
    if not auth.check_password(current, stored):
        return back("/cont", error="Parola actuală nu e corectă.")
    if len(new) < 8 or new != repeat:
        return back("/cont", error="Parola nouă trebuie să aibă cel puțin 8 caractere și să fie scrisă la fel de două ori.")
    c.execute("UPDATE users SET password_hash = ?, must_change = 0 WHERE id = ?", (auth.hash_password(new), v["user_id"]))
    db.log(c, "om", "sistem", f"{v['name']} și-a schimbat parola.")
    c.commit()
    return back("/concedii" if v["role"] == "angajat" else "/", "Parola e schimbată.")


@router.post("/cont/telegram", response_class=HTMLResponse)
def telegram_code(request: Request):
    code = telegram_bot.link_code(conn(request), viewer(request)["person"]["id"])
    return page(request, "account.html", first=False, code=code)


@router.get("/notificari", response_class=HTMLResponse)
def notifications(request: Request):
    v, c = viewer(request), conn(request)
    rows = c.execute("SELECT * FROM notifications WHERE employee_id = ? ORDER BY id DESC LIMIT 100", (v["person"]["id"],)).fetchall()
    response = page(request, "notifications.html", rows=rows)
    c.execute("UPDATE notifications SET read = 1 WHERE employee_id = ?", (v["person"]["id"],))
    c.commit()
    return response


@router.get("/notificari/{nid}")
def open_notification(request: Request, nid: int):
    v, c = viewer(request), conn(request)
    row = c.execute("SELECT * FROM notifications WHERE id = ? AND employee_id = ?", (nid, v["person"]["id"])).fetchone()
    if row is None:
        return back("/notificari")
    c.execute("UPDATE notifications SET read = 1 WHERE id = ?", (nid,))
    c.commit()
    return RedirectResponse(_safe(row["link"] or "/"), status_code=303)


@router.get("/intreaba", response_class=HTMLResponse)
def chat(request: Request):
    v, c = viewer(request), conn(request)
    rows = c.execute("SELECT * FROM (SELECT * FROM chat WHERE employee_id = ? ORDER BY id DESC LIMIT 30) ORDER BY id",
                     (v["person"]["id"],)).fetchall()
    suggestions = ["Câte zile de concediu mai am?", "Sunt bolnav. Ce trebuie să fac?", "Care sunt următoarele zile libere?",
                   "Ce preaviz am dacă plec?"]
    return page(request, "chat.html", rows=rows, suggestions=suggestions)


@router.post("/intreaba")
def chat_ask(request: Request, question: str = Form(...)):
    try:
        assistant.ask(conn(request), viewer(request)["person"]["id"], question)
    except ValueError as error:
        return back("/intreaba", error=translate(str(error), lang(request)))
    return RedirectResponse("/intreaba#ultim", status_code=303)
