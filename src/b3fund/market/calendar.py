"""B3 trading calendar helpers (bizdays; no Brasa import)."""

from __future__ import annotations

from datetime import date, timedelta
from functools import lru_cache


@lru_cache(maxsize=1)
def _b3_calendar():  # type: ignore[no-untyped-def]
    import bizdays

    return bizdays.Calendar.load("B3")


def is_b3_session(d: date) -> bool:
    """Return True if `d` is a B3 business day.

    If `d` is outside the bundled calendar range, fall back to Mon–Fri
    (conservative proxy for future years until the calendar is extended).
    """
    try:
        return bool(_b3_calendar().isbizday(d))
    except Exception:  # noqa: BLE001 — DateOutOfRange and similar
        return d.weekday() < 5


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
    """Inclusive B3 session days in [start, end]."""
    return [d for d in iter_calendar_days(start, end) if is_b3_session(d)]
