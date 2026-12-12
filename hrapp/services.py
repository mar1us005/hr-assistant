"""Procesele de HR: angajare, concediu, plecare. Fiecare funcție face tot ce se poate face automat
și lasă pentru om doar decizia, semnătura sau lucrul fizic (un laptop predat, o discuție)."""
from __future__ import annotations

import json
from datetime import date, timedelta

from . import ai, db, rules
from .config import settings, today
from .documents import fmt_date, money, render, split_email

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


def _email(conn, kind: str, template: str, recipient: str, employee_id=None, candidate_id=None, **values) -> int:
    subject, body = split_email(render(template, **values))
    return db.document(conn, kind, subject, body, employee_id=employee_id, candidate_id=candidate_id, recipient=recipient)


# ==== ANGAJARE ======================================================================================================

def requirements(job) -> list[str]:
    return [line.strip("-• ").strip() for line in job["requirements"].splitlines() if line.strip("-• ").strip()]


def add_candidate(conn, job_id: int, name: str, email: str, phone: str, cv_text: str) -> int:
    job = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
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
    cur = conn.execute(
        "INSERT INTO candidates (job_id, name, email, phone, cv_text, score, summary, strengths, gaps, questions, ai_mode, "
        "recommendation, status, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'evaluat', ?)",
        (job_id, name.strip(), email.strip(), phone.strip(), cv_text, result.score, result.summary,
         json.dumps(result.strengths, ensure_ascii=False), json.dumps(result.gaps, ensure_ascii=False),
         json.dumps(result.questions, ensure_ascii=False), result.mode + ("; " + "; ".join(result.warnings) if result.warnings else ""),
         recommendation, db.now()))
    candidate_id = cur.lastrowid
    db.log(conn, "auto", "angajare", f"CV-ul lui {name} evaluat ({result.mode}): {result.score}/100, recomandare: {recommendation}.",
           f"/angajari/{job_id}?c={candidate_id}")
    conn.commit()
    return candidate_id


def invite(conn, candidate_id: int, by: str) -> None:
    c = conn.execute("SELECT c.*, j.title AS job FROM candidates c JOIN jobs j ON j.id = c.job_id WHERE c.id = ?", (candidate_id,)).fetchone()
    conn.execute("UPDATE candidates SET status = 'invitat', decided_at = ? WHERE id = ?", (db.now(), candidate_id))
    _email(conn, "email", "email_invitatie", c["email"], candidate_id=candidate_id, candidat=c["name"], job=c["job"])
    db.log(conn, "om", "angajare", f"{by} a decis să-l invite pe {c['name']} la interviu.", f"/angajari/{c['job_id']}?c={candidate_id}")
    db.log(conn, "auto", "angajare", f"Invitația la interviu a fost scrisă și trimisă lui {c['name']}.", "/documente?tip=email")
    conn.commit()


def reject(conn, candidate_id: int, by: str, automatic: bool = False) -> None:
    c = conn.execute("SELECT c.*, j.title AS job FROM candidates c JOIN jobs j ON j.id = c.job_id WHERE c.id = ?", (candidate_id,)).fetchone()
    conn.execute("UPDATE candidates SET status = 'respins', decided_at = ? WHERE id = ?", (db.now(), candidate_id))
    _email(conn, "email", "email_refuz", c["email"], candidate_id=candidate_id, candidat=c["name"], job=c["job"],
           luni=settings().keep_candidates_months)
    if not automatic:
        db.log(conn, "om", "angajare", f"{by} l-a respins pe {c['name']}.", f"/angajari/{c['job_id']}?c={candidate_id}")
    db.log(conn, "auto", "angajare", f"Răspunsul politicos de refuz a fost trimis lui {c['name']}.", "/documente?tip=email")
    conn.commit()


