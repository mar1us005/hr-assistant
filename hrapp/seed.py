"""Date de test: o firmă inventată. Toate numele, IDNP-urile și CV-urile sunt fictive."""
from __future__ import annotations

from datetime import date

from . import auth, db, services

EMPLOYEES = [
    # name, position, department, manager (index), salary, hire date
    ("Elena Ciobanu", "Directoare", "Administrație", None, 38000, "2019-03-01"),
    ("Victor Rusu", "Șef IT", "IT", 0, 32000, "2020-06-15"),
    ("Dan Moraru", "Programator", "IT", 1, 27000, "2022-09-01"),
    ("Irina Lungu", "Șefă vânzări", "Vânzări", 0, 30000, "2020-02-10"),
    ("Andrei Popa", "Manager vânzări", "Vânzări", 3, 18000, "2023-04-03"),
    ("Cristina Bivol", "Manager vânzări", "Vânzări", 3, 18000, "2024-01-15"),
    ("Mihai Ceban", "Șef suport clienți", "Suport clienți", 0, 24000, "2021-05-17"),
    ("Ana Grosu", "Operator suport clienți", "Suport clienți", 6, 13000, "2023-10-02"),
    ("Vlad Țurcanu", "Operator suport clienți", "Suport clienți", 6, 13000, "2022-03-14"),
    ("Olga Sârbu", "Contabilă", "Contabilitate", 0, 22000, "2021-01-11"),
]

SUPPORT_JOB = """Minim 1 an experiență în suport clienți sau vânzări
Română și rusă fluent, vorbit și scris
Lucru cu un sistem CRM
Comunicare scrisă clară, fără greșeli
Engleză de bază
Disponibilitate full-time, de luni până vineri"""

DEV_JOB = """Python sau JavaScript, cel puțin la nivel de proiecte proprii
Baze de date SQL
Git
Dorința de a învăța și de a lucra în echipă"""

CANDIDATES = [
    ("Maria Cojocaru", "maria.cojocaru@example.com", "+373 600 00 101",
     """Maria Cojocaru, Chișinău
Operator call-center, Telecom Plus SRL, 2023–prezent (2 ani): răspund la apelurile și emailurile clienților,
înregistrez solicitările în CRM (Bitrix24), rezolv reclamații și propun servicii suplimentare.
Limbi: română (maternă), rusă (fluent, vorbit și scris), engleză (nivel de bază, A2).
Studii: Colegiul de Comerț, specialitatea Marketing. Program: full-time.
Abilități: comunicare scrisă clară, răbdare cu clienții dificili, lucru cu Excel."""),
    ("Sergiu Railean", "sergiu.railean@example.com", "+373 600 00 102",
     """Sergiu Railean
Vânzător-consultant, magazin de electronice, 2024–2025 (1 an).
Limbi: română, rusă (conversațional).
Caut un loc de muncă part-time, seara, pe perioada studiilor."""),
    ("Natalia Guțu", "natalia.gutu@example.com", "+373 600 00 103",
     """Natalia Guțu
Administrator de birou, 2021–2024: corespondență, comenzi, lucru cu clienții la telefon.
Limbi: română, rusă fluent, engleză B1.
Folosesc Excel și 1C. Nu am lucrat cu CRM, dar învăț repede. Disponibilă full-time."""),
]


def ensure_users(conn) -> None:
    """Fiecare angajat activ are cont. În datele de test, parola tuturor e auth.DEMO_PASSWORD."""
    for e in conn.execute("SELECT id FROM employees WHERE status != 'plecat' AND id NOT IN (SELECT employee_id FROM users)").fetchall():
        auth.create_user(conn, e["id"], auth.DEMO_PASSWORD, must_change=False)
    conn.commit()


def seed(conn) -> None:
    if conn.execute("SELECT COUNT(*) FROM employees").fetchone()[0]:
        ensure_users(conn)
        return
    ids = []
    for i, (name, position, department, manager, salary, hired) in enumerate(EMPLOYEES):
        first, last = name.lower().replace("ț", "t").replace("ă", "a").replace("â", "a").split()
        cur = conn.execute(
            "INSERT INTO employees (name, email, phone, idnp, position, department, manager_id, salary, hire_date) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (name, f"{first}.{last}@atelier-nord.md", f"+373 690 00 {i + 1:03d}", f"2000000000{i + 1:03d}", position, department,
             ids[manager] if manager is not None else None, salary, hired))
        ids.append(cur.lastrowid)

    def add_leave(index, start, end, status="aprobat"):
        days = services.rules.leave_days(date.fromisoformat(start), date.fromisoformat(end))
        conn.execute("INSERT INTO leaves (employee_id, kind, start, end, days, status, checks, reasons, created_at, decided_by, decided_at) "
                     "VALUES (?, 'odihnă', ?, ?, ?, ?, '[]', '[]', ?, 'Elena Ciobanu', ?)",
                     (ids[index], start, end, days, status, db.now(), db.now()))

    add_leave(7, "2026-07-06", "2026-07-19")
    add_leave(8, "2026-08-03", "2026-08-16")
    add_leave(4, "2026-06-15", "2026-06-28")
    add_leave(7, "2027-01-18", "2027-01-24")      # Ana lipsește în ianuarie: o cerere suprapusă din același departament merge la șef

    created = db.now()
    support = conn.execute("INSERT INTO jobs (title, department, manager_id, requirements, salary, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                           ("Operator suport clienți", "Suport clienți", ids[6], SUPPORT_JOB, 13000, created)).lastrowid
    conn.execute("INSERT INTO jobs (title, department, manager_id, requirements, salary, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                 ("Programator junior", "IT", ids[1], DEV_JOB, 16000, created))
    conn.commit()
    ensure_users(conn)
    for name, email, phone, cv in CANDIDATES:
        services.add_candidate(conn, support, name, email, phone, cv)
    db.log(conn, "auto", "sistem", "Aplicația a pornit cu datele firmei de test Atelier Nord SRL.")
    conn.commit()
