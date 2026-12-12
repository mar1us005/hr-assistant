import json
from datetime import date, datetime

import pytest

from hrapp import services


def test_candidates_are_scored_and_ranked_without_ai(conn):
    rows = conn.execute("SELECT name, score, recommendation, ai_mode FROM candidates ORDER BY score DESC").fetchall()
    assert [r["name"] for r in rows][0] == "Maria Cojocaru"
    assert rows[0]["recommendation"] == "invită la interviu" and rows[-1]["recommendation"] == "respinge"
    assert all(r["ai_mode"] == "Reguli, fără AI" for r in rows)


def test_hiring_creates_documents_tasks_and_answers_the_others(conn):
    maria = conn.execute("SELECT id FROM candidates WHERE name = 'Maria Cojocaru'").fetchone()["id"]
    services.invite(conn, maria, "Mihai Ceban", datetime(2027, 1, 5, 10, 0), "Sediul")
    employee_id, username, password = services.hire(conn, maria, date(2027, 1, 11), 13000, "2001234567890", "Elena Ciobanu")
    assert username == "maria.cojocaru" and len(password) == 10
    kinds = sorted(r["kind"] for r in conn.execute("SELECT kind FROM documents WHERE employee_id = ?", (employee_id,)))
    assert kinds == ["contract", "email", "ordin", "plan"]
    tasks = conn.execute("SELECT owner, done FROM tasks WHERE employee_id = ?", (employee_id,)).fetchall()
    assert sum(t["owner"] == "auto" and t["done"] for t in tasks) == 2 and sum(t["owner"] == "om" for t in tasks) == 4
    statuses = {r["name"]: r["status"] for r in conn.execute("SELECT name, status FROM candidates")}
    assert statuses == {"Maria Cojocaru": "angajat", "Sergiu Railean": "respins", "Natalia Guțu": "respins"}
    assert conn.execute("SELECT status FROM jobs WHERE id = 1").fetchone()["status"] == "ocupat"
    refusals = conn.execute("SELECT COUNT(*) FROM documents WHERE kind = 'email' AND title LIKE 'Răspuns%'").fetchone()[0]
    assert refusals == 2


def test_hiring_validates_the_idnp_and_the_date(conn):
    maria = conn.execute("SELECT id FROM candidates WHERE name = 'Maria Cojocaru'").fetchone()["id"]
    with pytest.raises(ValueError, match="13 cifre"):
        services.hire(conn, maria, date(2027, 1, 11), 13000, "123", "Elena")
    with pytest.raises(ValueError, match="trecut"):
        services.hire(conn, maria, date(2026, 1, 11), 13000, "2001234567890", "Elena")


def test_a_clean_leave_is_approved_and_gets_an_order(conn):
    cristina = conn.execute("SELECT id FROM employees WHERE name = 'Cristina Bivol'").fetchone()["id"]
    leave_id = services.request_leave(conn, cristina, "odihnă", date(2027, 1, 11), date(2027, 1, 15))
    leave = conn.execute("SELECT * FROM leaves WHERE id = ?", (leave_id,)).fetchone()
    assert leave["status"] == "aprobat automat" and leave["days"] == 5
    assert conn.execute("SELECT COUNT(*) FROM documents WHERE employee_id = ? AND kind = 'ordin'", (cristina,)).fetchone()[0] == 1


def test_an_overlapping_leave_goes_to_the_manager_who_decides(conn):
    vlad = conn.execute("SELECT id FROM employees WHERE name = 'Vlad Țurcanu'").fetchone()["id"]
    leave_id = services.request_leave(conn, vlad, "odihnă", date(2027, 1, 18), date(2027, 1, 22))
    leave = conn.execute("SELECT * FROM leaves WHERE id = ?", (leave_id,)).fetchone()
    assert leave["status"] == "la șef" and "Ana Grosu" in json.loads(leave["reasons"])[0]
    assert any("Vlad" in i["title"] for i in services.waiting_for_people(conn))
    services.decide(conn, leave_id, True, "Mihai Ceban")
    assert conn.execute("SELECT status FROM leaves WHERE id = ?", (leave_id,)).fetchone()["status"] == "aprobat"
    with pytest.raises(ValueError):
        services.decide(conn, leave_id, False, "Mihai Ceban")


def test_balance_counts_only_annual_leave_of_that_year(conn):
    ana = conn.execute("SELECT id FROM employees WHERE name = 'Ana Grosu'").fetchone()["id"]
    assert services.balance(conn, ana, 2026) == {"year": 2026, "entitled": 28, "used": 14, "left": 14}
    assert services.balance(conn, ana, 2027)["used"] == 7


def test_an_exit_prepares_everything_and_finishes_on_its_own(conn, monkeypatch):
    vlad = conn.execute("SELECT id FROM employees WHERE name = 'Vlad Țurcanu'").fetchone()["id"]
    result = services.register_exit(conn, vlad, "demisie", date(2026, 12, 14), date(2026, 12, 28), "Mihai Ceban")
    assert result.notice_ok and result.unused_days == 14
    kinds = sorted(r["kind"] for r in conn.execute("SELECT kind FROM documents WHERE employee_id = ?", (vlad,)))
    assert kinds == ["calcul", "ordin", "plecare"]
    with pytest.raises(ValueError, match="deja"):
        services.register_exit(conn, vlad, "demisie", date(2026, 12, 14), date(2026, 12, 28), "Mihai Ceban")
    monkeypatch.setenv("HR_TODAY", "2026-12-29")
    services.run_scheduled(conn)
    assert conn.execute("SELECT status FROM employees WHERE id = ?", (vlad,)).fetchone()["status"] == "plecat"
    blocked = conn.execute("SELECT done FROM tasks WHERE employee_id = ? AND title LIKE 'Blocarea%'", (vlad,)).fetchone()
    assert blocked["done"] == 1


def test_short_notice_adds_a_decision_for_the_director(conn):
    vlad = conn.execute("SELECT id FROM employees WHERE name = 'Vlad Țurcanu'").fetchone()["id"]
    result = services.register_exit(conn, vlad, "demisie", date(2026, 12, 14), date(2026, 12, 18), "Mihai Ceban")
    assert not result.notice_ok
    assert conn.execute("SELECT COUNT(*) FROM tasks WHERE employee_id = ? AND title LIKE 'Decide%'", (vlad,)).fetchone()[0] == 1


def test_old_rejected_candidates_are_deleted(conn, monkeypatch):
    sergiu = conn.execute("SELECT id FROM candidates WHERE name = 'Sergiu Railean'").fetchone()["id"]
    services.reject(conn, sergiu, "Mihai Ceban")
    conn.execute("UPDATE candidates SET decided_at = '2026-01-01 10:00' WHERE id = ?", (sergiu,))
    services.run_scheduled(conn)
    assert conn.execute("SELECT COUNT(*) FROM candidates WHERE id = ?", (sergiu,)).fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM documents WHERE candidate_id = ?", (sergiu,)).fetchone()[0] == 0


def test_leaves_after_the_last_day_are_cancelled(conn):
    vlad = conn.execute("SELECT id FROM employees WHERE name = 'Vlad Țurcanu'").fetchone()["id"]
    leave_id = services.request_leave(conn, vlad, "odihnă", date(2027, 2, 1), date(2027, 2, 5))
    services.register_exit(conn, vlad, "demisie", date(2026, 12, 14), date(2026, 12, 28), "Mihai Ceban")
    assert conn.execute("SELECT status FROM leaves WHERE id = ?", (leave_id,)).fetchone()["status"] == "anulat"
