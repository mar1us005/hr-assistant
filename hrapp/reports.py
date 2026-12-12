"""Rapoartele pentru directoare: oameni, fluctuație, concedii, angajări, plecări și cât face aplicația singură."""
from __future__ import annotations

from datetime import date, timedelta

from . import rules
from .config import today


def build(conn) -> dict:
    t = today()
    year_ago = (t - timedelta(days=365)).isoformat()
    by_department = conn.execute("SELECT department, COUNT(*) n FROM employees WHERE status IN ('activ', 'nou', 'pleacă') "
                                 "GROUP BY department ORDER BY n DESC").fetchall()
    active = sum(r["n"] for r in by_department)
    left = conn.execute("SELECT COUNT(*) FROM employees WHERE status IN ('pleacă', 'plecat') AND last_day >= ?", (year_ago,)).fetchone()[0]
    hired = conn.execute("SELECT COUNT(*) FROM employees WHERE hire_date >= ?", (year_ago,)).fetchone()[0]
    turnover = round(100 * left / max(active, 1), 1)

    leave_days = conn.execute("SELECT e.department, COALESCE(SUM(l.days), 0) d FROM leaves l JOIN employees e ON e.id = l.employee_id "
                              "WHERE l.kind = 'odihnă' AND l.status IN ('aprobat', 'aprobat automat') AND substr(l.start, 1, 4) = ? "
                              "GROUP BY e.department ORDER BY d DESC", (str(t.year),)).fetchall()
    decided = conn.execute("SELECT SUM(status = 'aprobat automat') auto, SUM(status IN ('aprobat', 'respins')) manual "
                           "FROM leaves WHERE created_at >= ?", (year_ago,)).fetchone()
    auto_leaves, manual_leaves = decided["auto"] or 0, decided["manual"] or 0

    hires = conn.execute("SELECT j.created_at, c.decided_at FROM candidates c JOIN jobs j ON j.id = c.job_id "
                         "WHERE c.status = 'angajat' AND c.decided_at IS NOT NULL").fetchall()
    days_to_hire = [max((date.fromisoformat(h["decided_at"][:10]) - date.fromisoformat(h["created_at"][:10])).days, 0) for h in hires]
    candidates = conn.execute("SELECT COUNT(*) FROM candidates").fetchone()[0]

    exits = conn.execute("SELECT exit_reason, COUNT(*) n FROM employees WHERE exit_reason IS NOT NULL GROUP BY exit_reason").fetchall()
    actors = {r["actor"]: r["n"] for r in conn.execute("SELECT actor, COUNT(*) n FROM log GROUP BY actor")}
    auto_actions, human_actions = actors.get("auto", 0), actors.get("om", 0)
    return {
        "active": active, "hired": hired, "left": left, "turnover": turnover,
        "by_department": by_department, "leave_days": leave_days,
        "auto_leaves": auto_leaves, "manual_leaves": manual_leaves,
        "auto_leave_share": round(100 * auto_leaves / max(auto_leaves + manual_leaves, 1)),
        "days_to_hire": round(sum(days_to_hire) / len(days_to_hire)) if days_to_hire else None, "candidates": candidates,
        "exits": [(rules.EXIT_REASONS[r["exit_reason"]][0], r["n"]) for r in exits],
        "auto_actions": auto_actions, "human_actions": human_actions,
        "auto_share": round(100 * auto_actions / max(auto_actions + human_actions, 1)),
        "documents": conn.execute("SELECT COUNT(*) FROM documents").fetchone()[0],
    }
