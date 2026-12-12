from datetime import date

import pytest

from hrapp import rules


def test_leave_days_skip_public_holidays():
    assert rules.leave_days(date(2027, 1, 4), date(2027, 1, 10)) == 5   # 7 și 8 ianuarie sunt sărbători
    assert rules.leave_days(date(2027, 2, 1), date(2027, 2, 14)) == 14  # weekendurile se numără (zile calendaristice)
    with pytest.raises(ValueError):
        rules.leave_days(date(2027, 2, 2), date(2027, 2, 1))


def test_a_clean_request_is_approved_without_a_person():
    d = rules.decide_leave("odihnă", date(2027, 2, 1), date(2027, 2, 5), date(2026, 12, 14), balance=28, colleagues_away=[])
    assert d.auto_approve and d.days == 5 and len(d.checks) == 3 and not d.reasons


@pytest.mark.parametrize(("start", "balance", "away", "expected"), [
    (date(2027, 2, 1), 3, [], "mai are doar 3"),
    (date(2026, 12, 20), 28, [], "regula firmei"),
    (date(2027, 2, 1), 28, ["Ana Grosu"], "Ana Grosu"),
])
def test_each_broken_rule_sends_the_request_to_the_manager_with_the_reason(start, balance, away, expected):
    d = rules.decide_leave("odihnă", start, start.replace(day=start.day + 4), date(2026, 12, 14), balance, away)
    assert not d.auto_approve and any(expected in r for r in d.reasons)


def test_medical_and_unpaid_leave_always_need_a_person():
    for kind in ("medical", "fără plată"):
        assert not rules.decide_leave(kind, date(2027, 2, 1), date(2027, 2, 5), date(2026, 12, 14), 28, []).auto_approve


def test_first_year_leave_is_proportional():
    assert rules.entitled_days(date(2026, 7, 1), 2026) == 14
    assert rules.entitled_days(date(2020, 1, 1), 2026) == 28
    assert rules.entitled_days(date(2027, 3, 1), 2026) == 0


def test_exit_settlement_counts_unused_days_and_checks_notice():
    s = rules.exit_settlement("demisie", date(2026, 12, 14), date(2026, 12, 28), 13000, date(2022, 3, 14), used_this_year=14)
    assert s.earned_days == 28 and s.unused_days == 14 and s.notice_ok
    assert s.compensation == pytest.approx(14 * 13000 * 12 / (365 - 13), abs=0.01)
    short = rules.exit_settlement("demisie", date(2026, 12, 14), date(2026, 12, 20), 13000, date(2022, 3, 14), 14)
    assert not short.notice_ok and "14" in short.notice_note


def test_idnp_is_masked():
    assert rules.mask_idnp("2000000000009") == "•••••••••0009"
