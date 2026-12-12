"""Procesele de HR: angajare, concediu, plecare. Fiecare funcție face tot ce se poate face automat
și lasă pentru om doar decizia, semnătura sau lucrul fizic (un laptop predat, o discuție)."""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta

from . import ai, auth, db, rules
from .config import settings, today
from .documents import fmt_date, ics_event, money, render, split_email
from .notify import notify, notify_who, send_email_message

__all__ = ["today"]


def _employee(conn, employee_id: int):
    row = conn.execute("SELECT * FROM employees WHERE id = ?", (employee_id,)).fetchone()
    if row is None:
        raise ValueError("Angajatul nu există.")
    return row


def _manager_name(conn, employee) -> str:
    if employee["manager_id"]:
        return conn.execute("SELECT name FROM employees WHERE id = ?", (employee["manager_id"],)).fetchone()["name"]
    return settings().company["director"]


def _director_id(conn) -> int | None:
    row = conn.execute("SELECT id FROM employees WHERE name = ?", (settings().company["director"],)).fetchone()
    return row["id"] if row else None


def _email(conn, template: str, recipient: str, employee_id=None, candidate_id=None, **values) -> int:
    subject, body = split_email(render(template, **values))
    document_id = db.document(conn, "email", subject, body, employee_id=employee_id, candidate_id=candidate_id, recipient=recipient)
    send_email_message(conn, document_id)
    return document_id


def assign(conn, employee_id, process: str, title: str, owner: str, who: str | None = None, due: str | None = None,
           done: bool = False) -> None:
    """O sarcină în lista unui angajat; dacă e pentru un om, acesta primește notificare."""
    db.task(conn, employee_id, process, title, owner, who, due, done)
    if owner == "om" and not done:
        name = _employee(conn, employee_id)["name"]
        notify_who(conn, who, f"Sarcină nouă: {title} ({name}){f', până pe {fmt_date(due)}' if due else ''}.", f"/angajati/{employee_id}")


# ==== ANGAJARE ======================================================================================================

def requirements(job) -> list[str]:
    return [line.strip("-• ").strip() for line in job["requirements"].splitlines() if line.strip("-• ").strip()]


def _job(conn, job_id: int):
    job = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
    if job is None:
        raise ValueError("Postul nu există.")
    return job


def add_candidate(conn, job_id: int, name: str, email: str, phone: str, cv_text: str) -> int:
    job = _job(conn, job_id)
    if job["status"] != "deschis":
        raise ValueError("Postul e închis.")
    if not cv_text.strip():
        raise ValueError("CV-ul e gol.")
    result = ai.evaluate(job["title"], requirements(job), cv_text)
    s = settings()
    if result.score >= s.invite_threshold:
        recommendation = "invită la interviu"
    elif result.score < s.reject_threshold:
        recommendation = "respinge"
    else:
        recommendation = "de discutat"
    mode = result.mode + ("; " + "; ".join(result.warnings) if result.warnings else "")
    link = f"/angajari/{job_id}?c="
    same = conn.execute("SELECT id, status FROM candidates WHERE job_id = ? AND lower(email) = lower(?) AND email LIKE '%@%' "
                        "AND email != 'fara-email@necunoscut'", (job_id, email.strip())).fetchone()
    if same:
        # Același om a trimis CV-ul din nou: nu apare de două ori în clasament, se reevaluează varianta nouă.
        if same["status"] == "evaluat":
            conn.execute("UPDATE candidates SET name = ?, phone = ?, cv_text = ?, score = ?, summary = ?, strengths = ?, gaps = ?, "
                         "questions = ?, ai_mode = ?, recommendation = ? WHERE id = ?",
                         (name.strip(), phone.strip(), cv_text, result.score, result.summary,
                          json.dumps(result.strengths, ensure_ascii=False), json.dumps(result.gaps, ensure_ascii=False),
                          json.dumps(result.questions, ensure_ascii=False), mode, recommendation, same["id"]))
            db.log(conn, "auto", "angajare", f"CV-ul lui {name} a venit din nou și a fost reevaluat: {result.score}/100.", link + str(same["id"]))
            conn.commit()
        return same["id"]
    cur = conn.execute(
        "INSERT INTO candidates (job_id, name, email, phone, cv_text, score, summary, strengths, gaps, questions, ai_mode, "
        "recommendation, status, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'evaluat', ?)",
        (job_id, name.strip(), email.strip(), phone.strip(), cv_text, result.score, result.summary,
         json.dumps(result.strengths, ensure_ascii=False), json.dumps(result.gaps, ensure_ascii=False),
         json.dumps(result.questions, ensure_ascii=False), mode, recommendation, db.now()))
    candidate_id = cur.lastrowid
    link += str(candidate_id)
    db.log(conn, "auto", "angajare", f"CV-ul lui {name} evaluat ({result.mode}): {result.score}/100, recomandare: {recommendation}.", link)
    if job["manager_id"]:
        notify(conn, job["manager_id"], f"CV nou pentru „{job['title']}”: {name}, {result.score}/100 ({recommendation}).", link)
    conn.commit()
    return candidate_id


