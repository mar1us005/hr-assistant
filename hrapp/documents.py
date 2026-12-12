"""Documentele generate din șabloanele din sabloane/ și exportul lor în Word."""
from __future__ import annotations

import io
import uuid
from datetime import date, datetime, timedelta
from pathlib import Path
from string import Template

from .config import settings, today

TEMPLATES = Path(__file__).resolve().parent / "sabloane"


def fmt_date(value: date | str) -> str:
    value = date.fromisoformat(value) if isinstance(value, str) else value
    return value.strftime("%d.%m.%Y")


def money(value: float) -> str:
    return f"{value:,.2f}".replace(",", " ").replace(".", ",")


def render(name: str, **values) -> str:
    company = settings().company
    base = {"firma": company["nume"], "idno": company["idno"], "oras": company["oras"],
            "director": company["director"], "data_doc": fmt_date(today())}
    text = (TEMPLATES / f"{name}.txt").read_text(encoding="utf-8")
    return Template(text).safe_substitute(base | {k: str(v) for k, v in values.items()})


def split_email(text: str) -> tuple[str, str]:
    first, _, rest = text.partition("\n")
    return (first.removeprefix("Subiect:").strip(), rest.strip()) if first.startswith("Subiect:") else ("", text)


def to_docx(title: str, body: str) -> bytes:
    from docx import Document
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.shared import Pt

    doc = Document()
    style = doc.styles["Normal"]
    style.font.name = "Calibri"
    style.font.size = Pt(11)
    lines = body.splitlines()
    for index, line in enumerate(lines):
        paragraph = doc.add_paragraph()
        run = paragraph.add_run(line)
        if index == 0 or (line.isupper() and len(line) > 3):
            run.bold = True
            paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
    doc.core_properties.title = title
    buffer = io.BytesIO()
    doc.save(buffer)
    return buffer.getvalue()



def _ics_text(value: str) -> str:
    return value.replace("\\", "\\\\").replace(",", "\\,").replace(";", "\\;").replace("\n", "\\n")


def ics_event(title: str, start: datetime, minutes: int, place: str, description: str) -> str:
    """Invitație de calendar (.ics) care se deschide în Outlook, Google Calendar sau pe telefon."""
    stamp = "%Y%m%dT%H%M%S"
    end = start + timedelta(minutes=minutes)
    return "\r\n".join([
        "BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Asistent HR//RO", "METHOD:REQUEST", "BEGIN:VEVENT",
        f"UID:{uuid.uuid4()}@asistent-hr", f"DTSTAMP:{datetime.now().strftime(stamp)}",
        f"DTSTART;TZID=Europe/Chisinau:{start.strftime(stamp)}", f"DTEND;TZID=Europe/Chisinau:{end.strftime(stamp)}",
        f"SUMMARY:{_ics_text(title)}", f"LOCATION:{_ics_text(place)}", f"DESCRIPTION:{_ics_text(description)}",
        "END:VEVENT", "END:VCALENDAR", ""])
