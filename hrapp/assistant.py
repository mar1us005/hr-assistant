"""„Întreabă HR”: răspunde angajatului din datele lui și din regulamentul intern (sabloane/regulament.md).

Cu AI, întrebarea și contextul angajatului merg la modelul configurat; fără AI, răspund regulile pentru
întrebările frecvente. Contextul conține doar datele celui care întreabă: nimeni nu află nimic despre colegi."""
from __future__ import annotations

import re
import unicodedata
from datetime import date
from pathlib import Path

from . import ai, db, rules, services
from .config import settings, today
from .documents import fmt_date, money

RULEBOOK = Path(__file__).resolve().parent / "sabloane" / "regulament.md"

SYSTEM = (
    "Ești „Întreabă HR”, asistentul de resurse umane al firmei. Răspunzi scurt (2-5 propoziții), prietenos, în limba în care ți se "
    "scrie, DOAR din contextul primit: datele angajatului care întreabă și regulamentul intern. Dacă răspunsul nu e în context, "
    "spui sincer că nu știi și cui să se adreseze. Nu inventa reguli, sume sau date. Nu dai informații despre alți angajați. "
    "Pentru cereri (concediu etc.) explici unde se fac în aplicație. Răspunzi doar cu JSON."
)


def context(conn, employee_id: int) -> str:
    e = conn.execute("SELECT * FROM employees WHERE id = ?", (employee_id,)).fetchone()
    boss = services._manager_name(conn, e)
    year = today().year
    balances = [services.balance(conn, employee_id, y) for y in (year, year + 1)]
    leaves = conn.execute("SELECT * FROM leaves WHERE employee_id = ? ORDER BY start DESC LIMIT 8", (employee_id,)).fetchall()
    holidays = sorted(h for h in settings().holidays if h >= today())[:6]
    lines = [
        f"Azi: {fmt_date(today())}.",
        f"Angajatul: {e['name']}, {e['position']}, departamentul {e['department']}, angajat din {fmt_date(e['hire_date'])}. Șef direct: {boss}.",
        f"Salariul lui de funcție: {money(e['salary'])} lei.",
        *[f"Concediu de odihnă {b['year']}: {b['entitled']} zile cuvenite, {b['used']} folosite sau cerute, {b['left']} rămase." for b in balances],
        "Cererile lui de concediu: " + ("; ".join(
            f"{fmt_date(lv['start'])}-{fmt_date(lv['end'])}, {lv['days']} zile, {lv['kind']}, {lv['status']}" for lv in leaves) or "niciuna") + ".",
        "Următoarele sărbători nelucrătoare: " + ", ".join(fmt_date(h) for h in holidays) + ".",
    ]
    if e["status"] == "pleacă":
        lines.append(f"Pleacă din firmă; ultima zi: {fmt_date(e['last_day'])}.")
    return "\n".join(lines) + "\n\nRegulamentul intern:\n" + RULEBOOK.read_text(encoding="utf-8")


def _plain(text: str) -> str:
    text = unicodedata.normalize("NFKD", text.lower())
    return "".join(c for c in text if not unicodedata.combining(c))


