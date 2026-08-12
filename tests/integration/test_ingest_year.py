"""Integration tests against real local COTAHIST files (when present)."""

from __future__ import annotations

from pathlib import Path

import pytest

from b3fund.config import Settings, ensure_runtime_dirs, load_settings, project_root
from b3fund.market.discovery import discover_yearly_cotahist
from b3fund.market.ingest import ingest_market
from b3fund.storage.connection import connect, refresh_market_view
from b3fund.storage.writer import canonical_glob, get_metadata_for_year

# Spike reference (2025 only — production code must not depend on these)
SPIKE_2025_ROWS = 3_174_698
SPIKE_2025_FIRST = "2025-01-02"
SPIKE_2025_LAST = "2025-12-30"
SPIKE_2025_DAYS = 250


def _has_raw_2025() -> bool:
    raw = project_root() / "data" / "raw" / "b3" / "cotahist"
    return any(p.name.upper() == "COTAHIST_A2025.ZIP" for p in raw.glob("*.ZIP"))


@pytest.fixture()
def isolated_settings(tmp_path: Path) -> Settings:
    """Use real RAW (read-only) but isolated brasa/canonical/duckdb under tmp."""
    root = project_root()
    raw = root / "data" / "raw" / "b3" / "cotahist"
    settings = Settings(
        root=root,
        raw_cotahist=raw,
        brasa_data=tmp_path / "brasa",
        canonical_market=tmp_path / "canonical" / "market_daily",
        raw_cvm=tmp_path / "raw_cvm",
        canonical_cvm=tmp_path / "canonical_cvm",
        canonical_identity=tmp_path / "canonical_identity",
        duckdb_path=tmp_path / "b3fund.duckdb",
    )
    ensure_runtime_dirs(settings)
    return settings


@pytest.mark.integration
@pytest.mark.slow
@pytest.mark.skipif(not _has_raw_2025(), reason="COTAHIST_A2025.ZIP not present")
def test_ingest_2025_regression(isolated_settings: Settings) -> None:
    report = ingest_market(
        isolated_settings,
        force=True,
        years=[2025],
        progress=False,
        log=lambda _m: None,
    )
    assert report.failed == 0
    assert report.processed == 1
    meta = get_metadata_for_year(isolated_settings.duckdb_path, 2025)
    assert meta is not None
    assert meta["status"] == "ok"
    assert int(meta["row_count"]) == SPIKE_2025_ROWS

    con = connect(isolated_settings.duckdb_path, read_only=False)
    try:
        refresh_market_view(con, canonical_glob(isolated_settings.canonical_market))
        stats = con.execute(
            """
            SELECT COUNT(*), MIN(trade_date)::VARCHAR, MAX(trade_date)::VARCHAR,
                   COUNT(DISTINCT trade_date)
            FROM market_daily WHERE year = 2025
            """
        ).fetchone()
        assert stats is not None
        assert int(stats[0]) == SPIKE_2025_ROWS
        assert stats[1] == SPIKE_2025_FIRST
        assert stats[2] == SPIKE_2025_LAST
        assert int(stats[3]) == SPIKE_2025_DAYS

        # reference tickers — sample close from spike first day
        petr = con.execute(
            """
            SELECT open, high, low, close, volume
            FROM market_daily
            WHERE symbol = 'PETR4' AND trade_date = DATE '2025-01-02'
              AND instrument_market = 10
            """
        ).fetchone()
        assert petr is not None
        assert abs(petr[0] - 36.42) < 1e-6
        assert abs(petr[1] - 37.09) < 1e-6
        assert abs(petr[2] - 36.19) < 1e-6
        assert abs(petr[3] - 36.77) < 1e-6
        assert abs(petr[4] - 1_103_499_795.0) < 1e-3

        for sym in ("VALE3", "ITUB4", "CMIG4", "BBAS3"):
            n = con.execute(
                "SELECT COUNT(*) FROM market_daily WHERE symbol = ? AND year = 2025",
                [sym],
            ).fetchone()
            assert n is not None and int(n[0]) == 250
    finally:
        con.close()


@pytest.mark.integration
@pytest.mark.slow
@pytest.mark.skipif(not _has_raw_2025(), reason="COTAHIST_A2025.ZIP not present")
def test_ingest_idempotent_2025(isolated_settings: Settings) -> None:
    r1 = ingest_market(
        isolated_settings, force=True, years=[2025], progress=False, log=lambda _m: None
    )
    assert r1.processed == 1
    rows1 = get_metadata_for_year(isolated_settings.duckdb_path, 2025)["row_count"]
    sha1 = get_metadata_for_year(isolated_settings.duckdb_path, 2025)["sha256"]

    r2 = ingest_market(
        isolated_settings, force=False, years=[2025], progress=False, log=lambda _m: None
    )
    assert r2.processed == 0
    assert r2.skipped == 1
    meta2 = get_metadata_for_year(isolated_settings.duckdb_path, 2025)
    assert meta2["row_count"] == rows1
    assert meta2["sha256"] == sha1

    con = connect(isolated_settings.duckdb_path, read_only=False)
    try:
        refresh_market_view(con, canonical_glob(isolated_settings.canonical_market))
        n = con.execute("SELECT COUNT(*) FROM market_daily").fetchone()[0]
        assert int(n) == SPIKE_2025_ROWS
    finally:
        con.close()


@pytest.mark.integration
def test_discover_project_raw() -> None:
    settings = load_settings()
    files = discover_yearly_cotahist(settings.raw_cotahist)
    # project has 2010–2026 in the workspace used for development
    if files:
        assert files[0].year >= 2010
        assert files[-1].year >= files[0].year
