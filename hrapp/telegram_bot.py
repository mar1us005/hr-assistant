"""Botul Telegram: angajatul își cere concediul, își vede zilele și întreabă HR; șeful aprobă din telefon.

Pornește singur când în .env există TELEGRAM_BOT_TOKEN. Angajatul își leagă contul cu codul din „Contul meu”."""
from __future__ import annotations

import json
import logging
import os
import secrets
import threading
import time
import urllib.request

from . import assistant, db, services
from .documents import fmt_date

log = logging.getLogger("hrapp.telegram")

HELP = ("Comenzi:\n"
        "/zile – câte zile de concediu mai ai\n"
        "/concediu 01.02.2027 05.02.2027 – ceri concediu de odihnă\n"
        "/cereri – cererile tale\n"
        "/deaprobat – cererile echipei care așteaptă decizia ta (pentru șefi)\n"
        "/aproba 12 sau /respinge 12 – decizi o cerere (pentru șefi)\n"
        "Orice altă întrebare o scrii simplu, ca într-un chat cu HR.")


def link_code(conn, employee_id: int) -> str:
    code = secrets.token_hex(3).upper()
    conn.execute("UPDATE users SET telegram_code = ? WHERE employee_id = ?", (code, employee_id))
    conn.commit()
    return code


def _user(conn, chat_id: str):
    return conn.execute("SELECT u.*, e.name FROM users u JOIN employees e ON e.id = u.employee_id "
                        "WHERE u.telegram_chat_id = ? AND u.active = 1", (str(chat_id),)).fetchone()


def handle(conn, chat_id: str | int, text: str) -> str:
    """Răspunsul botului la un mesaj. Funcție pură față de Telegram: se testează fără rețea."""
    text = (text or "").strip()
    command, _, rest = text.partition(" ")
    command = command.split("@")[0].lower()
    if command == "/start":
        code = rest.strip().upper()
        row = conn.execute("SELECT u.*, e.name FROM users u JOIN employees e ON e.id = u.employee_id WHERE u.telegram_code = ?",
                           (code,)).fetchone() if code else None
        if row is None:
            return "Bună! Ca să te conectez, scrie /start și codul din aplicație (Contul meu → Telegram)."
        conn.execute("UPDATE users SET telegram_chat_id = ?, telegram_code = NULL WHERE id = ?", (str(chat_id), row["id"]))
        db.log(conn, "om", "sistem", f"{row['name']} și-a legat contul de Telegram.")
        conn.commit()
        return f"Gata, {row['name'].split()[0]}! De acum primești aici notificările HR.\n\n{HELP}"
    user = _user(conn, chat_id)
    if user is None:
        return "Nu te cunosc încă. Intră în aplicație → Contul meu → Telegram și trimite-mi codul de acolo: /start COD."
    employee_id = user["employee_id"]
    if command in ("/ajutor", "/help"):
        return HELP
    if command == "/zile":
        year = services.today().year
        return " ".join(f"{b['year']}: {b['left']} zile rămase din {b['entitled']}." for b in
                        (services.balance(conn, employee_id, y) for y in (year, year + 1)))
    if command == "/concediu":
        parts = rest.split()
        dates = [assistant.parse_date(p) for p in parts[:2]]
        if len(parts) < 2 or None in dates:
            return "Scrie așa: /concediu 01.02.2027 05.02.2027"
        try:
            leave_id = services.request_leave(conn, employee_id, "odihnă", dates[0], dates[1], "cerut din Telegram")
        except ValueError as error:
            return f"Nu am putut înregistra cererea: {error}"
        leave = conn.execute("SELECT * FROM leaves WHERE id = ?", (leave_id,)).fetchone()
        if leave["status"] == "aprobat automat":
            return f"Aprobat automat: {fmt_date(leave['start'])} – {fmt_date(leave['end'])}, {leave['days']} zile. Ordinul e gata."
        return (f"Cererea ({leave['days']} zile) a ajuns la șef, pentru că: " + " ".join(json.loads(leave["reasons"])) +
                " Te anunț când decide.")
    if command == "/cereri":
        rows = conn.execute("SELECT * FROM leaves WHERE employee_id = ? ORDER BY start DESC LIMIT 6", (employee_id,)).fetchall()
        return "\n".join(f"#{r['id']} {fmt_date(r['start'])} – {fmt_date(r['end'])}, {r['days']} zile: {r['status']}" for r in rows) or "Nicio cerere."
    if command == "/deaprobat":
        rows = conn.execute("SELECT l.*, e.name FROM leaves l JOIN employees e ON e.id = l.employee_id "
                            "WHERE l.status = 'la șef' AND e.manager_id = ? ORDER BY l.start", (employee_id,)).fetchall()
        return "\n".join(f"#{r['id']} {r['name']}: {fmt_date(r['start'])} – {fmt_date(r['end'])}, {r['days']} zile. "
                         + " ".join(json.loads(r["reasons"] or "[]")) for r in rows) or "Nimic de aprobat."
    if command in ("/aproba", "/respinge"):
        leave_id = rest.strip().lstrip("#")
        leave = conn.execute("SELECT l.*, e.manager_id FROM leaves l JOIN employees e ON e.id = l.employee_id WHERE l.id = ?",
                             (int(leave_id),)).fetchone() if leave_id.isdigit() else None
        if leave is None or leave["manager_id"] != employee_id:
            return "Nu găsesc cererea în echipa ta. Vezi lista cu /deaprobat."
        try:
            services.decide(conn, leave["id"], command == "/aproba", user["name"], "decis din Telegram")
        except ValueError as error:
            return str(error)
        return "Aprobat. Ordinul e generat și colegul a fost anunțat." if command == "/aproba" else "Respins; colegul a fost anunțat."
    if command.startswith("/"):
        return HELP
    answer, _ = assistant.ask(conn, employee_id, text)
    return answer


# ---- conexiunea cu Telegram (long polling, fără server public) -----------------------------------------------------

def _api(token: str, method: str, payload: dict, timeout: int = 40) -> dict:
    request = urllib.request.Request(f"https://api.telegram.org/bot{token}/{method}", data=json.dumps(payload).encode(),
                                     headers={"content-type": "application/json"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read())


def run_forever(db_path: str, token: str) -> None:
    offset = 0
    while True:
        try:
            updates = _api(token, "getUpdates", {"offset": offset, "timeout": 30}, timeout=40).get("result", [])
            for update in updates:
                offset = update["update_id"] + 1
                message = update.get("message") or {}
                if "text" not in message:
                    continue
                conn = db.connect(db_path)
                try:
                    reply = handle(conn, message["chat"]["id"], message["text"])
                finally:
                    conn.close()
                _api(token, "sendMessage", {"chat_id": message["chat"]["id"], "text": reply})
        except Exception as error:  # noqa: BLE001 - botul nu trebuie să cadă din cauza rețelei
            log.warning("Telegram: %s", error)
            time.sleep(5)


def start(db_path: str) -> bool:
    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    if not token:
        return False
    threading.Thread(target=run_forever, args=(db_path, token), daemon=True, name="telegram-bot").start()
    return True


__all__ = ["handle", "link_code", "start"]
