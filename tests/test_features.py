import io
import json
from datetime import date, datetime

import pytest

from hrapp import assistant, db, importer, notify, reports, services, telegram_bot


def ids(conn, name):
    return conn.execute("SELECT id FROM employees WHERE name = ?", (name,)).fetchone()["id"]


def test_orders_get_consecutive_numbers_per_register(conn):
    services.request_leave(conn, ids(conn, "Cristina Bivol"), "odihnă", date(2027, 2, 1), date(2027, 2, 5))
    services.request_leave(conn, ids(conn, "Andrei Popa"), "odihnă", date(2027, 3, 1), date(2027, 3, 5))
    services.register_exit(conn, ids(conn, "Dan Moraru"), "demisie", date(2026, 12, 14), date(2026, 12, 28), "Victor Rusu")
    numbers = [r["number"] for r in conn.execute("SELECT number FROM documents WHERE kind = 'ordin' ORDER BY id")]
    assert numbers == ["1-c/2026", "2-c/2026", "1-p/2026"]


def test_assigned_tasks_and_decisions_notify_the_right_people(conn):
    vlad = ids(conn, "Vlad Țurcanu")
    services.request_leave(conn, vlad, "odihnă", date(2027, 1, 18), date(2027, 1, 22))
    mihai = ids(conn, "Mihai Ceban")
    assert conn.execute("SELECT COUNT(*) FROM notifications WHERE employee_id = ? AND text LIKE 'Ai de decis%'", (mihai,)).fetchone()[0] == 1
    services.register_exit(conn, vlad, "demisie", date(2026, 12, 14), date(2026, 12, 28), "Mihai Ceban")
    olga = ids(conn, "Olga Sârbu")
    assert conn.execute("SELECT COUNT(*) FROM notifications WHERE employee_id = ? AND text LIKE 'Sarcină nouă: Plata finală%'",
                        (olga,)).fetchone()[0] == 1


def test_overdue_tasks_get_one_reminder(conn, monkeypatch):
    services.register_exit(conn, ids(conn, "Vlad Țurcanu"), "demisie", date(2026, 12, 14), date(2026, 12, 28), "Mihai Ceban")
    monkeypatch.setenv("HR_TODAY", "2026-12-29")
    services.run_scheduled(conn)
    services.run_scheduled(conn)
    reminders = conn.execute("SELECT COUNT(*) FROM notifications WHERE text LIKE 'Amintire:%Preia laptopul%'").fetchone()[0]
    assert reminders == 1


def test_email_goes_out_when_smtp_is_configured(conn, monkeypatch):
    monkeypatch.setenv("SMTP_HOST", "smtp.test")
    monkeypatch.setenv("HR_SYNC_NOTIFY", "1")
    sent = []
    monkeypatch.setattr(notify, "send_email", lambda to, subject, body: sent.append((to, subject)) or True)
    services.request_leave(conn, ids(conn, "Cristina Bivol"), "odihnă", date(2027, 2, 1), date(2027, 2, 5))
    assert ("cristina.bivol@atelier-nord.md", "Asistent HR") in sent


def test_interview_invitation_with_calendar_file(conn):
    maria = conn.execute("SELECT id FROM candidates WHERE name = 'Maria Cojocaru'").fetchone()["id"]
    services.invite(conn, maria, "Mihai Ceban", datetime(2027, 1, 5, 10, 0), "Sediul")
    c = conn.execute("SELECT * FROM candidates WHERE id = ?", (maria,)).fetchone()
    assert c["status"] == "invitat" and c["interview_at"] == "2027-01-05 10:00"
    ics = conn.execute("SELECT body FROM documents WHERE candidate_id = ? AND kind = 'invitatie'", (maria,)).fetchone()["body"]
    assert "DTSTART;TZID=Europe/Chisinau:20270105T100000" in ics and "BEGIN:VEVENT" in ics
    with pytest.raises(ValueError, match="trecut"):
        services.invite(conn, maria, "Mihai", datetime(2020, 1, 1, 10, 0), "")


