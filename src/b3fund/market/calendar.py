"""B3 trading calendar helpers (bizdays; no Brasa import)."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from enum import StrEnum
from functools import lru_cache


class SessionClass(StrEnum):
    """Classification of a calendar day against the known B3 calendar."""

    SESSION = "session"
    NO_SESSION = "no_session"
    CALENDAR_UNKNOWN = "calendar_unknown"


@lru_cache(maxsize=1)
def _b3_calendar():  # type: ignore[no-untyped-def]
    import bizdays

    return bizdays.Calendar.load("B3")


def _as_date(value: object) -> date:
    """Normalize bizdays.Date / datetime / date to datetime.date."""
    if type(value) is date:
        return value
    if isinstance(value, datetime):
        return value.date()
    # bizdays.Date often has no .year; stringify as YYYY-MM-DD
    text = str(value)
    y, m, day = text[:10].split("-")
    return date(int(y), int(m), int(day))


def calendar_coverage() -> tuple[date, date]:
    """Return (start, end) of the loaded B3 calendar coverage (inclusive)."""
    cal = _b3_calendar()
    start = _as_date(cal._startdate)  # noqa: SLF001 — bizdays version variance
    end = _as_date(cal._enddate)  # noqa: SLF001
    return start, end


def classify_b3_day(d: date) -> SessionClass:
    """
    Classify `d` using the bundled B3 calendar only.

    Outside coverage → CALENDAR_UNKNOWN (never invent Mon–Fri sessions).
    """
    start, end = calendar_coverage()
    if d < start or d > end:
        return SessionClass.CALENDAR_UNKNOWN
    try:
        if bool(_b3_calendar().isbizday(d)):
            return SessionClass.SESSION
        return SessionClass.NO_SESSION
    except Exception:  # noqa: BLE001 — DateOutOfRange etc.
        return SessionClass.CALENDAR_UNKNOWN


def is_b3_session(d: date) -> bool:
    """True only when the day is a known B3 session inside calendar coverage."""
    return classify_b3_day(d) is SessionClass.SESSION


def is_b3_no_session(d: date) -> bool:
    """True only when the day is known non-session inside calendar coverage."""
    return classify_b3_day(d) is SessionClass.NO_SESSION


def iter_calendar_days(start: date, end: date) -> list[date]:
    """Inclusive calendar day range."""
    if end < start:
        return []
    out: list[date] = []
    cur = start
    while cur <= end:
        out.append(cur)
        cur += timedelta(days=1)
    return out


def iter_b3_sessions(start: date, end: date) -> list[date]:
    """Inclusive known B3 session days in [start, end] (skips calendar_unknown)."""
    return [d for d in iter_calendar_days(start, end) if is_b3_session(d)]