def answer_with_rules(conn, employee_id: int, question: str) -> str:
    q = _plain(question)
    ru = bool(re.search("[\u0400-\u04FF]", question))
    tr = lambda ro_text, ru_text: ru_text if ru else ro_text  # noqa: E731
    e = conn.execute("SELECT * FROM employees WHERE id = ?", (employee_id,)).fetchone()
    boss = services._manager_name(conn, e)
    has = lambda *words: any(w in q for w in words)  # noqa: E731
    if has("medical", "bolnav", "boala", "больнич", "боле", "заболе"):
        return tr("Anunță-l pe șeful tău în prima zi, apoi cere „Concediu medical” la Concedii, pentru perioada din certificat. "
                  "Certificatul îl predai contabilității. Concediul medical nu scade din zilele tale de odihnă.",
                  "Сообщите руководителю в первый день, затем запросите «Больничный» в разделе Отпуска на период из больничного листа. "
                  "Больничный лист сдайте в бухгалтерию. Больничный не уменьшает дни отпуска.")
    if has("cate zile", "zile ramase", "mai am", "сколько дн", "осталось", "sold"):
        b = [services.balance(conn, employee_id, y) for y in (today().year, today().year + 1)]
        return " ".join(tr(f"În {x['year']} mai ai {x['left']} zile de concediu din {x['entitled']}.",
                           f"В {x['year']} у вас осталось {x['left']} дней отпуска из {x['entitled']}.") for x in b)
    if has("demisi", "plec din", "увол", "preaviz", "предупрежд"):
        n = settings().resignation_notice_days
        return tr(f"La demisie, preavizul e de {n} zile calendaristice. Zilele de concediu nefolosite se compensează în ultima zi "
                  "de lucru. Spune-i mai întâi șefului tău.",
                  f"При увольнении по собственному желанию нужно предупредить за {n} календарных дней. Неиспользованный отпуск "
                  "компенсируется в последний рабочий день. Сначала сообщите руководителю.")
    if has("sarbator", "zile libere", "праздник", "выходн"):
        days = ", ".join(fmt_date(d) for d in sorted(h for h in settings().holidays if h >= today())[:5])
        return tr(f"Următoarele zile libere: {days}.", f"Ближайшие праздничные дни: {days}.")
    if has("cum cer", "cerere", "concediu", "отпуск", "vacanta"):
        n = settings().leave_notice_days
        return tr(f"Intră la Concedii, alege tipul și perioada și trimite cererea. Dacă ai destule zile, ai cerut cu cel puțin {n} zile "
                  "înainte și nu lipsește altcineva din departament, se aprobă automat; altfel decide șeful.",
                  f"Откройте раздел Отпуска, выберите тип и период и отправьте заявку. Если дней хватает, заявка подана не менее чем за "
                  f"{n} дней и никого из отдела нет в это время, она одобряется автоматически; иначе решает руководитель.")
    if has("sef", "начальник", "руковод"):
        return tr(f"Șeful tău direct este {boss}.", f"Ваш непосредственный руководитель: {boss}.")
    if has("salari", "зарплат", "plata", "avans", "аванс"):
        return tr(f"Salariul tău de funcție e de {money(e['salary'])} lei și se plătește de două ori pe lună. Pentru certificate sau "
                  "întrebări despre calcul, scrie contabilității.",
                  f"Ваш должностной оклад: {money(e['salary'])} леев, выплачивается два раза в месяц. За справками и вопросами о "
                  "расчёте обращайтесь в бухгалтерию.")
    if has("program", "ora de", "график", "расписан"):
        return tr("Programul e de luni până vineri, 9:00-18:00, cu o oră de pauză.", "График: с понедельника по пятницу, 9:00-18:00, час перерыва.")
    director = settings().company["director"]
    return tr(f"Nu știu sigur. Întreabă-l pe șeful tău direct, {boss}, sau pe directoarea {director}. (Fără AI, răspund doar la "
              "întrebările frecvente: zile de concediu, cereri, concediu medical, demisie, sărbători, program.)",
              f"Не знаю точно. Спросите непосредственного руководителя ({boss}) или директора ({director}). (Без ИИ я отвечаю "
              "только на частые вопросы: остаток отпуска, заявки, больничный, увольнение, праздники, график.)")


def ask(conn, employee_id: int, question: str) -> tuple[str, str]:
    question = question.strip()[:800]
    if not question:
        raise ValueError("Scrie întrebarea.")
    found = ai.provider()
    answer, source = None, "reguli"
    if found:
        try:
            data = ai.ask_json(SYSTEM, f"Context:\n{context(conn, employee_id)}\n\nÎntrebarea: {question}\n\nJSON: {{\"answer\": \"...\"}}")
            answer, source = str(data["answer"]).strip(), ai.label(found)
        except Exception:  # noqa: BLE001
            answer = None
    if not answer:
        answer = answer_with_rules(conn, employee_id, question)
    now = db.now()
    conn.execute("INSERT INTO chat (employee_id, who, text, source, at) VALUES (?, 'om', ?, NULL, ?)", (employee_id, question, now))
    conn.execute("INSERT INTO chat (employee_id, who, text, source, at) VALUES (?, 'asistent', ?, ?, ?)", (employee_id, answer, source, now))
    conn.commit()
    return answer, source


def exit_report(conn) -> dict:
    rows = conn.execute("SELECT exit_category, exit_notes, exit_reason FROM employees WHERE status IN ('pleacă', 'plecat')").fetchall()
    counts: dict[str, int] = {}
    for r in rows:
        if r["exit_category"]:
            counts[r["exit_category"]] = counts.get(r["exit_category"], 0) + 1
    notes = [f"{rules.EXIT_CATEGORIES.get(r['exit_category'], '')}: {r['exit_notes']}" for r in rows if r["exit_notes"]]
    return {"total": len(rows), "counts": counts, "notes": notes}


def parse_date(text: str) -> date | None:
    """2027-02-01, 01.02.2027 sau 1.2.2027."""
    text = text.strip()
    match = re.fullmatch(r"(\d{4})-(\d{1,2})-(\d{1,2})", text) or None
    if match:
        return date(int(match[1]), int(match[2]), int(match[3]))
    match = re.fullmatch(r"(\d{1,2})[./](\d{1,2})[./](\d{4})", text)
    if match:
        return date(int(match[3]), int(match[2]), int(match[1]))
    return None