def hire(conn, candidate_id: int, start: date, salary: float, idnp: str, by: str) -> int:
    c = conn.execute("SELECT * FROM candidates WHERE id = ?", (candidate_id,)).fetchone()
    job = conn.execute("SELECT * FROM jobs WHERE id = ?", (c["job_id"],)).fetchone()
    if not (len(idnp) == 13 and idnp.isdigit()):
        raise ValueError("IDNP-ul trebuie să aibă 13 cifre.")
    if start < today():
        raise ValueError("Data începerii nu poate fi în trecut.")
    cur = conn.execute(
        "INSERT INTO employees (name, email, phone, idnp, position, department, manager_id, salary, hire_date, status, candidate_id) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'nou', ?)",
        (c["name"], c["email"], c["phone"], idnp, job["title"], job["department"], job["manager_id"], salary, start.isoformat(), candidate_id))
    employee_id = cur.lastrowid
    employee = _employee(conn, employee_id)
    boss = _manager_name(conn, employee)
    conn.execute("UPDATE candidates SET status = 'angajat', decided_at = ? WHERE id = ?", (db.now(), candidate_id))
    conn.execute("UPDATE jobs SET status = 'ocupat' WHERE id = ?", (job["id"],))
    db.log(conn, "om", "angajare", f"{by} a decis angajarea lui {c['name']} ca {job['title']}, din {fmt_date(start)}.", f"/angajati/{employee_id}")

    values = dict(numar=employee_id, angajat=c["name"], idnp=idnp, functie=job["title"], departament=job["department"],
                  data_start=fmt_date(start), salariu=money(salary), sef=boss, zile_concediu=settings().leave_per_year)
    db.document(conn, "contract", f"Contract individual de muncă – {c['name']}", render("contract", **values), employee_id=employee_id)
    db.document(conn, "ordin", f"Ordin de angajare – {c['name']}", render("ordin_angajare", **values), employee_id=employee_id)
    day_before = rules.previous_workday(start)
    db.document(conn, "plan", f"Planul primelor zile – {c['name']}",
                render("plan_prima_zi", **values, ziua_dinainte=fmt_date(day_before), data_30=fmt_date(start + timedelta(days=30))),
                employee_id=employee_id)
    _email(conn, "email", "email_bun_venit", c["email"], employee_id=employee_id, **values)

    db.task(conn, employee_id, "angajare", "Fișa angajatului, contractul și ordinul pregătite", "auto", done=True)
    db.task(conn, employee_id, "angajare", "Emailul de bun venit trimis, cu planul primei zile", "auto", done=True)
    db.task(conn, employee_id, "angajare", "Pregătește laptopul, emailul și accesul în programe", "om", boss, day_before.isoformat())
    db.task(conn, employee_id, "angajare", "Semnează contractul și ordinul de angajare", "om", settings().company["director"], start.isoformat())
    db.task(conn, employee_id, "angajare", "Instruirea de securitate și sănătate în muncă", "om", boss, start.isoformat())
    db.task(conn, employee_id, "angajare", "Discuția de după 30 de zile (aplicația amintește singură)", "om", boss,
            (start + timedelta(days=30)).isoformat())
    db.log(conn, "auto", "angajare",
           f"Pentru {c['name']}: fișa, contractul, ordinul și planul primelor zile generate; email de bun venit trimis; "
           f"4 sarcini date oamenilor, cu termen.", f"/angajati/{employee_id}")

    others = conn.execute("SELECT id FROM candidates WHERE job_id = ? AND id != ? AND status IN ('evaluat', 'invitat', 'nou')",
                          (job["id"], candidate_id)).fetchall()
    for other in others:
        reject(conn, other["id"], by, automatic=True)
    if others:
        db.log(conn, "auto", "angajare", f"Postul „{job['title']}” s-a închis; ceilalți {len(others)} candidați au primit răspuns.",
               f"/angajari/{job['id']}")
    conn.commit()
    return employee_id


# ==== CONCEDII ======================================================================================================

def used_days(conn, employee_id: int, year: int, exclude: int | None = None) -> int:
    row = conn.execute(
        "SELECT COALESCE(SUM(days), 0) FROM leaves WHERE employee_id = ? AND kind = 'odihnă' AND status IN ('aprobat automat', 'aprobat', 'la șef') "
        "AND substr(start, 1, 4) = ? AND id != ?", (employee_id, str(year), exclude or 0)).fetchone()
    return int(row[0])


def balance(conn, employee_id: int, year: int | None = None) -> dict:
    employee = _employee(conn, employee_id)
    year = year or today().year
    entitled = rules.entitled_days(date.fromisoformat(employee["hire_date"]), year)
    used = used_days(conn, employee_id, year)
    return {"year": year, "entitled": entitled, "used": used, "left": max(entitled - used, 0)}


