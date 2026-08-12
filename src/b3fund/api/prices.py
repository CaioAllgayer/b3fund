"""Instrument prices from canonical market (unadjusted COTAHIST)."""

from __future__ import annotations

from datetime import date
from typing import Any

from b3fund.config import Settings
from b3fund.storage.connection import connect


def prices_series(
    ticker: str,
    *,
    settings: Settings,
    date_from: date | None,
    date_to: date | None,
    as_of: date | None = None,
    last_only: bool = False,
) -> list[dict[str, Any]]:
    end = as_of or date_to
    con = connect(settings.duckdb_path, read_only=True)
    try:
        filters = ["upper(symbol) = ?", "instrument_market = 10"]
        params: list[object] = [ticker.upper()]
        if date_from:
            filters.append("trade_date >= ?")
            params.append(date_from)
        if end:
            filters.append("trade_date <= ?")
            params.append(end)
        where = " AND ".join(filters)
        # one row per day: highest volume (avoids EJ/ED duplicates)
        sql = f"""
        WITH d AS (
          SELECT
            trade_date, symbol, isin, open, high, low, close, volume,
            traded_quantity, trade_count, specification_code, currency,
            ROW_NUMBER() OVER (
              PARTITION BY trade_date
              ORDER BY volume DESC NULLS LAST, specification_code
            ) AS rn
          FROM market_daily
          WHERE {where}
        )
        SELECT trade_date, symbol, isin, open, high, low, close, volume,
               traded_quantity, trade_count, specification_code, currency
        FROM d WHERE rn = 1
        ORDER BY trade_date
        """
        df = con.execute(sql, params).df()
    finally:
        con.close()
    if df.empty:
        return []
    if last_only:
        df = df.tail(1)
    recs = []
    for r in df.to_dict("records"):
        recs.append(
            {
                "trade_date": r["trade_date"].isoformat()
                if hasattr(r["trade_date"], "isoformat")
                else str(r["trade_date"])[:10],
                "symbol": r["symbol"],
                "isin": r.get("isin"),
                "open": _f(r.get("open")),
                "high": _f(r.get("high")),
                "low": _f(r.get("low")),
                "close": _f(r.get("close")),
                "volume": _f(r.get("volume")),
                "traded_quantity": _f(r.get("traded_quantity")),
                "adjustment": "none",
                "source": "b3-cotahist",
            }
        )
    return recs


def _f(v: object) -> float | None:
    if v is None:
        return None
    try:
        return float(str(v))
    except (TypeError, ValueError):
        return None
