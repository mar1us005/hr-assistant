"""Conturi, parole și sesiuni. Parolele se păstrează doar ca hash scrypt; sesiunea e un cookie semnat cu HMAC."""
from __future__ import annotations

import hashlib
import hmac
import os
import secrets
import time
import unicodedata
from pathlib import Path

from .config import ROOT, settings

SESSION_COOKIE = "sesiune"
SESSION_DAYS = 14
DEMO_PASSWORD = "demo1234"


# ---- parole ---------------------------------------------------------------------------------------------------------

def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1)
    return f"scrypt${salt.hex()}${digest.hex()}"


def check_password(password: str, stored: str) -> bool:
    try:
        _, salt, digest = stored.split("$")
    except ValueError:
        return False
    candidate = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=2**14, r=8, p=1)
    return hmac.compare_digest(candidate.hex(), digest)


def temporary_password() -> str:
    alphabet = "abcdefghjkmnpqrstuvwxyz23456789"
    return "".join(secrets.choice(alphabet) for _ in range(10))


# ---- sesiune --------------------------------------------------------------------------------------------------------

def _secret() -> bytes:
    """HR_SECRET din .env sau o cheie generată o singură dată, păstrată lângă baza de date."""
    if os.environ.get("HR_SECRET"):
        return os.environ["HR_SECRET"].encode()
    path = Path(os.environ.get("HR_DB", ROOT / "hr.db")).resolve().parent / "secret.key"
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(secrets.token_hex(32), encoding="utf-8")
    return path.read_text(encoding="utf-8").strip().encode()


def sign(user_id: int) -> str:
    expires = int(time.time()) + SESSION_DAYS * 86400
    payload = f"{user_id}.{expires}"
    mac = hmac.new(_secret(), payload.encode(), hashlib.sha256).hexdigest()
    return f"{payload}.{mac}"


def verify(token: str | None) -> int | None:
    if not token or token.count(".") != 2:
        return None
    user_id, expires, mac = token.split(".")
    expected = hmac.new(_secret(), f"{user_id}.{expires}".encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(mac, expected) or not expires.isdigit() or int(expires) < time.time():
        return None
    return int(user_id) if user_id.isdigit() else None


# ---- conturi --------------------------------------------------------------------------------------------------------

def username_for(name: str) -> str:
    plain = unicodedata.normalize("NFKD", name.lower())
    plain = "".join(c for c in plain if not unicodedata.combining(c) and (c.isalnum() or c == " "))
    return ".".join(plain.split())


def create_user(conn, employee_id: int, password: str | None = None, must_change: bool = True) -> tuple[str, str]:
    """Contul unui angajat; întoarce (utilizator, parolă temporară)."""
    employee = conn.execute("SELECT name FROM employees WHERE id = ?", (employee_id,)).fetchone()
    base = username = username_for(employee["name"])
    suffix = 2
    while conn.execute("SELECT 1 FROM users WHERE username = ?", (username,)).fetchone():
        username, suffix = f"{base}{suffix}", suffix + 1
    password = password or temporary_password()
    conn.execute("INSERT INTO users (employee_id, username, password_hash, must_change) VALUES (?, ?, ?, ?)",
                 (employee_id, username, hash_password(password), int(must_change)))
    return username, password


def reset_password(conn, employee_id: int) -> str:
    password = temporary_password()
    conn.execute("UPDATE users SET password_hash = ?, must_change = 1 WHERE employee_id = ?", (hash_password(password), employee_id))
    return password


def login(conn, username: str, password: str) -> int | None:
    row = conn.execute("SELECT u.id, u.password_hash FROM users u JOIN employees e ON e.id = u.employee_id "
                       "WHERE u.username = ? AND u.active = 1 AND e.status != 'plecat'", (username.strip().lower(),)).fetchone()
    return row["id"] if row and check_password(password, row["password_hash"]) else None


def role_of(conn, employee) -> str:
    """Directoarea, șef (are subalterni activi) sau angajat; rolul vine din organigramă, nu se setează de mână."""
    if employee["name"] == settings().company["director"]:
        return "director"
    reports = conn.execute("SELECT 1 FROM employees WHERE manager_id = ? AND status IN ('activ', 'nou', 'pleacă')",
                           (employee["id"],)).fetchone()
    return "sef" if reports else "angajat"


def viewer(conn, token: str | None) -> dict | None:
    user_id = verify(token)
    if user_id is None:
        return None
    row = conn.execute("SELECT u.*, e.name, e.department, e.position, e.status FROM users u JOIN employees e ON e.id = u.employee_id "
                       "WHERE u.id = ? AND u.active = 1", (user_id,)).fetchone()
    if row is None or row["status"] == "plecat":
        return None
    person = conn.execute("SELECT * FROM employees WHERE id = ?", (row["employee_id"],)).fetchone()
    role = role_of(conn, person)
    labels = {"director": "Directoare", "sef": "Șef de departament", "angajat": "Angajat"}
    return {"user_id": row["id"], "username": row["username"], "lang": row["lang"], "must_change": bool(row["must_change"]),
            "telegram": row["telegram_chat_id"], "role": role, "label": labels[role], "person": person, "name": person["name"]}
