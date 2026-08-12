"""Integration tests against the project canonical store (post-backfill)."""

from __future__ import annotations

import pytest

from b3fund.config import load_settings
from b3fund.market.discovery import discover_yearly_cotahist
from b3fund.storage.connection import connect
from b3fund.storage.writer import list_metadata

SPIKE_2025_ROWS = 3_174_698


def _has_canonical_2025() -> bool:
    s = load_settings()
    return (s.canonical_market / "year=2025" / "part-0.parquet").is_file()


@pytest.mark.integration
@pytest.mark.skipif(not _has_canonical_2025(), reason="canonical year=2025 not built yet")
def test_project_canonical_2025_matches_spike() -> None:
    settings = load_settings()
    con = connect(settings.duckdb_path, read_only=True)
    try:
        stats = con.execute(
            """
            SELECT COUNT(*), MIN(trade_date)::VARCHAR, MAX(trade_date)::VARCHAR,
                   COUNT(DISTINCT trade_date)
            FROM market_daily WHERE year = 2025
            """
        ).fetchone()
        assert stats is not None
        assert int(stats[0]) == SPIKE_2025_ROWS
        assert stats[1] == "2025-01-02"
        assert stats[2] == "2025-12-30"
        assert int(stats[3]) == 250

        petr = con.execute(
            """
            SELECT open, high, low, close, volume
            FROM market_daily
            WHERE symbol = 'PETR4' AND trade_date = DATE '2025-01-02'
              AND instrument_market = 10
            """
        ).fetchone()
        assert petr is not None
        assert abs(float(petr[0]) - 36.42) < 1e-6
        assert abs(float(petr[3]) - 36.77) < 1e-6
    finally:
        con.close()


@pytest.mark.integration
@pytest.mark.skipif(not _has_canonical_2025(), reason="canonical not built")
def test_project_multi_year_coverage() -> None:
    settings = load_settings()
    raw_years = {f.year for f in discover_yearly_cotahist(settings.raw_cotahist)}
    meta = list_metadata(settings.duckdb_path)
    ok_years = {int(m["year"]) for m in meta if m.get("status") == "ok"}
    assert raw_years
    assert raw_years <= ok_years

    con = connect(settings.duckdb_path, read_only=True)
    try:
        total = con.execute("SELECT COUNT(*) FROM market_daily").fetchone()[0]
        assert int(total) > SPIKE_2025_ROWS
        d0, d1 = con.execute(
            "SELECT MIN(trade_date), MAX(trade_date) FROM market_daily"
        ).fetchone()
        assert d0 is not None and d1 is not None
        assert d0.year == min(raw_years)
    finally:
        con.close()