def _candidate(conn, candidate_id: int):
    c = conn.execute("SELECT c.*, j.title AS job, j.manager_id FROM candidates c JOIN jobs j ON j.id = c.job_id WHERE c.id = ?",
                     (candidate_id,)).fetchone()
    if c is None:
        raise ValueError("Candidatul nu există.")
    return c


def invite(conn, candidate_id: int, by: str, when: datetime, place: str) -> None:
    c = _candidate(conn, candidate_id)
    if when.date() < today():
        raise ValueError("Interviul nu poate fi în trecut.")
    place = place.strip() or f"sediul {settings().company['nume']}, {settings().company['oras']}"
    conn.execute("UPDATE candidates SET status = 'invitat', decided_at = ?, interview_at = ?, interview_place = ? WHERE id = ?",
                 (db.now(), when.strftime("%Y-%m-%d %H:%M"), place, candidate_id))
    moment = when.strftime("%d.%m.%Y, ora %H:%M")
    _email(conn, "email_invitatie", c["email"], candidate_id=candidate_id, candidat=c["name"], job=c["job"], cand=moment, loc=place)
    db.document(conn, "invitatie", f"Interviu – {c['name']}, {moment}",
                ics_event(f"Interviu: {c['name']} – {c['job']}", when, 60, place, f"Interviu pentru postul {c['job']}."),
                candidate_id=candidate_id)
    link = f"/angajari/{c['job_id']}?c={candidate_id}"
    db.log(conn, "om", "angajare", f"{by} a programat interviul cu {c['name']} pe {moment}.", link)
    db.log(conn, "auto", "angajare", f"Invitația cu data, locul și fișierul pentru calendar a fost trimisă lui {c['name']}.", link)
    if c["manager_id"]:
        notify(conn, c["manager_id"], f"Interviu programat: {c['name']} ({c['job']}), {moment}.", link)
    conn.commit()


def reject(conn, candidate_id: int, by: str, automatic: bool = False) -> None:
    c = _candidate(conn, candidate_id)
    conn.execute("UPDATE candidates SET status = 'respins', decided_at = ? WHERE id = ?", (db.now(), candidate_id))
    _email(conn, "email_refuz", c["email"], candidate_id=candidate_id, candidat=c["name"], job=c["job"],
           luni=settings().keep_candidates_months)
    if not automatic:
        db.log(conn, "om", "angajare", f"{by} l-a respins pe {c['name']}.", f"/angajari/{c['job_id']}?c={candidate_id}")
    db.log(conn, "auto", "angajare", f"Răspunsul politicos de refuz a fost trimis lui {c['name']}.", "/documente?tip=email")
    conn.commit()


