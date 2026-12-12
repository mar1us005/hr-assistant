"""Regulile de HR. Aici se decide ce face aplicația singură și ce ajunge la un om. Fără AI: reguli clare, testate."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta

from .config import settings

LEAVE_KINDS = {
    "odihnă": "Concediu de odihnă anual",
    "medical": "Concediu medical",
    "fără plată": "Concediu neplătit",
}
EXIT_REASONS = {
    "demisie": ("Demisie", "art. 85 din Codul muncii"),
    "acordul părților": ("Acordul părților", "art. 82 lit. c) din Codul muncii"),
    "alt motiv": ("Alt motiv", "temeiul se completează de jurist"),
}


EXIT_CATEGORIES = {
    "salariu": "Salariul",
    "sef_echipa": "Relația cu șeful sau echipa",
    "dezvoltare": "Lipsa de creștere profesională",
    "program": "Programul sau volumul de muncă",
    "personal": "Motive personale (mutare, familie, studii)",
    "alt": "Alt motiv",
}


def leave_days(start: date, end: date, holidays=None) -> int:
    """Zile calendaristice de concediu, fără sărbătorile nelucrătoare (art. 113)."""
    if end < start:
        raise ValueError("Data de sfârșit e înaintea datei de început.")
    holidays = settings().holidays if holidays is None else holidays
    return (end - start).days + 1 - sum(1 for h in holidays if start <= h <= end)


def overlaps(a_start: date, a_end: date, b_start: date, b_end: date) -> bool:
    return a_start <= b_end and b_start <= a_end


@dataclass
class LeaveDecision:
    days: int
    auto_approve: bool
    checks: list[str] = field(default_factory=list)    # ce a verificat aplicația și e în regulă
    reasons: list[str] = field(default_factory=list)   # de ce trebuie să decidă un om


def decide_leave(kind: str, start: date, end: date, today: date, balance: int, colleagues_away: list[str]) -> LeaveDecision:
    s = settings()
    days = leave_days(start, end)
    decision = LeaveDecision(days=days, auto_approve=False)
    if kind == "medical":
        decision.reasons.append("Concediul medical se acordă pe baza certificatului: cineva trebuie să-l primească și să-l verifice.")
        return decision
    if kind == "fără plată":
        decision.reasons.append("Concediul neplătit se acordă doar cu acordul șefului.")
        return decision

    if days > balance:
        decision.reasons.append(f"Cere {days} zile, dar mai are doar {balance}.")
    else:
        decision.checks.append(f"Are destule zile: cere {days}, rămân {balance - days}.")
    notice = (start - today).days
    if notice < s.leave_notice_days:
        decision.reasons.append(f"Cererea vine cu {notice} zile înainte; regula firmei e de cel puțin {s.leave_notice_days}.")
    else:
        decision.checks.append(f"Cererea vine din timp, cu {notice} zile înainte.")
    if len(colleagues_away) >= s.max_away_per_department:
        decision.reasons.append("În aceeași perioadă lipsește din departament: " + ", ".join(colleagues_away) + ".")
    else:
        decision.checks.append("Nu lipsește nimeni altcineva din departament în aceeași perioadă.")
    decision.auto_approve = not decision.reasons
    return decision


def entitled_days(hire_date: date, year: int) -> int:
    """Dreptul pe anul dat; în anul angajării, proporțional cu lunile lucrate."""
    per_year = settings().leave_per_year
    if hire_date.year > year:
        return 0
    if hire_date.year == year:
        return round(per_year * (12 - hire_date.month + 1) / 12)
    return per_year


@dataclass
class ExitSettlement:
    worked_months: int
    earned_days: int
    used_days: int
    unused_days: int
    daily_rate: float
    compensation: float
    notice_days: int
    notice_ok: bool
    notice_note: str


def exit_settlement(reason: str, notified: date, last_day: date, salary: float, hire_date: date,
                    used_this_year: int) -> ExitSettlement:
    """Zilele de concediu nefolosite până în ultima zi și o estimare a compensației.
    Suma exactă o calculează contabilul, după salariul mediu din ultimele luni."""
    s = settings()
    start = max(hire_date, date(last_day.year, 1, 1))
    months = (last_day.year - start.year) * 12 + (last_day.month - start.month) + (1 if last_day.day >= 15 else 0)
    months = max(min(months, 12), 0)
    earned = round(s.leave_per_year * months / 12)
    unused = max(earned - used_this_year, 0)
    year_holidays = sum(1 for h in s.holidays if h.year == last_day.year)
    daily = salary * 12 / (365 - year_holidays)
    notice = (last_day - notified).days
    if reason == "demisie" and notice < s.resignation_notice_days:
        ok, note = False, f"Preaviz de {notice} zile; la demisie legea cere {s.resignation_notice_days}. Decide directorul dacă acceptă mai devreme."
    else:
        ok, note = True, f"Preaviz de {notice} zile: în regulă."
    return ExitSettlement(months, earned, used_this_year, unused, round(daily, 2), round(unused * daily, 2), notice, ok, note)


def previous_workday(day: date) -> date:
    holidays = settings().holidays
    day -= timedelta(days=1)
    while day.weekday() >= 5 or day in holidays:
        day -= timedelta(days=1)
    return day


def mask_idnp(idnp: str | None) -> str:
    return "—" if not idnp else "•" * (len(idnp) - 4) + idnp[-4:]
