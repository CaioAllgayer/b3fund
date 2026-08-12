from __future__ import annotations

from datetime import date

from b3fund.market.calendar import is_b3_session, iter_b3_sessions, iter_calendar_days


def test_weekend_not_session() -> None:
    assert is_b3_session(date(2026, 8, 9)) is False  # Sunday
    assert is_b3_session(date(2026, 8, 8)) is False  # Saturday


def test_weekday_session() -> None:
    assert is_b3_session(date(2026, 8, 11)) is True  # Tuesday


def test_iter_calendar_and_sessions() -> None:
    days = iter_calendar_days(date(2026, 8, 8), date(2026, 8, 11))
    assert days[0] == date(2026, 8, 8)
    assert days[-1] == date(2026, 8, 11)
    sessions = iter_b3_sessions(date(2026, 8, 8), date(2026, 8, 11))
    assert date(2026, 8, 8) not in sessions
    assert date(2026, 8, 11) in sessions
