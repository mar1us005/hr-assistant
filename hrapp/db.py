"""SQLite: un singur fișier, creat la prima pornire. Backup zilnic în folderul backups/."""
from __future__ import annotations

import json
import os
import shutil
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
"""


def connect(path: str | os.PathLike | None = None) -> sqlite3.Connection:
    path = str(path or os.environ.get("HR_DB", "hr.db"))
    if path != ":memory:":
        Path(path).resolve().parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript(SCHEMA)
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


def document(conn, kind: str, title: str, body: str, employee_id=None, candidate_id=None, recipient=None) -> int:
    cur = conn.execute(
        "INSERT INTO documents (employee_id, candidate_id, kind, title, body, recipient, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (employee_id, candidate_id, kind, title, body, recipient, now()))
    return cur.lastrowid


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


def copy_file(src, dst) -> None:
    shutil.copyfile(src, dst)
