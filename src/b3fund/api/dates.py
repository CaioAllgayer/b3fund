"""Date parsing for the API."""

from __future__ import annotations

from datetime import date, datetime

from fastapi import HTTPException


def parse_as_of(value: str | None, *, default: date | None = None) -> date:
    if value is None or value.strip() == "":
        return default or date.today()
    try:
        return datetime.strptime(value, "%Y-%m-%d").date()
    except ValueError as exc:
        raise HTTPException(
            status_code=422, detail={"code": "invalid_as_of", "message": "use YYYY-MM-DD"}
        ) from exc
