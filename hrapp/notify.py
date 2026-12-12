"""Notificări: în aplicație (clopoțelul), plus email și Telegram când sunt configurate în .env.

Email: SMTP_HOST, SMTP_PORT, SMTP_USER, SMTP_PASSWORD, SMTP_FROM. Telegram: TELEGRAM_BOT_TOKEN.
Trimiterea pe email și Telegram se face în fundal: o rețea lentă nu blochează niciodată aplicația."""
from __future__ import annotations

import json
import logging
import os
import smtplib
import threading
import urllib.request
from email.message import EmailMessage

from . import db

log = logging.getLogger("hrapp.notify")
SENT: list[tuple[str, str, str]] = []  # (canal, destinatar, text): folosit de teste ca să vadă ce ar fi plecat


def recipients(conn, who: str | None) -> list[int]:
    """Numele unei persoane sau „Contabilitatea” → id-urile angajaților care primesc notificarea."""
    if not who:
        return []
    if who == "Contabilitatea":
        rows = conn.execute("SELECT id FROM employees WHERE department = 'Contabilitate' AND status IN ('activ', 'pleacă')").fetchall()
    else:
        rows = conn.execute("SELECT id FROM employees WHERE name = ? AND status IN ('activ', 'pleacă', 'nou')", (who,)).fetchall()
    return [r["id"] for r in rows]


def notify(conn, employee_ids: int | list[int], text: str, link: str | None = None, email_subject: str | None = None) -> None:
    ids = [employee_ids] if isinstance(employee_ids, int) else list(dict.fromkeys(employee_ids))
    for employee_id in ids:
        conn.execute("INSERT INTO notifications (employee_id, text, link, created_at) VALUES (?, ?, ?, ?)",
                     (employee_id, text, link, db.now()))
        row = conn.execute("SELECT e.email, u.telegram_chat_id FROM employees e LEFT JOIN users u ON u.employee_id = e.id WHERE e.id = ?",
                           (employee_id,)).fetchone()
        if row is None:
            continue
        if os.environ.get("SMTP_HOST") and row["email"]:
            _background(send_email, row["email"], email_subject or "Asistent HR", text + (f"\n\n{_url(link)}" if link else ""))
        if os.environ.get("TELEGRAM_BOT_TOKEN") and row["telegram_chat_id"]:
            _background(send_telegram, row["telegram_chat_id"], text + (f"\n{_url(link)}" if link else ""))


def notify_who(conn, who: str | None, text: str, link: str | None = None) -> None:
    notify(conn, recipients(conn, who), text, link)


def _url(link: str | None) -> str:
    return os.environ.get("HR_PUBLIC_URL", "http://localhost:8000").rstrip("/") + (link or "/")


def _background(function, *args) -> None:
    if os.environ.get("HR_SYNC_NOTIFY") == "1":
        function(*args)
    else:
        threading.Thread(target=function, args=args, daemon=True).start()


def send_email(to: str, subject: str, body: str) -> bool:
    message = EmailMessage()
    message["From"] = os.environ.get("SMTP_FROM", os.environ.get("SMTP_USER", "hr@localhost"))
    message["To"], message["Subject"] = to, subject
    message.set_content(body)
    try:
        with smtplib.SMTP(os.environ["SMTP_HOST"], int(os.environ.get("SMTP_PORT", "587")), timeout=20) as server:
            server.starttls()
            if os.environ.get("SMTP_USER"):
                server.login(os.environ["SMTP_USER"], os.environ.get("SMTP_PASSWORD", ""))
            server.send_message(message)
        SENT.append(("email", to, subject))
        return True
    except Exception as error:  # noqa: BLE001 - o eroare de email nu oprește procesul de HR
        log.warning("Emailul către %s nu a plecat: %s", to, error)
        return False


def send_telegram(chat_id: str, text: str) -> bool:
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "")
    request = urllib.request.Request(f"https://api.telegram.org/bot{token}/sendMessage",
                                     data=json.dumps({"chat_id": chat_id, "text": text}).encode(),
                                     headers={"content-type": "application/json"})
    try:
        urllib.request.urlopen(request, timeout=20).close()
        SENT.append(("telegram", str(chat_id), text))
        return True
    except Exception as error:  # noqa: BLE001
        log.warning("Mesajul Telegram către %s nu a plecat: %s", chat_id, error)
        return False


def send_email_message(conn, document_id: int) -> None:
    """Emailurile generate de aplicație (invitații, refuzuri, bun venit) pleacă real când SMTP e configurat."""
    if not os.environ.get("SMTP_HOST"):
        return
    d = conn.execute("SELECT title, body, recipient FROM documents WHERE id = ?", (document_id,)).fetchone()
    if d and d["recipient"]:
        _background(send_email, d["recipient"], d["title"], d["body"])
