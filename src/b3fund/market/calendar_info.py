"""Canonical last session date (not the OS clock)."""

from __future__ import annotations

from datetime import date, datetime

from b3fund.config import Settings
from b3fund.storage.connection import connect


def last_trade_date(settings: Settings) -> date | None:
    if not settings.duckdb_path.exists():
        return None
    try:
        con = connect(settings.duckdb_path, read_only=True)
        try:
            names = {r[0] for r in con.execute("SHOW TABLES").fetchall()}
            if "market_daily" not in names:
                return None
            row = con.execute("SELECT max(trade_date) FROM market_daily").fetchone()
            if not row or row[0] is None:
                return None
            v = row[0]
            if isinstance(v, datetime):
                return v.date()
            if isinstance(v, date):
                return v
            return date.fromisoformat(str(v)[:10])
        finally:
            con.close()
    except Exception:  # noqa: BLE001
        return None