def colleagues_away(conn, employee, start: date, end: date, exclude_leave: int | None = None) -> list[str]:
    rows = conn.execute(
        "SELECT e.name, l.start, l.end FROM leaves l JOIN employees e ON e.id = l.employee_id "
        "WHERE e.department = ? AND e.id != ? AND l.status IN ('aprobat automat', 'aprobat', 'la șef') AND l.id != ?",
        (employee["department"], employee["id"], exclude_leave or 0)).fetchall()
    names = [r["name"] for r in rows if rules.overlaps(start, end, date.fromisoformat(r["start"]), date.fromisoformat(r["end"]))]
    return sorted(set(names))


def request_leave(conn, employee_id: int, kind: str, start: date, end: date, note: str = "") -> int:
    if kind not in rules.LEAVE_KINDS:
        raise ValueError("Tip de concediu necunoscut.")
    if start < today():
        raise ValueError("Concediul nu poate începe în trecut.")
    employee = _employee(conn, employee_id)
    year_balance = balance(conn, employee_id, start.year)["left"]
    away = colleagues_away(conn, employee, start, end)
    decision = rules.decide_leave(kind, start, end, today(), year_balance, away)
    status = "aprobat automat" if decision.auto_approve else "la șef"
    cur = conn.execute(
        "INSERT INTO leaves (employee_id, kind, start, end, days, note, status, checks, reasons, created_at, decided_by, decided_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (employee_id, kind, start.isoformat(), end.isoformat(), decision.days, note, status,
         json.dumps(decision.checks, ensure_ascii=False), json.dumps(decision.reasons, ensure_ascii=False), db.now(),
         "aplicația" if decision.auto_approve else None, db.now() if decision.auto_approve else None))
    leave_id = cur.lastrowid
    period = f"{fmt_date(start)} – {fmt_date(end)}"
    db.log(conn, "om", "concediu", f"{employee['name']} a cerut {rules.LEAVE_KINDS[kind].lower()}: {period} ({decision.days} zile).", "/concedii")
    if decision.auto_approve:
        _leave_order(conn, leave_id)
        db.log(conn, "auto", "concediu",
               f"Concediul lui {employee['name']} ({period}) a fost aprobat automat: toate verificările sunt în regulă. Ordinul e generat.",
               "/concedii")
    else:
        db.log(conn, "auto", "concediu", f"Cererea lui {employee['name']} a fost trimisă la {_manager_name(conn, employee)}: "
               + " ".join(decision.reasons), "/concedii")
    conn.commit()
    return leave_id


def _leave_order(conn, leave_id: int) -> None:
    leave = conn.execute("SELECT * FROM leaves WHERE id = ?", (leave_id,)).fetchone()
    employee = _employee(conn, leave["employee_id"])
    body = render("ordin_concediu", numar=leave_id, angajat=employee["name"], functie=employee["position"],
                  tip_concediu=rules.LEAVE_KINDS[leave["kind"]].lower(), zile=leave["days"],
                  de_la=fmt_date(leave["start"]), pana_la=fmt_date(leave["end"]))
    db.document(conn, "ordin", f"Ordin de concediu – {employee['name']}, {fmt_date(leave['start'])}", body, employee_id=employee["id"])