def hire(conn, candidate_id: int, start: date, salary: float, idnp: str, by: str) -> tuple[int, str, str]:
    """Întoarce (id angajat, utilizator, parolă temporară)."""
    c = _candidate(conn, candidate_id)
    job = _job(conn, c["job_id"])
    if not (len(idnp) == 13 and idnp.isdigit()):
        raise ValueError("IDNP-ul trebuie să aibă 13 cifre.")
    if start < today():
        raise ValueError("Data începerii nu poate fi în trecut.")
    if salary <= 0:
        raise ValueError("Salariul trebuie să fie pozitiv.")
    cur = conn.execute(
        "INSERT INTO employees (name, email, phone, idnp, position, department, manager_id, salary, hire_date, status, candidate_id) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'nou', ?)",
        (c["name"], c["email"], c["phone"], idnp, job["title"], job["department"], job["manager_id"], salary, start.isoformat(), candidate_id))
    employee_id = cur.lastrowid
    username, password = auth.create_user(conn, employee_id)
    employee = _employee(conn, employee_id)
    boss = _manager_name(conn, employee)
    director = settings().company["director"]
    conn.execute("UPDATE candidates SET status = 'angajat', decided_at = ? WHERE id = ?", (db.now(), candidate_id))
    conn.execute("UPDATE jobs SET status = 'ocupat' WHERE id = ?", (job["id"],))
    db.log(conn, "om", "angajare", f"{by} a decis angajarea lui {c['name']} ca {job['title']}, din {fmt_date(start)}.", f"/angajati/{employee_id}")

    contract_no = db.next_number(conn, "contract", today().year)
    order_no = db.next_number(conn, "personal", today().year)
    values = {"numar": contract_no, "numar_ordin": order_no, "angajat": c["name"], "idnp": idnp, "functie": job["title"],
              "departament": job["department"], "data_start": fmt_date(start), "salariu": money(salary), "sef": boss,
              "zile_concediu": settings().leave_per_year, "utilizator": username}
    db.document(conn, "contract", f"Contract individual de muncă nr. {contract_no} – {c['name']}", render("contract", **values),
                employee_id=employee_id, number=contract_no)
    db.document(conn, "ordin", f"Ordin nr. {order_no} de angajare – {c['name']}", render("ordin_angajare", **values),
                employee_id=employee_id, number=order_no)
    day_before = rules.previous_workday(start)
    db.document(conn, "plan", f"Planul primelor zile – {c['name']}",
                render("plan_prima_zi", **values, ziua_dinainte=fmt_date(day_before), data_30=fmt_date(start + timedelta(days=30))),
                employee_id=employee_id)
    _email(conn, "email_bun_venit", c["email"], employee_id=employee_id, **values)

    assign(conn, employee_id, "angajare", "Fișa, contul în aplicație, contractul și ordinul pregătite", "auto", done=True)
    assign(conn, employee_id, "angajare", "Emailul de bun venit trimis, cu planul primei zile", "auto", done=True)
    assign(conn, employee_id, "angajare", "Pregătește laptopul, emailul și accesul în programe", "om", boss, day_before.isoformat())
    assign(conn, employee_id, "angajare", "Semnează contractul și ordinul de angajare", "om", director, start.isoformat())
    assign(conn, employee_id, "angajare", "Instruirea de securitate și sănătate în muncă", "om", boss, start.isoformat())
    assign(conn, employee_id, "angajare", "Discuția de după 30 de zile (aplicația amintește singură)", "om", boss,
           (start + timedelta(days=30)).isoformat())
    db.log(conn, "auto", "angajare",
           f"Pentru {c['name']}: fișa, contul „{username}”, contractul nr. {contract_no}, ordinul nr. {order_no} și planul primelor zile "
           f"generate; email de bun venit trimis; 4 sarcini date oamenilor, cu termen.", f"/angajati/{employee_id}")

    others = conn.execute("SELECT id FROM candidates WHERE job_id = ? AND id != ? AND status IN ('evaluat', 'invitat', 'nou')",
                          (job["id"], candidate_id)).fetchall()
    for other in others:
        reject(conn, other["id"], by, automatic=True)
    if others:
        db.log(conn, "auto", "angajare", f"Postul „{job['title']}” s-a închis; ceilalți {len(others)} candidați au primit răspuns.",
               f"/angajari/{job['id']}")
    conn.commit()
    return employee_id, username, password


def close_job(conn, job_id: int, by: str) -> int:
    """Închide un post fără angajare; candidații încă în așteptare primesc răspuns."""
    job = _job(conn, job_id)
    waiting = conn.execute("SELECT id FROM candidates WHERE job_id = ? AND status IN ('evaluat', 'invitat', 'nou')", (job_id,)).fetchall()
    conn.execute("UPDATE jobs SET status = 'închis' WHERE id = ?", (job_id,))
    db.log(conn, "om", "angajare", f"{by} a închis postul „{job['title']}” fără angajare.", f"/angajari/{job_id}")
    for c in waiting:
        reject(conn, c["id"], by, automatic=True)
    conn.commit()
    return len(waiting)


def reopen_job(conn, job_id: int, by: str) -> None:
    job = _job(conn, job_id)
    conn.execute("UPDATE jobs SET status = 'deschis' WHERE id = ?", (job_id,))
    db.log(conn, "om", "angajare", f"{by} a redeschis postul „{job['title']}”.", f"/angajari/{job_id}")
    conn.commit()


def update_job(conn, job_id: int, by: str, title: str, department: str, manager_id: int, salary: float, requirements_text: str) -> None:
    _job(conn, job_id)
    if not title.strip() or not requirements_text.strip():
        raise ValueError("Denumirea și cerințele sunt obligatorii.")
    conn.execute("UPDATE jobs SET title = ?, department = ?, manager_id = ?, salary = ?, requirements = ? WHERE id = ?",
                 (title.strip(), department.strip(), manager_id, salary, requirements_text.strip(), job_id))
    db.log(conn, "om", "angajare", f"{by} a modificat postul „{title.strip()}”.", f"/angajari/{job_id}")
    conn.commit()


