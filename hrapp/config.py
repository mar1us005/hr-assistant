"""Citește reguli.toml și .env. Totul se configurează din aceste două fișiere."""
from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass
from datetime import date
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


@dataclass(frozen=True)
class Settings:
    company: dict
    leave_per_year: int
    leave_notice_days: int
    max_away_per_department: int
    resignation_notice_days: int
    invite_threshold: int
    reject_threshold: int
    keep_candidates_months: int
    ai: dict
    keep_backups_days: int
    demo_logins: bool
    holidays: frozenset[date]


def today() -> date:
    """Data de azi; HR_TODAY o fixează pentru demonstrații și teste."""
    value = os.environ.get("HR_TODAY")
    return date.fromisoformat(value) if value else date.today()


def load_env(path: Path) -> None:
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip().strip('"'))


@lru_cache(maxsize=1)
def settings() -> Settings:
    load_env(ROOT / ".env")
    path = Path(os.environ.get("HR_RULES", ROOT / "reguli.toml"))
    raw = tomllib.loads(path.read_text(encoding="utf-8"))
    return Settings(
        company=raw["companie"],
        leave_per_year=raw["concediu"]["zile_pe_an"],
        leave_notice_days=raw["concediu"]["cerere_cu_zile_inainte"],
        max_away_per_department=raw["concediu"]["max_colegi_lipsa_departament"],
        resignation_notice_days=raw["plecare"]["preaviz_demisie_zile"],
        invite_threshold=raw["candidati"]["prag_invitatie"],
        reject_threshold=raw["candidati"]["prag_refuz"],
        keep_candidates_months=raw["candidati"]["pastrare_date_luni"],
        ai=raw["ai"],
        keep_backups_days=raw["backup"]["pastreaza_zile"],
        demo_logins=raw.get("demo", {}).get("conturi_pe_login", False),
        holidays=frozenset(date.fromisoformat(d) for d in raw["sarbatori"]["zile"]),
    )