def decide(conn, leave_id: int, approve: bool, by: str, comment: str = "") -> None:
    leave = conn.execute("SELECT * FROM leaves WHERE id = ?", (leave_id,)).fetchone()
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
        _leave_order(conn, leave_id)
        db.log(conn, "auto", "concediu", f"Ordinul de concediu pentru {employee['name']} e generat; {employee['name']} a fost anunțat.", "/documente")
    else:
        db.log(conn, "auto", "concediu", f"{employee['name']} a fost anunțat că cererea a fost respinsă.", "/concedii")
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
    boss = _manager_name(conn, employee)
    used = used_days(conn, employee_id, last_day.year)
    hire_date = date.fromisoformat(employee["hire_date"])
    result = rules.exit_settlement(reason, notified, last_day, employee["salary"], hire_date, used)
    conn.execute("UPDATE employees SET status = 'pleacă', exit_reason = ?, notified_on = ?, last_day = ? WHERE id = ?",
                 (reason, notified.isoformat(), last_day.isoformat(), employee_id))
    label, basis = rules.EXIT_REASONS[reason]
    cancelled = conn.execute("SELECT id, start, end FROM leaves WHERE employee_id = ? AND start > ? AND status IN ('aprobat', 'aprobat automat', 'la șef')",
                             (employee_id, last_day.isoformat())).fetchall()
    for c in cancelled:
        conn.execute("UPDATE leaves SET status = 'anulat', decided_by = 'aplicația', decided_at = ? WHERE id = ?", (db.now(), c["id"]))
    db.log(conn, "om", "plecare", f"{by} a înregistrat plecarea lui {employee['name']} ({label.lower()}), ultima zi {fmt_date(last_day)}.",
           f"/angajati/{employee_id}")

    values = dict(numar=employee_id, angajat=employee["name"], functie=employee["position"], departament=employee["department"],
                  ultima_zi=fmt_date(last_day), motiv=label.lower(), temei=basis, zile_nefolosite=result.unused_days,
                  an=last_day.year, luni=result.worked_months, cuvenite=result.earned_days, folosite=result.used_days,
                  salariu=money(employee["salary"]), pe_zi=money(result.daily_rate), compensatie=money(result.compensation), sef=boss)
    db.document(conn, "ordin", f"Ordin de încetare – {employee['name']}", render("ordin_incetare", **values), employee_id=employee_id)
    db.document(conn, "calcul", f"Calculul final – {employee['name']}", render("calcul_final", **values), employee_id=employee_id)
    years = (last_day - hire_date).days / 365.25
    questions, source = ai.exit_questions(employee["position"], label.lower(), years)
    db.document(conn, "plecare", f"Discuția de plecare – {employee['name']}",
                render("discutie_plecare", **values, sursa=source, intrebari="\n".join(f"{i}. {q}" for i, q in enumerate(questions, 1))),
                employee_id=employee_id)

    company = settings().company
    db.task(conn, employee_id, "plecare", "Ordinul de încetare, calculul final și întrebările pentru discuție pregătite", "auto", done=True)
    db.task(conn, employee_id, "plecare", "Blocarea conturilor și a accesului (se face automat în ultima zi)", "auto", "aplicația", last_day.isoformat())
    db.task(conn, employee_id, "plecare", "Preia laptopul, cheile și cardul de acces", "om", boss, last_day.isoformat())
    db.task(conn, employee_id, "plecare", f"Plata finală, cu {result.unused_days} zile de concediu compensate", "om", "Contabilitatea", last_day.isoformat())
    db.task(conn, employee_id, "plecare", "Semnează ordinul de încetare și eliberează documentele", "om", company["director"], last_day.isoformat())
    db.task(conn, employee_id, "plecare", "Discuția de plecare (întrebările sunt pregătite)", "om", boss, last_day.isoformat())
    if not result.notice_ok:
        db.task(conn, employee_id, "plecare", "Decide dacă accepți plecarea înainte de termenul de preaviz", "om", company["director"],
                notified.isoformat())
    if cancelled:
        db.log(conn, "auto", "concediu", f"{len(cancelled)} concediu(i) al(e) lui {employee['name']} de după ultima zi de lucru au fost anulate.",
               f"/angajati/{employee_id}")
    db.log(conn, "auto", "plecare",
           f"Pentru plecarea lui {employee['name']}: ordinul de încetare, calculul final ({result.unused_days} zile nefolosite, "
           f"aprox. {money(result.compensation)} lei) și întrebările pentru discuție generate; blocarea conturilor programată; "
           f"{4 + (0 if result.notice_ok else 1)} sarcini date oamenilor. {result.notice_note}", f"/angajati/{employee_id}")
    conn.commit()
    return result


# ==== SARCINI ȘI LUCRURI PROGRAMATE ===============================================================================

