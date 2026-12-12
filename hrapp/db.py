"""SQLite: un singur fișier, creat la prima pornire. Backup zilnic în folderul backups/."""
from __future__ import annotations

import json
import os
import sqlite3
from datetime import date, datetime, timedelta
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS employees (
    id INTEGER PRIMARY KEY, name TEXT NOT NULL, email TEXT NOT NULL, phone TEXT, idnp TEXT,
    position TEXT NOT NULL, department TEXT NOT NULL, manager_id INTEGER REFERENCES employees(id),
    salary REAL NOT NULL, hire_date TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'activ',
    exit_reason TEXT, notified_on TEXT, last_day TEXT, candidate_id INTEGER
);
CREATE TABLE IF NOT EXISTS jobs (
    id INTEGER PRIMARY KEY, title TEXT NOT NULL, department TEXT NOT NULL, manager_id INTEGER REFERENCES employees(id),
    requirements TEXT NOT NULL, salary REAL NOT NULL, status TEXT NOT NULL DEFAULT 'deschis', created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS candidates (
    id INTEGER PRIMARY KEY, job_id INTEGER NOT NULL REFERENCES jobs(id), name TEXT NOT NULL, email TEXT NOT NULL,
    phone TEXT, cv_text TEXT NOT NULL, score INTEGER, summary TEXT, strengths TEXT, gaps TEXT, questions TEXT,
    ai_mode TEXT, recommendation TEXT, status TEXT NOT NULL DEFAULT 'nou', created_at TEXT NOT NULL,
    decided_at TEXT
);
CREATE TABLE IF NOT EXISTS leaves (
    id INTEGER PRIMARY KEY, employee_id INTEGER NOT NULL REFERENCES employees(id), kind TEXT NOT NULL,
    start TEXT NOT NULL, end TEXT NOT NULL, days INTEGER NOT NULL, note TEXT, status TEXT NOT NULL,
    checks TEXT, reasons TEXT, created_at TEXT NOT NULL, decided_by TEXT, decided_at TEXT
);
CREATE TABLE IF NOT EXISTS tasks (
    id INTEGER PRIMARY KEY, employee_id INTEGER REFERENCES employees(id), process TEXT NOT NULL,
    title TEXT NOT NULL, owner TEXT NOT NULL, who TEXT, due TEXT, done INTEGER NOT NULL DEFAULT 0, done_at TEXT
);
CREATE TABLE IF NOT EXISTS documents (
    id INTEGER PRIMARY KEY, employee_id INTEGER REFERENCES employees(id), candidate_id INTEGER, kind TEXT NOT NULL,
    title TEXT NOT NULL, body TEXT NOT NULL, recipient TEXT, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS log (
    id INTEGER PRIMARY KEY, at TEXT NOT NULL, actor TEXT NOT NULL, process TEXT NOT NULL, text TEXT NOT NULL,
    link TEXT
);
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY, employee_id INTEGER NOT NULL UNIQUE REFERENCES employees(id), username TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL, lang TEXT NOT NULL DEFAULT 'ro', telegram_chat_id TEXT, telegram_code TEXT,
    must_change INTEGER NOT NULL DEFAULT 0, active INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS notifications (
    id INTEGER PRIMARY KEY, employee_id INTEGER NOT NULL REFERENCES employees(id), text TEXT NOT NULL, link TEXT,
    created_at TEXT NOT NULL, read INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS registry (
    kind TEXT NOT NULL, year INTEGER NOT NULL, last INTEGER NOT NULL, PRIMARY KEY (kind, year)
);
CREATE TABLE IF NOT EXISTS chat (
    id INTEGER PRIMARY KEY, employee_id INTEGER NOT NULL REFERENCES employees(id), who TEXT NOT NULL, text TEXT NOT NULL,
    source TEXT, at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_leaves_employee ON leaves(employee_id, start);
CREATE INDEX IF NOT EXISTS ix_tasks_employee ON tasks(employee_id, done);
CREATE INDEX IF NOT EXISTS ix_documents_employee ON documents(employee_id);
CREATE INDEX IF NOT EXISTS ix_notifications_employee ON notifications(employee_id, read);
"""

# Coloane adăugate după prima versiune: o bază de date veche se completează singură la pornire.
COLUMNS = {
    "documents": [("number", "TEXT"), ("job_id", "INTEGER")],
    "candidates": [("interview_at", "TEXT"), ("interview_place", "TEXT")],
    "employees": [("exit_category", "TEXT"), ("exit_notes", "TEXT")],
    "tasks": [("reminded", "INTEGER NOT NULL DEFAULT 0")],
}


def connect(path: str | os.PathLike | None = None) -> sqlite3.Connection:
    path = str(path or os.environ.get("HR_DB", "hr.db"))
    if path != ":memory:":
        Path(path).resolve().parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, check_same_thread=False, timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    if path != ":memory:":
        conn.execute("PRAGMA journal_mode = WAL")
    conn.executescript(SCHEMA)
    for table, columns in COLUMNS.items():
        existing = {row["name"] for row in conn.execute(f"PRAGMA table_info({table})")}
        for name, declaration in columns:
            if name not in existing:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {declaration}")
    conn.commit()
    return conn


def now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M")


def log(conn, actor: str, process: str, text: str, link: str | None = None) -> None:
    """actor: 'auto' = a făcut aplicația, 'om' = a făcut o persoană."""
    conn.execute("INSERT INTO log (at, actor, process, text, link) VALUES (?, ?, ?, ?, ?)",
                 (now(), actor, process, text, link))


def task(conn, employee_id, process: str, title: str, owner: str, who: str | None = None,
         due: str | None = None, done: bool = False) -> None:
    """owner: 'auto' (o face aplicația) sau 'om'; who = cine anume, ex. „Șeful de departament”."""
    conn.execute("INSERT INTO tasks (employee_id, process, title, owner, who, due, done, done_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                 (employee_id, process, title, owner, who, due, int(done), now() if done else None))


def document(conn, kind: str, title: str, body: str, employee_id=None, candidate_id=None, recipient=None,
             number: str | None = None, job_id=None) -> int:
    cur = conn.execute(
        "INSERT INTO documents (employee_id, candidate_id, kind, title, body, recipient, created_at, number, job_id) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (employee_id, candidate_id, kind, title, body, recipient, now(), number, job_id))
    return cur.lastrowid


REGISTERS = {"personal": "p", "concediu": "c", "contract": "CIM"}


def next_number(conn, register: str, year: int) -> str:
    """Numărul următor din registrul de ordine: consecutiv pe fiecare registru și an, ex. „3-p/2026”."""
    row = conn.execute("SELECT last FROM registry WHERE kind = ? AND year = ?", (register, year)).fetchone()
    number = (row["last"] if row else 0) + 1
    conn.execute("INSERT INTO registry (kind, year, last) VALUES (?, ?, ?) ON CONFLICT(kind, year) DO UPDATE SET last = excluded.last",
                 (register, year, number))
    return f"{number}-{REGISTERS[register]}/{year}"


def loads(value) -> list:
    return json.loads(value) if value else []


def backup(db_path: str | os.PathLike, folder: str | os.PathLike = "backups", keep_days: int = 14) -> Path | None:
    """O copie pe zi; copiile mai vechi de keep_days se șterg."""
    db_path, folder = Path(db_path), Path(folder)
    if not db_path.exists():
        return None
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f"hr-{date.today().isoformat()}.db"
    if not target.exists():
        source = sqlite3.connect(db_path)
        with sqlite3.connect(target) as copy:
            source.backup(copy)
        source.close()
    limit = date.today() - timedelta(days=keep_days)
    for old in folder.glob("hr-*.db"):
        try:
            if date.fromisoformat(old.stem[3:]) < limit:
                old.unlink()
        except ValueError:
            continue
    return target