def create_job(conn, by: str, title: str, department: str, manager_id: int, salary: float, requirements_text: str) -> int:
    if not title.strip() or not requirements_text.strip():
        raise ValueError("Denumirea și cerințele sunt obligatorii.")
    cur = conn.execute("INSERT INTO jobs (title, department, manager_id, requirements, salary, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                       (title.strip(), department.strip(), manager_id, requirements_text.strip(), salary, db.now()))
    db.log(conn, "om", "angajare", f"{by} a deschis postul „{title.strip()}”.", f"/angajari/{cur.lastrowid}")
    conn.commit()
    return cur.lastrowid


def write_job_ad(conn, job_id: int) -> int:
    job = _job(conn, job_id)
    reqs = requirements(job)
    text, source = ai.job_ad(job["title"], job["department"], reqs, job["salary"])
    if text is None:
        text = render("anunt", job=job["title"], departament=job["department"], salariu=money(job["salary"]),
                      cerinte="\n".join(f"- {r[:1].lower() + r[1:]};" for r in reqs), email=_company_email(conn))
    conn.execute("DELETE FROM documents WHERE job_id = ? AND kind = 'anunt'", (job_id,))
    document_id = db.document(conn, "anunt", f"Anunț de angajare – {job['title']}", text, job_id=job_id)
    db.log(conn, "auto", "angajare", f"Anunțul pentru „{job['title']}” a fost scris ({source}), gata de publicat.", f"/angajari/{job_id}")
    conn.commit()
    return document_id


def _company_email(conn) -> str:
    row = conn.execute("SELECT email FROM employees WHERE name = ?", (settings().company["director"],)).fetchone()
    return row["email"] if row else "hr@firma.md"


# ==== ANGAJAȚI ======================================================================================================

def update_employee(conn, employee_id: int, by: str, **fields) -> None:
    employee = _employee(conn, employee_id)
    idnp = fields.get("idnp", "").strip()
    if idnp and not (len(idnp) == 13 and idnp.isdigit()):
        raise ValueError("IDNP-ul trebuie să aibă 13 cifre.")
    if not fields.get("name", "").strip() or "@" not in fields.get("email", ""):
        raise ValueError("Numele și un email valid sunt obligatorii.")
    if fields.get("manager_id") == employee_id:
        raise ValueError("Un angajat nu poate fi propriul șef.")
    conn.execute("UPDATE employees SET name = ?, email = ?, phone = ?, idnp = ?, position = ?, department = ?, manager_id = ?, "
                 "salary = ? WHERE id = ?",
                 (fields["name"].strip(), fields["email"].strip(), fields.get("phone", "").strip(), idnp or employee["idnp"],
                  fields["position"].strip(), fields["department"].strip(), fields.get("manager_id") or None, fields["salary"], employee_id))
    changed = [label for key, label in (("position", "funcția"), ("department", "departamentul"), ("salary", "salariul"),
                                        ("manager_id", "șeful")) if str(fields.get(key) or "") != str(employee[key] or "")]
    db.log(conn, "om", "evidență", f"{by} a actualizat fișa lui {fields['name'].strip()}" +
           (f" ({', '.join(changed)})." if changed else "."), f"/angajati/{employee_id}")
    conn.commit()


# ==== CONCEDII ======================================================================================================

ACTIVE_LEAVE = ("aprobat automat", "aprobat", "la șef")


def used_days(conn, employee_id: int, year: int, exclude: int | None = None) -> int:
    row = conn.execute(
        "SELECT COALESCE(SUM(days), 0) FROM leaves WHERE employee_id = ? AND kind = 'odihnă' AND status IN (?, ?, ?) "
        "AND substr(start, 1, 4) = ? AND id != ?", (employee_id, *ACTIVE_LEAVE, str(year), exclude or 0)).fetchone()
    return int(row[0])


def balance(conn, employee_id: int, year: int | None = None) -> dict:
    employee = _employee(conn, employee_id)
    year = year or today().year
    entitled = rules.entitled_days(date.fromisoformat(employee["hire_date"]), year)
    used = used_days(conn, employee_id, year)
    return {"year": year, "entitled": entitled, "used": used, "left": max(entitled - used, 0)}


def colleagues_away(conn, employee, start: date, end: date) -> list[str]:
    rows = conn.execute(
        "SELECT e.name FROM leaves l JOIN employees e ON e.id = l.employee_id "
        "WHERE e.department = ? AND e.id != ? AND l.status IN (?, ?, ?) AND l.start <= ? AND l.end >= ?",
        (employee["department"], employee["id"], *ACTIVE_LEAVE, end.isoformat(), start.isoformat())).fetchall()
    return sorted({r["name"] for r in rows})


def request_leave(conn, employee_id: int, kind: str, start: date, end: date, note: str = "") -> int:
    if kind not in rules.LEAVE_KINDS:
        raise ValueError("Tip de concediu necunoscut.")
    if start < today():
        raise ValueError("Concediul nu poate începe în trecut.")
    if (end - start).days > 120:
        raise ValueError("O cerere poate acoperi cel mult 120 de zile.")
    employee = _employee(conn, employee_id)
    if employee["status"] in ("pleacă", "plecat") and employee["last_day"] and start > date.fromisoformat(employee["last_day"]):
        raise ValueError("Concediul e după ultima zi de lucru.")
    overlapping_own = conn.execute("SELECT 1 FROM leaves WHERE employee_id = ? AND status IN (?, ?, ?) AND start <= ? AND end >= ?",
                                   (employee_id, *ACTIVE_LEAVE, end.isoformat(), start.isoformat())).fetchone()
    if overlapping_own:
        raise ValueError("Ai deja o cerere pentru o parte din aceste zile.")
    year_balance = balance(conn, employee_id, start.year)["left"]
    away = colleagues_away(conn, employee, start, end)
    decision = rules.decide_leave(kind, start, end, today(), year_balance, away)
    status = "aprobat automat" if decision.auto_approve else "la șef"
    cur = conn.execute(
        "INSERT INTO leaves (employee_id, kind, start, end, days, note, status, checks, reasons, created_at, decided_by, decided_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (employee_id, kind, start.isoformat(), end.isoformat(), decision.days, note.strip(), status,
         json.dumps(decision.checks, ensure_ascii=False), json.dumps(decision.reasons, ensure_ascii=False), db.now(),
         "aplicația" if decision.auto_approve else None, db.now() if decision.auto_approve else None))
    leave_id = cur.lastrowid
    period = f"{fmt_date(start)} – {fmt_date(end)}"
    boss = _manager_name(conn, employee)
    db.log(conn, "om", "concediu", f"{employee['name']} a cerut {rules.LEAVE_KINDS[kind].lower()}: {period} ({decision.days} zile).", "/concedii")
    if decision.auto_approve:
        number = _leave_order(conn, leave_id)
        db.log(conn, "auto", "concediu", f"Concediul lui {employee['name']} ({period}) a fost aprobat automat: toate verificările sunt "
               f"în regulă. Ordinul nr. {number} e generat.", "/concedii")
        notify(conn, employee_id, f"Concediul tău ({period}) e aprobat. Ordinul nr. {number} e gata.", "/concedii")
        notify_who(conn, boss, f"Informare: concediul lui {employee['name']} ({period}) a fost aprobat automat.", "/calendar")
    else:
        db.log(conn, "auto", "concediu", f"Cererea lui {employee['name']} a fost trimisă la {boss}: " + " ".join(decision.reasons), "/concedii")
        notify_who(conn, boss, f"Ai de decis concediul lui {employee['name']} ({period}): " + " ".join(decision.reasons), "/concedii")
    conn.commit()
    return leave_id


