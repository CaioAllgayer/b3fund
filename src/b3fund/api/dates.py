"""Date parsing for the API."""

from __future__ import annotations

from datetime import date, datetime

from fastapi import HTTPException

from b3fund.config import Settings
from b3fund.market.calendar_info import last_trade_date


def parse_as_of(value: str | None, *, default: date | None = None) -> date:
    if value is None or str(value).strip() == "":
        if default is not None:
            return default
        return date.today()
    try:
        return datetime.strptime(str(value)[:10], "%Y-%m-%d").date()
    except ValueError as exc:
        raise HTTPException(
            status_code=422, detail={"code": "invalid_as_of", "message": "use YYYY-MM-DD"}
        ) from exc


def resolve_as_of(value: str | None, settings: Settings) -> date:
    """Default as_of is the last canonical B3 session, not the OS clock."""
    if value is None or str(value).strip() == "":
        return last_trade_date(settings) or date.today()
    return parse_as_of(value)