def test_closing_a_job_answers_waiting_candidates(conn):
    assert services.close_job(conn, 1, "Elena Ciobanu") == 3
    assert conn.execute("SELECT COUNT(*) FROM candidates WHERE status = 'respins'").fetchone()[0] == 3
    with pytest.raises(ValueError, match="închis"):
        services.add_candidate(conn, 1, "X", "x@x.md", "", "CV")
    services.reopen_job(conn, 1, "Elena Ciobanu")
    assert conn.execute("SELECT status FROM jobs WHERE id = 1").fetchone()["status"] == "deschis"


def test_job_ad_without_ai_uses_the_template(conn):
    doc_id = services.write_job_ad(conn, 1)
    body = conn.execute("SELECT body FROM documents WHERE id = ?", (doc_id,)).fetchone()["body"]
    assert "Operator suport clienți" in body and "română și rusă fluent" in body and "13 000,00" in body


def test_employee_edit_validates_and_logs(conn):
    dan = ids(conn, "Dan Moraru")
    services.update_employee(conn, dan, "Elena", name="Dan Moraru", email="dan@atelier-nord.md", phone="", idnp="",
                             position="Programator senior", department="IT", manager_id=ids(conn, "Victor Rusu"), salary=31000)
    row = conn.execute("SELECT position, salary, idnp FROM employees WHERE id = ?", (dan,)).fetchone()
    assert row["position"] == "Programator senior" and row["salary"] == 31000 and row["idnp"]
    with pytest.raises(ValueError, match="propriul șef"):
        services.update_employee(conn, dan, "Elena", name="Dan", email="d@x.md", position="P", department="IT", manager_id=dan, salary=1)


def test_exit_notes_close_the_conversation_task_and_feed_the_report(conn):
    vlad = ids(conn, "Vlad Țurcanu")
    services.register_exit(conn, vlad, "demisie", date(2026, 12, 14), date(2026, 12, 28), "Mihai Ceban")
    services.save_exit_notes(conn, vlad, "salariu", "A primit o ofertă mai bună.", "Mihai Ceban")
    task = conn.execute("SELECT done FROM tasks WHERE employee_id = ? AND title LIKE 'Discuția de plecare%'", (vlad,)).fetchone()
    assert task["done"] == 1
    data = assistant.exit_report(conn)
    assert data["counts"] == {"salariu": 1} and "ofertă" in data["notes"][0]


def test_reports_count_automation(conn):
    services.request_leave(conn, ids(conn, "Cristina Bivol"), "odihnă", date(2027, 2, 1), date(2027, 2, 5))
    r = reports.build(conn)
    # cele 4 concedii din istoric au fost aprobate de directoare, cel nou automat
    assert r["active"] == 10 and (r["auto_leaves"], r["manual_leaves"], r["auto_leave_share"]) == (1, 4, 20) and r["auto_actions"] > 0


def test_excel_import_creates_people_and_accounts_and_explains_errors(conn):
    from openpyxl import Workbook

    book = Workbook()
    sheet = book.active
    sheet.append(importer.COLUMNS)
    sheet.append(["Petru Nou", "petru@firma.md", "", "2000000000555", "Curier", "Logistică", "Elena Ciobanu", 11000, "2025-05-01"])
    sheet.append(["Fără Email", "", "", "", "Curier", "Logistică", "", 11000, "2025-05-01"])
    sheet.append(["Ana Dublă", "ana.grosu@atelier-nord.md", "", "", "Operator", "Suport", "", 13000, "2025-05-01"])
    buffer = io.BytesIO()
    book.save(buffer)
    report = importer.import_employees(conn, "angajati.xlsx", buffer.getvalue(), "Elena")
    assert report.added == ["Petru Nou"] and len(report.errors) == 1 and len(report.skipped) == 1
    assert report.accounts[0][1] == "petru.nou"
    assert conn.execute("SELECT manager_id FROM employees WHERE email = 'petru@firma.md'").fetchone()[0] == ids(conn, "Elena Ciobanu")


def test_csv_import_with_semicolons(conn):
    data = ("Nume;Email;Funcția;Departament;Salariu;Data angajării\nLia Test;lia@firma.md;Contabilă;Contabilitate;15 000;01.03.2025\n").encode()
    assert importer.import_employees(conn, "a.csv", data, "Elena").added == ["Lia Test"]