def _leave_order(conn, leave_id: int) -> str:
    leave = conn.execute("SELECT * FROM leaves WHERE id = ?", (leave_id,)).fetchone()
    employee = _employee(conn, leave["employee_id"])
    number = db.next_number(conn, "concediu", today().year)
    body = render("ordin_concediu", numar=number, angajat=employee["name"], functie=employee["position"],
                  tip_concediu=rules.LEAVE_KINDS[leave["kind"]].lower(), zile=leave["days"],
                  de_la=fmt_date(leave["start"]), pana_la=fmt_date(leave["end"]))
    db.document(conn, "ordin", f"Ordin nr. {number} de concediu – {employee['name']}, {fmt_date(leave['start'])}", body,
                employee_id=employee["id"], number=number)
    return number


def decide(conn, leave_id: int, approve: bool, by: str, comment: str = "") -> None:
    leave = conn.execute("SELECT * FROM leaves WHERE id = ?", (leave_id,)).fetchone()
    if leave is None:
        raise ValueError("Cererea nu există.")
    if leave["status"] != "la șef":
        raise ValueError("Cererea a fost deja decisă.")
    employee = _employee(conn, leave["employee_id"])
    status = "aprobat" if approve else "respins"
    reasons = json.loads(leave["reasons"] or "[]") + ([f"Comentariul șefului: {comment}"] if comment else [])
    conn.execute("UPDATE leaves SET status = ?, decided_by = ?, decided_at = ?, reasons = ? WHERE id = ?",
                 (status, by, db.now(), json.dumps(reasons, ensure_ascii=False), leave_id))
    period = f"{fmt_date(leave['start'])} – {fmt_date(leave['end'])}"
    db.log(conn, "om", "concediu", f"{by} a {'aprobat' if approve else 'respins'} concediul lui {employee['name']} ({period}).", "/concedii")
    if approve:
        number = _leave_order(conn, leave_id)
        db.log(conn, "auto", "concediu", f"Ordinul nr. {number} pentru {employee['name']} e generat; {employee['name']} a fost anunțat.",
               "/documente")
        notify(conn, employee["id"], f"{by} ți-a aprobat concediul ({period}). Ordinul nr. {number} e gata.", "/concedii")
    else:
        db.log(conn, "auto", "concediu", f"{employee['name']} a fost anunțat că cererea a fost respinsă.", "/concedii")
        notify(conn, employee["id"], f"{by} ți-a respins cererea de concediu ({period})." + (f" Motiv: {comment}" if comment else ""),
               "/concedii")
    conn.commit()