def complete_task(conn, task_id: int, by: str) -> None:
    t = conn.execute("SELECT t.*, e.name FROM tasks t LEFT JOIN employees e ON e.id = t.employee_id WHERE t.id = ?", (task_id,)).fetchone()
    conn.execute("UPDATE tasks SET done = 1, done_at = ? WHERE id = ?", (db.now(), task_id))
    db.log(conn, "om", t["process"], f"{by}: „{t['title']}” – gata ({t['name']}).", f"/angajati/{t['employee_id']}")
    conn.commit()


def run_scheduled(conn) -> None:
    """Ce face aplicația singură în fiecare zi: începuturi, blocări de conturi, plecări încheiate, ștergerea datelor vechi."""
    day = today().isoformat()
    for e in conn.execute("SELECT * FROM employees WHERE status = 'nou' AND hire_date <= ?", (day,)).fetchall():
        conn.execute("UPDATE employees SET status = 'activ' WHERE id = ?", (e["id"],))
        db.log(conn, "auto", "angajare", f"{e['name']} a început lucrul; e trecut la angajați activi.", f"/angajati/{e['id']}")
    for t in conn.execute("SELECT t.*, e.name FROM tasks t JOIN employees e ON e.id = t.employee_id "
                          "WHERE t.owner = 'auto' AND t.done = 0 AND t.due <= ?", (day,)).fetchall():
        conn.execute("UPDATE tasks SET done = 1, done_at = ? WHERE id = ?", (db.now(), t["id"]))
        db.log(conn, "auto", t["process"], f"{t['name']}: conturile și accesul au fost blocate.", f"/angajati/{t['employee_id']}")
    for e in conn.execute("SELECT * FROM employees WHERE status = 'pleacă' AND last_day < ?", (day,)).fetchall():
        conn.execute("UPDATE employees SET status = 'plecat' WHERE id = ?", (e["id"],))
        db.log(conn, "auto", "plecare", f"{e['name']} a plecat din firmă; fișa e arhivată.", f"/angajati/{e['id']}")
    months = settings().keep_candidates_months
    limit = (today() - timedelta(days=round(months * 30.4))).isoformat()
    old = conn.execute("SELECT id, name FROM candidates WHERE status = 'respins' AND decided_at < ?", (limit,)).fetchall()
    for c in old:
        conn.execute("DELETE FROM documents WHERE candidate_id = ?", (c["id"],))
        conn.execute("DELETE FROM candidates WHERE id = ?", (c["id"],))
    if old:
        db.log(conn, "auto", "date personale", f"Datele a {len(old)} candidați respinși acum peste {months} luni au fost șterse.")
    conn.commit()


def waiting_for_people(conn) -> list[dict]:
    """Tot ce așteaptă o decizie sau o acțiune de la un om, cu termen, în ordinea urgenței."""
    items = []
    for lv in conn.execute("SELECT l.*, e.name, e.department FROM leaves l JOIN employees e ON e.id = l.employee_id "
                           "WHERE l.status = 'la șef' ORDER BY l.start").fetchall():
        items.append({"kind": "concediu", "title": f"Aprobă sau respinge concediul lui {lv['name']}",
                      "detail": f"{fmt_date(lv['start'])} – {fmt_date(lv['end'])}, {lv['days']} zile. " + " ".join(json.loads(lv["reasons"] or "[]")),
                      "due": lv["start"], "link": "/concedii", "who": "Șeful de departament"})
    for c in conn.execute("SELECT c.*, j.title FROM candidates c JOIN jobs j ON j.id = c.job_id WHERE c.status = 'evaluat' "
                          "ORDER BY c.score DESC").fetchall():
        items.append({"kind": "angajare", "title": f"Decide pentru candidatul {c['name']} ({c['score']}/100)",
                      "detail": f"{c['title']}: aplicația recomandă „{c['recommendation']}”.", "due": None,
                      "link": f"/angajari/{c['job_id']}?c={c['id']}", "who": "Directorul sau șeful"})
    for t in conn.execute("SELECT t.*, e.name FROM tasks t JOIN employees e ON e.id = t.employee_id "
                          "WHERE t.owner = 'om' AND t.done = 0 ORDER BY t.due").fetchall():
        items.append({"kind": t["process"], "title": t["title"], "detail": t["name"], "due": t["due"],
                      "link": f"/angajati/{t['employee_id']}", "who": t["who"], "task_id": t["id"]})
    return items
