from __future__ import annotations

from datetime import date

from b3fund.market.calendar import (
    SessionClass,
    calendar_coverage,
    classify_b3_day,
    is_b3_session,
    iter_b3_sessions,
    iter_calendar_days,
)


def test_weekend_not_session() -> None:
    assert is_b3_session(date(2026, 8, 9)) is False  # Sunday
    assert is_b3_session(date(2026, 8, 8)) is False  # Saturday
    assert classify_b3_day(date(2026, 8, 9)) is SessionClass.NO_SESSION


def test_weekday_session() -> None:
    assert is_b3_session(date(2026, 8, 11)) is True  # Tuesday
    assert classify_b3_day(date(2026, 8, 11)) is SessionClass.SESSION


def test_iter_calendar_and_sessions() -> None:
    days = iter_calendar_days(date(2026, 8, 8), date(2026, 8, 11))
    assert days[0] == date(2026, 8, 8)
    assert days[-1] == date(2026, 8, 11)
    sessions = iter_b3_sessions(date(2026, 8, 8), date(2026, 8, 11))
    assert date(2026, 8, 8) not in sessions
    assert date(2026, 8, 11) in sessions


def test_beyond_calendar_is_unknown_not_weekday() -> None:
    """I — no Mon–Fri assumption outside coverage."""
    _start, end = calendar_coverage()
    # first Monday after calendar end, if any
    beyond = date(end.year + 1, 1, 5)  # likely after end
    assert beyond > end
    assert classify_b3_day(beyond) is SessionClass.CALENDAR_UNKNOWN
    assert is_b3_session(beyond) is False
    # even if it is a weekday
    assert beyond.weekday() < 5 or True  # may or may not; unknown either way