def cancel_leave(conn, leave_id: int, employee_id: int) -> None:
    """Angajatul își retrage o cerere care încă n-a început."""
    leave = conn.execute("SELECT * FROM leaves WHERE id = ? AND employee_id = ?", (leave_id, employee_id)).fetchone()
    if leave is None or leave["status"] not in ACTIVE_LEAVE:
        raise ValueError("Cererea nu poate fi retrasă.")
    if date.fromisoformat(leave["start"]) <= today():
        raise ValueError("Concediul a început deja; vorbește cu șeful.")
    employee = _employee(conn, employee_id)
    conn.execute("UPDATE leaves SET status = 'anulat', decided_by = ?, decided_at = ? WHERE id = ?", (employee["name"], db.now(), leave_id))
    period = f"{fmt_date(leave['start'])} – {fmt_date(leave['end'])}"
    db.log(conn, "om", "concediu", f"{employee['name']} și-a retras cererea de concediu ({period}).", "/concedii")
    notify_who(conn, _manager_name(conn, employee), f"{employee['name']} și-a retras concediul ({period}).", "/calendar")
    conn.commit()


# ==== PLECARE =======================================================================================================

def register_exit(conn, employee_id: int, reason: str, notified: date, last_day: date, by: str) -> rules.ExitSettlement:
    if reason not in rules.EXIT_REASONS:
        raise ValueError("Motiv necunoscut.")
    if last_day < notified:
        raise ValueError("Ultima zi nu poate fi înainte de data anunțării.")
    employee = _employee(conn, employee_id)
    if employee["status"] in ("pleacă", "plecat"):
        raise ValueError("Plecarea acestui angajat e deja înregistrată.")
    if employee["name"] == settings().company["director"]:
        raise ValueError("Plecarea directoarei nu se înregistrează din aplicație.")
    boss = _manager_name(conn, employee)
    director = settings().company["director"]
    used = used_days(conn, employee_id, last_day.year)
    hire_date = date.fromisoformat(employee["hire_date"])
    result = rules.exit_settlement(reason, notified, last_day, employee["salary"], hire_date, used)
    conn.execute("UPDATE employees SET status = 'pleacă', exit_reason = ?, notified_on = ?, last_day = ? WHERE id = ?",
                 (reason, notified.isoformat(), last_day.isoformat(), employee_id))
    label, basis = rules.EXIT_REASONS[reason]
    cancelled = conn.execute("SELECT id FROM leaves WHERE employee_id = ? AND start > ? AND status IN (?, ?, ?)",
                             (employee_id, last_day.isoformat(), *ACTIVE_LEAVE)).fetchall()
    for c in cancelled:
        conn.execute("UPDATE leaves SET status = 'anulat', decided_by = 'aplicația', decided_at = ? WHERE id = ?", (db.now(), c["id"]))
    db.log(conn, "om", "plecare", f"{by} a înregistrat plecarea lui {employee['name']} ({label.lower()}), ultima zi {fmt_date(last_day)}.",
           f"/angajati/{employee_id}")

    order_no = db.next_number(conn, "personal", today().year)
    values = {"numar": order_no, "angajat": employee["name"], "functie": employee["position"], "departament": employee["department"],
              "ultima_zi": fmt_date(last_day), "motiv": label.lower(), "temei": basis, "zile_nefolosite": result.unused_days,
              "an": last_day.year, "luni": result.worked_months, "cuvenite": result.earned_days, "folosite": result.used_days,
              "salariu": money(employee["salary"]), "pe_zi": money(result.daily_rate), "compensatie": money(result.compensation), "sef": boss}
    db.document(conn, "ordin", f"Ordin nr. {order_no} de încetare – {employee['name']}", render("ordin_incetare", **values),
                employee_id=employee_id, number=order_no)
    db.document(conn, "calcul", f"Calculul final – {employee['name']}", render("calcul_final", **values), employee_id=employee_id)
    years = (last_day - hire_date).days / 365.25
    questions, source = ai.exit_questions(employee["position"], label.lower(), years)
    db.document(conn, "plecare", f"Discuția de plecare – {employee['name']}",
                render("discutie_plecare", **values, sursa=source, intrebari="\n".join(f"{i}. {q}" for i, q in enumerate(questions, 1))),
                employee_id=employee_id)

    due = last_day.isoformat()
    assign(conn, employee_id, "plecare", "Ordinul de încetare, calculul final și întrebările pentru discuție pregătite", "auto", done=True)
    assign(conn, employee_id, "plecare", "Blocarea contului și a accesului (se face automat după ultima zi)", "auto", "aplicația", due)
    assign(conn, employee_id, "plecare", "Preia laptopul, cheile și cardul de acces", "om", boss, due)
    assign(conn, employee_id, "plecare", f"Plata finală, cu {result.unused_days} zile de concediu compensate", "om", "Contabilitatea", due)
    assign(conn, employee_id, "plecare", "Semnează ordinul de încetare și eliberează documentele", "om", director, due)
    assign(conn, employee_id, "plecare", "Discuția de plecare (întrebările sunt pregătite)", "om", boss, due)
    if not result.notice_ok:
        assign(conn, employee_id, "plecare", "Decide dacă accepți plecarea înainte de termenul de preaviz", "om", director, notified.isoformat())
    if cancelled:
        db.log(conn, "auto", "concediu", f"Concediile lui {employee['name']} de după ultima zi de lucru ({len(cancelled)}) au fost anulate.",
               f"/angajati/{employee_id}")
    db.log(conn, "auto", "plecare",
           f"Pentru plecarea lui {employee['name']}: ordinul nr. {order_no}, calculul final ({result.unused_days} zile nefolosite, "
           f"aprox. {money(result.compensation)} lei) și întrebările pentru discuție generate; blocarea contului programată; "
           f"{4 + (0 if result.notice_ok else 1)} sarcini date oamenilor. {result.notice_note}", f"/angajati/{employee_id}")
    conn.commit()
    return result