def test_telegram_bot_links_requests_and_lets_the_manager_decide(conn):
    vlad, mihai = ids(conn, "Vlad Țurcanu"), ids(conn, "Mihai Ceban")
    assert "Nu te cunosc" in telegram_bot.handle(conn, 111, "/zile")
    code = telegram_bot.link_code(conn, vlad)
    assert "Gata, Vlad" in telegram_bot.handle(conn, 111, f"/start {code}")
    assert "rămase" in telegram_bot.handle(conn, 111, "/zile")
    reply = telegram_bot.handle(conn, 111, "/concediu 18.01.2027 22.01.2027")
    assert "a ajuns la șef" in reply and "Ana Grosu" in reply
    telegram_bot.handle(conn, 222, f"/start {telegram_bot.link_code(conn, mihai)}")
    leave_id = conn.execute("SELECT id FROM leaves WHERE employee_id = ? AND status = 'la șef'", (vlad,)).fetchone()["id"]
    assert f"#{leave_id}" in telegram_bot.handle(conn, 222, "/deaprobat")
    assert "Nu găsesc" in telegram_bot.handle(conn, 111, f"/aproba {leave_id}")     # Vlad nu își poate aproba singur
    assert "Aprobat" in telegram_bot.handle(conn, 222, f"/aproba {leave_id}")
    assert "aprobat" in telegram_bot.handle(conn, 111, "/cereri")
    assert "mai ai" in telegram_bot.handle(conn, 111, "Câte zile mai am?")


def test_ask_hr_with_ai_sends_only_the_askers_data(conn, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "k")
    seen = {}

    def fake_post(url, body, headers):
        seen["prompt"] = body["messages"][1]["content"]
        return {"choices": [{"message": {"content": json.dumps({"answer": "Mai ai 14 zile."})}}]}

    from hrapp import ai
    monkeypatch.setattr(ai, "_post", fake_post)
    answer, source = assistant.ask(conn, ids(conn, "Ana Grosu"), "Câte zile mai am?")
    assert answer == "Mai ai 14 zile." and source.startswith("OpenRouter")
    assert "Ana Grosu" in seen["prompt"] and "Vlad Țurcanu" not in seen["prompt"] and "Regulamentul intern" in seen["prompt"]


def test_registry_survives_reconnect(tmp_path):
    path = tmp_path / "r.db"
    first = db.connect(path)
    db.next_number(first, "personal", 2027)
    first.commit()
    first.close()
    assert db.next_number(db.connect(path), "personal", 2027) == "2-p/2027"


def test_same_candidate_twice_is_not_duplicated(conn):
    from hrapp import services
    cv = "Experiență 2 ani suport clienți. Română și rusă fluent. CRM. Engleză de bază. Full-time."
    first = services.add_candidate(conn, 1, "Ion Test", "ion.test@example.com", "", cv)
    again = services.add_candidate(conn, 1, "Ion Test", "ION.test@example.com", "", cv + " Comunicare scrisă clară.")
    assert first == again
    assert conn.execute("SELECT COUNT(*) FROM candidates WHERE email LIKE 'ion.test%'").fetchone()[0] == 1


def test_word_cv_upload(tmp_path, monkeypatch):
    import io

    from docx import Document
    from fastapi.testclient import TestClient

    from hrapp.web import create_app
    monkeypatch.setenv("HR_DB", str(tmp_path / "w.db"))
    client = TestClient(create_app(str(tmp_path / "w.db")))
    client.post("/login/demo", data={"employee_id": "1"})
    doc = Document()
    for line in ["Doina Rusu", "doina.rusu@example.com", "2 ani suport clienți, CRM, română și rusă fluent, engleză de bază."]:
        doc.add_paragraph(line)
    buf = io.BytesIO()
    doc.save(buf)
    r = client.post("/angajari/1/candidati", files={"cv_files": ("doina.docx", buf.getvalue())})
    assert r.status_code == 200 and "Doina Rusu" in r.text
