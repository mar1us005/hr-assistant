"""Importul angajaților dintr-un fișier Excel (.xlsx) sau CSV, cu raport pe fiecare rând."""
from __future__ import annotations

import csv
import io
from dataclasses import dataclass, field
from datetime import date, datetime

from . import auth, db

COLUMNS = ["Nume", "Email", "Telefon", "IDNP", "Funcția", "Departament", "Șef direct", "Salariu", "Data angajării"]
EXAMPLE = ["Ion Exemplu", "ion.exemplu@firma.md", "+373 690 00 000", "2000000000123", "Operator", "Suport clienți",
           "Mihai Ceban", 13000, "2025-03-01"]


@dataclass
class ImportReport:
    added: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    accounts: list[tuple[str, str, str]] = field(default_factory=list)  # (nume, utilizator, parolă temporară)


def template_xlsx() -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Font

    book = Workbook()
    sheet = book.active
    sheet.title = "Angajați"
    sheet.append(COLUMNS)
    sheet.append(EXAMPLE)
    for cell in sheet[1]:
        cell.font = Font(bold=True)
    for column, width in zip("ABCDEFGHI", (22, 28, 18, 16, 22, 18, 18, 10, 16), strict=True):
        sheet.column_dimensions[column].width = width
    buffer = io.BytesIO()
    book.save(buffer)
    return buffer.getvalue()


def read_rows(filename: str, data: bytes) -> list[dict]:
    if filename.lower().endswith(".xlsx"):
        from openpyxl import load_workbook

        sheet = load_workbook(io.BytesIO(data), read_only=True, data_only=True).active
        rows = list(sheet.iter_rows(values_only=True))
    else:
        text = data.decode("utf-8-sig", errors="replace")
        dialect = csv.Sniffer().sniff(text.splitlines()[0], delimiters=",;\t") if text.strip() else csv.excel
        rows = list(csv.reader(io.StringIO(text), dialect))
    if not rows:
        return []
    header = [str(h or "").strip() for h in rows[0]]
    return [{header[i]: value for i, value in enumerate(row) if i < len(header)} for row in rows[1:] if any(v not in (None, "") for v in row)]


def _date(value) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value).strip()
    for fmt in ("%Y-%m-%d", "%d.%m.%Y", "%d/%m/%Y"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    raise ValueError(f"data „{text}” nu e recunoscută")


def import_employees(conn, filename: str, data: bytes, by: str) -> ImportReport:
    report = ImportReport()
    rows = read_rows(filename, data)
    missing = [c for c in ("Nume", "Email", "Funcția", "Departament", "Salariu", "Data angajării") if rows and c not in rows[0]]
    if not rows:
        report.errors.append("Fișierul nu are rânduri.")
        return report
    if missing:
        report.errors.append("Lipsesc coloanele: " + ", ".join(missing) + ". Folosiți șablonul.")
        return report
    pending_managers = []
    for number, row in enumerate(rows, start=2):
        name = str(row.get("Nume") or "").strip()
        email = str(row.get("Email") or "").strip().lower()
        try:
            if not name or "@" not in email:
                raise ValueError("lipsește numele sau emailul")
            if conn.execute("SELECT 1 FROM employees WHERE lower(email) = ?", (email,)).fetchone():
                report.skipped.append(f"Rândul {number}: {name} există deja (același email).")
                continue
            idnp = str(row.get("IDNP") or "").strip().split(".")[0]
            if idnp and not (len(idnp) == 13 and idnp.isdigit()):
                raise ValueError("IDNP-ul trebuie să aibă 13 cifre")
            salary = float(str(row.get("Salariu")).replace(" ", "").replace(",", "."))
            hired = _date(row.get("Data angajării"))
            cur = conn.execute(
                "INSERT INTO employees (name, email, phone, idnp, position, department, salary, hire_date) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (name, email, str(row.get("Telefon") or "").strip(), idnp or None, str(row["Funcția"]).strip(),
                 str(row["Departament"]).strip(), salary, hired.isoformat()))
            username, password = auth.create_user(conn, cur.lastrowid)
            report.accounts.append((name, username, password))
            report.added.append(name)
            if row.get("Șef direct"):
                pending_managers.append((cur.lastrowid, str(row["Șef direct"]).strip(), number))
        except (ValueError, TypeError) as error:
            report.errors.append(f"Rândul {number} ({name or 'fără nume'}): {error}.")
    for employee_id, manager, number in pending_managers:
        boss = conn.execute("SELECT id FROM employees WHERE name = ?", (manager,)).fetchone()
        if boss:
            conn.execute("UPDATE employees SET manager_id = ? WHERE id = ?", (boss["id"], employee_id))
        else:
            report.errors.append(f"Rândul {number}: șeful „{manager}” nu a fost găsit; se completează din fișa angajatului.")
    if report.added:
        db.log(conn, "om", "evidență", f"{by} a importat {len(report.added)} angajați dintr-un fișier.", "/angajati")
        db.log(conn, "auto", "evidență", f"Pentru cei {len(report.added)} angajați importați s-au creat fișele și conturile.", "/angajati")
    conn.commit()
    return report