def save_exit_notes(conn, employee_id: int, category: str, notes: str, by: str) -> None:
    if category not in rules.EXIT_CATEGORIES:
        raise ValueError("Alege motivul principal.")
    employee = _employee(conn, employee_id)
    conn.execute("UPDATE employees SET exit_category = ?, exit_notes = ? WHERE id = ?", (category, notes.strip(), employee_id))
    task = conn.execute("SELECT id FROM tasks WHERE employee_id = ? AND title LIKE 'Discuția de plecare%' AND done = 0",
                        (employee_id,)).fetchone()
    if task:
        conn.execute("UPDATE tasks SET done = 1, done_at = ? WHERE id = ?", (db.now(), task["id"]))
    db.log(conn, "om", "plecare", f"{by} a notat discuția de plecare cu {employee['name']}.", f"/angajati/{employee_id}")
    conn.commit()


# ==== SARCINI ȘI LUCRURI PROGRAMATE ===============================================================================

def complete_task(conn, task_id: int, by: str) -> None:
    t = conn.execute("SELECT t.*, e.name FROM tasks t LEFT JOIN employees e ON e.id = t.employee_id WHERE t.id = ?", (task_id,)).fetchone()
    if t is None or t["owner"] != "om":
        raise ValueError("Sarcina nu există sau o face aplicația.")
    conn.execute("UPDATE tasks SET done = 1, done_at = ? WHERE id = ?", (db.now(), task_id))
    db.log(conn, "om", t["process"], f"{by}: „{t['title']}” – gata ({t['name']}).", f"/angajati/{t['employee_id']}")
    conn.commit()


def run_scheduled(conn) -> None:
    """Ce face aplicația singură în fiecare zi: începuturi, blocări de cont, plecări, amintiri, ștergerea datelor vechi."""
    day = today().isoformat()
    for e in conn.execute("SELECT * FROM employees WHERE status = 'nou' AND hire_date <= ?", (day,)).fetchall():
        conn.execute("UPDATE employees SET status = 'activ' WHERE id = ?", (e["id"],))
        db.log(conn, "auto", "angajare", f"{e['name']} a început lucrul; e trecut la angajați activi.", f"/angajati/{e['id']}")
    for e in conn.execute("SELECT * FROM employees WHERE status = 'pleacă' AND last_day < ?", (day,)).fetchall():
        conn.execute("UPDATE employees SET status = 'plecat' WHERE id = ?", (e["id"],))
        conn.execute("UPDATE users SET active = 0 WHERE employee_id = ?", (e["id"],))
        conn.execute("UPDATE tasks SET done = 1, done_at = ? WHERE employee_id = ? AND owner = 'auto' AND done = 0", (db.now(), e["id"]))
        db.log(conn, "auto", "plecare", f"{e['name']} a plecat din firmă: contul și accesul sunt blocate, fișa e arhivată.", f"/angajati/{e['id']}")
    for t in conn.execute("SELECT t.*, e.name FROM tasks t JOIN employees e ON e.id = t.employee_id "
                          "WHERE t.owner = 'om' AND t.done = 0 AND t.reminded = 0 AND t.due < ?", (day,)).fetchall():
        notify_who(conn, t["who"], f"Amintire: „{t['title']}” ({t['name']}) trebuia gata pe {fmt_date(t['due'])}.", f"/angajati/{t['employee_id']}")
        conn.execute("UPDATE tasks SET reminded = 1 WHERE id = ?", (t["id"],))
    months = settings().keep_candidates_months
    limit = (today() - timedelta(days=round(months * 30.4))).isoformat()
    old = conn.execute("SELECT id FROM candidates WHERE status = 'respins' AND decided_at < ?", (limit,)).fetchall()
    for c in old:
        conn.execute("DELETE FROM documents WHERE candidate_id = ?", (c["id"],))
        conn.execute("DELETE FROM candidates WHERE id = ?", (c["id"],))
    if old:
        db.log(conn, "auto", "date personale", f"Datele a {len(old)} candidați respinși acum peste {months} luni au fost șterse.")
    conn.commit()


def waiting_for_people(conn, viewer: dict | None = None) -> list[dict]:
    """Tot ce așteaptă o decizie sau o acțiune de la un om. Cu viewer: doar ce îl privește pe el."""
    role = viewer["role"] if viewer else "director"
    me = viewer["person"] if viewer else None
    items = []
    leave_sql = ("SELECT l.*, e.name, e.manager_id FROM leaves l JOIN employees e ON e.id = l.employee_id WHERE l.status = 'la șef'")
    for lv in conn.execute(leave_sql + " ORDER BY l.start").fetchall():
        if role == "director" or (me and lv["manager_id"] == me["id"]):
            items.append({"kind": "concediu", "title": f"Aprobă sau respinge concediul lui {lv['name']}",
                          "detail": f"{fmt_date(lv['start'])} – {fmt_date(lv['end'])}, {lv['days']} zile. " +
                                    " ".join(json.loads(lv["reasons"] or "[]")),
                          "due": lv["start"], "link": "/concedii", "who": _manager_name(conn, _employee(conn, lv["employee_id"]))})
    for c in conn.execute("SELECT c.*, j.title, j.manager_id FROM candidates c JOIN jobs j ON j.id = c.job_id "
                          "WHERE c.status IN ('evaluat', 'invitat') ORDER BY c.score DESC").fetchall():
        if role == "director" or (me and c["manager_id"] == me["id"]):
            detail = (f"{c['title']}: interviu pe {c['interview_at'][8:10]}.{c['interview_at'][5:7]}, ora {c['interview_at'][11:]}."
                      if c["status"] == "invitat" and c["interview_at"] else f"{c['title']}: aplicația recomandă „{c['recommendation']}”.")
            items.append({"kind": "angajare", "title": f"Decide pentru candidatul {c['name']} ({c['score']}/100)", "detail": detail,
                          "due": (c["interview_at"] or "")[:10] or None, "link": f"/angajari/{c['job_id']}?c={c['id']}", "who": "Directoarea sau șeful"})
    for t in conn.execute("SELECT t.*, e.name FROM tasks t JOIN employees e ON e.id = t.employee_id "
                          "WHERE t.owner = 'om' AND t.done = 0 ORDER BY t.due").fetchall():
        if role == "director" or (me and me["id"] in _who_ids(conn, t["who"])):
            items.append({"kind": t["process"], "title": t["title"], "detail": t["name"], "due": t["due"],
                          "link": f"/angajati/{t['employee_id']}", "who": t["who"], "task_id": t["id"],
                          "late": bool(t["due"] and t["due"] < today().isoformat())})
    return items


def _who_ids(conn, who):
    from .notify import recipients
    return recipients(conn, who)
