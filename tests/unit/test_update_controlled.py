"""Controlled update scenarios A–F with a fake provider (no network)."""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path

import pyarrow as pa
import pytest

from b3fund.config import Settings, ensure_runtime_dirs
from b3fund.market.lock import UpdateLock, UpdateLockError
from b3fund.market.update import update_market
from b3fund.providers.brasa_provider import DailyFetchResult, ProviderInfo
from b3fund.storage.connection import connect, refresh_market_view
from b3fund.storage.writer import (
    canonical_glob,
    max_canonical_trade_date,
    write_year_partition,
)


def _settings(tmp: Path) -> Settings:
    s = Settings(
        root=tmp,
        raw_cotahist=tmp / "raw",
        brasa_data=tmp / "brasa",
        canonical_market=tmp / "canonical" / "market_daily",
        raw_cvm=tmp / "raw_cvm",
        canonical_cvm=tmp / "canonical_cvm",
        canonical_identity=tmp / "canonical_identity",
        duckdb_path=tmp / "b3fund.duckdb",
    )
    ensure_runtime_dirs(s)
    return s


def _seed_table(
    d: date,
    *,
    n_rows: int = 3,
    symbol: str = "TEST3",
    source: str = "brasa-cotahist-yearly",
) -> pa.Table:
    """Canonical-shaped rows for one trade_date."""
    return pa.table(
        {
            "trade_date": pa.array([d] * n_rows, type=pa.date32()),
            "symbol": pa.array([symbol] * n_rows),
            "isin": pa.array(["BRTESTACNOR0"] * n_rows),
            "instrument_market": pa.array([10] * n_rows, type=pa.int64()),
            "bdi_code": pa.array([2] * n_rows, type=pa.int64()),
            "specification_code": pa.array(["ON"] * n_rows),
            "corporation_name": pa.array(["TEST"] * n_rows),
            "currency": pa.array(["R$"] * n_rows),
            "open": pa.array([10.0] * n_rows),
            "high": pa.array([11.0] * n_rows),
            "low": pa.array([9.0] * n_rows),
            "average": pa.array([10.0] * n_rows),
            "close": pa.array([10.5] * n_rows),
            "best_bid": pa.array([10.4] * n_rows),
            "best_ask": pa.array([10.6] * n_rows),
            "trade_count": pa.array([1] * n_rows, type=pa.int64()),
            "traded_quantity": pa.array([100] * n_rows, type=pa.int64()),
            "volume": pa.array([1000.0] * n_rows),
            "strike_price": pa.array([0.0] * n_rows),
            "maturity_date": pa.array([None] * n_rows, type=pa.date32()),
            "distribution_id": pa.array([1] * n_rows, type=pa.int64()),
            "regtype": pa.array(["01"] * n_rows),
            "days_to_settlement": pa.array([0] * n_rows, type=pa.int64()),
            "strike_price_adjustment_indicator": pa.array(["0"] * n_rows),
            "allocation_lot_size": pa.array([1] * n_rows, type=pa.int64()),
            "strike_price_in_points": pa.array([0.0] * n_rows),
            "source": pa.array([source] * n_rows),
            "source_file": pa.array(["COTAHIST_A2026.ZIP"] * n_rows),
            "ingested_at": pa.array([datetime(2026, 1, 1)] * n_rows, type=pa.timestamp("us")),
            "year": pa.array([d.year] * n_rows, type=pa.int32()),
        }
    )


def _refresh(settings: Settings) -> None:
    con = connect(settings.duckdb_path, read_only=False)
    try:
        refresh_market_view(con, canonical_glob(settings.canonical_market))
    finally:
        con.close()


def _seed_day(settings: Settings, d: date, *, n_rows: int = 3, symbol: str = "TEST3") -> None:
    """Write a minimal year partition containing one trade_date."""
    write_year_partition(settings.canonical_market, d.year, _seed_table(d, n_rows=n_rows, symbol=symbol))
    _refresh(settings)


def _brasa_like_table(d: date, *, n: int = 5, bad: bool = False) -> pa.Table:
    """Raw-ish Brasa schema before normalize."""
    symbols = [""] * n if bad else [f"SYM{i}" for i in range(n)]
    return pa.table(
        {
            "refdate": pa.array([d] * n, type=pa.date32()),
            "symbol": pa.array(symbols),
            "isin": pa.array(["BRXXXXACNOR0"] * n),
            "instrument_market": pa.array([10] * n, type=pa.int64()),
            "bdi_code": pa.array([2] * n, type=pa.int64()),
            "specification_code": pa.array(["ON"] * n),
            "corporation_name": pa.array(["CORP"] * n),
            "trading_currency": pa.array(["R$"] * n),
            "open": pa.array([1.0] * n),
            "high": pa.array([2.0] * n),
            "low": pa.array([0.5] * n),
            "average": pa.array([1.2] * n),
            "close": pa.array([1.5] * n),
            "best_bid": pa.array([1.4] * n),
            "best_ask": pa.array([1.6] * n),
            "trade_quantity": pa.array([10] * n, type=pa.int64()),
            "traded_contracts": pa.array([1000] * n, type=pa.int64()),
            "volume": pa.array([1500.0] * n),
            "strike_price": pa.array([0.0] * n),
            "maturity_date": pa.array([None] * n, type=pa.date32()),
            "distribution_id": pa.array([1] * n, type=pa.int64()),
            "regtype": pa.array(["01"] * n),
            "days_to_settlement": pa.array([0] * n, type=pa.int64()),
            "strike_price_adjustment_indicator": pa.array(["0"] * n),
            "allocation_lot_size": pa.array([1] * n, type=pa.int64()),
            "strike_price_in_points": pa.array([0.0] * n),
        }
    )


class FakeProvider:
    def __init__(
        self,
        behavior: dict[date, str],
        *,
        rows: int = 5,
        cache: dict[date, pa.Table] | None = None,
    ) -> None:
        # behavior: date -> ok | not_available | failed | bad_parse
        self.behavior = behavior
        self.rows = rows
        self.cache = cache or {}
        self.fetch_calls: list[date] = []
        self.cache_calls: list[date] = []

    def info(self) -> ProviderInfo:
        return ProviderInfo(
            name="fake",
            package="fake-provider",
            version="0.0.0",
            template_yearly="x",
            template_daily="y",
        )

    def try_cached_daily(self, trade_date: date) -> DailyFetchResult | None:
        self.cache_calls.append(trade_date)
        table = self.cache.get(trade_date)
        if table is None or table.num_rows == 0:
            return None
        return DailyFetchResult(
            trade_date=trade_date,
            status="ok",
            table=table,
            source_file=f"COTAHIST_D{trade_date.strftime('%d%m%Y')}.ZIP",
            sha256="CACHE",
            download_status="cache_hit",
            process_status="cache",
            attempts=0,
        )

    def fetch_daily(self, trade_date: date, *, force: bool = False) -> DailyFetchResult:
        self.fetch_calls.append(trade_date)
        kind = self.behavior.get(trade_date, "not_available")
        if kind == "ok":
            table = _brasa_like_table(trade_date, n=self.rows)
            self.cache[trade_date] = table
            return DailyFetchResult(
                trade_date=trade_date,
                status="ok",
                table=table,
                source_file=f"COTAHIST_D{trade_date.strftime('%d%m%Y')}.ZIP",
                sha256="ABC",
                download_status="passed",
                process_status="passed",
            )
        if kind == "bad_parse":
            return DailyFetchResult(
                trade_date=trade_date,
                status="ok",
                table=_brasa_like_table(trade_date, n=self.rows, bad=True),
                source_file=f"COTAHIST_D{trade_date.strftime('%d%m%Y')}.ZIP",
                sha256="BAD",
                download_status="passed",
                process_status="passed",
            )
        if kind == "not_available":
            return DailyFetchResult(
                trade_date=trade_date,
                status="not_available",
                error="HTTP 404",
                download_status="not_available",
            )
        return DailyFetchResult(
            trade_date=trade_date,
            status="failed",
            error="boom",
            download_status="failed",
        )


def _count_rows(settings: Settings) -> int:
    con = connect(settings.duckdb_path, read_only=False)
    try:
        refresh_market_view(con, canonical_glob(settings.canonical_market))
        return int(con.execute("SELECT COUNT(*) FROM market_daily").fetchone()[0])
    finally:
        con.close()


def test_scenario_a_and_b_insert_then_idempotent(tmp_path: Path) -> None:
    """A: D+1 available → inserted. B: re-run → 0 new rows."""
    settings = _settings(tmp_path)
    d0 = date(2026, 8, 11)  # Tuesday session
    d1 = date(2026, 8, 12)  # Wednesday session
    _seed_day(settings, d0, n_rows=10)
    assert max_canonical_trade_date(settings.duckdb_path, settings.canonical_market) == d0

    fake = FakeProvider({d1: "ok"}, rows=7)
    r1 = update_market(
        settings,
        from_date=d1,
        to_date=d1,
        provider=fake,  # type: ignore[arg-type]
        use_lock=False,
        log=lambda _m: None,
    )
    assert r1.processed == 1
    assert r1.new_rows == 7
    assert max_canonical_trade_date(settings.duckdb_path, settings.canonical_market) == d1
    rows_after = _count_rows(settings)
    assert rows_after == 17

    fake2 = FakeProvider({d1: "ok"}, rows=7)
    r2 = update_market(
        settings,
        from_date=d1,
        to_date=d1,
        provider=fake2,  # type: ignore[arg-type]
        use_lock=False,
        log=lambda _m: None,
    )
    assert r2.processed == 0
    assert r2.skipped >= 1
    assert r2.new_rows == 0
    assert fake2.fetch_calls == []  # skipped before fetch
    assert _count_rows(settings) == rows_after


def test_scenario_c_no_session(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    d0 = date(2026, 8, 7)  # Friday
    sunday = date(2026, 8, 9)
    _seed_day(settings, d0)
    fake = FakeProvider({})
    r = update_market(
        settings,
        from_date=sunday,
        to_date=sunday,
        provider=fake,  # type: ignore[arg-type]
        use_lock=False,
        log=lambda _m: None,
    )
    assert r.no_session == 1
    assert r.results[0].status == "no_session"
    assert fake.fetch_calls == []
    assert _count_rows(settings) == 3


def test_scenario_d_not_available(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    d0 = date(2026, 8, 11)
    d1 = date(2026, 8, 12)
    _seed_day(settings, d0)
    fake = FakeProvider({d1: "not_available"})
    r = update_market(
        settings,
        from_date=d1,
        to_date=d1,
        provider=fake,  # type: ignore[arg-type]
        use_lock=False,
        log=lambda _m: None,
    )
    assert r.not_available == 1
    assert r.results[0].status == "not_available"
    assert max_canonical_trade_date(settings.duckdb_path, settings.canonical_market) == d0
    assert _count_rows(settings) == 3


def test_scenario_e_parser_fail_keeps_canonical(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    d0 = date(2026, 8, 11)
    d1 = date(2026, 8, 12)
    _seed_day(settings, d0, n_rows=4)
    before = _count_rows(settings)
    fake = FakeProvider({d1: "bad_parse"})
    r = update_market(
        settings,
        from_date=d1,
        to_date=d1,
        provider=fake,  # type: ignore[arg-type]
        use_lock=False,
        log=lambda _m: None,
    )
    assert r.failed == 1
    assert r.results[0].status == "failed"
    assert _count_rows(settings) == before
    assert max_canonical_trade_date(settings.duckdb_path, settings.canonical_market) == d0


def test_scenario_f_year_rollover(tmp_path: Path) -> None:
    """Year partition rollover within known calendar (2025 → 2026)."""
    settings = _settings(tmp_path)
    d0 = date(2025, 12, 30)
    d1 = date(2026, 1, 2)  # first 2026 B3 session after new year
    from b3fund.market.calendar import is_b3_session

    assert is_b3_session(d1)

    _seed_day(settings, d0, n_rows=2)
    fake = FakeProvider({d1: "ok"}, rows=4)
    r = update_market(
        settings,
        from_date=d1,
        to_date=d1,
        provider=fake,  # type: ignore[arg-type]
        use_lock=False,
        log=lambda _m: None,
    )
    assert r.processed == 1
    assert (settings.canonical_market / "year=2025" / "part-0.parquet").is_file()
    assert (settings.canonical_market / "year=2026" / "part-0.parquet").is_file()
    assert max_canonical_trade_date(settings.duckdb_path, settings.canonical_market) == d1


def test_update_lock_blocks_second_instance(tmp_path: Path) -> None:
    lock_path = tmp_path / "data" / ".lock"
    with UpdateLock(lock_path), pytest.raises(UpdateLockError):
        UpdateLock(lock_path).acquire()


def test_scenario_g_stale_metadata_recovers(tmp_path: Path) -> None:
    """
    G — metadata processed + date missing from canonical → recover D+1,D+2.

    YEARLY ends at D; daily published D+1,D+2; yearly re-ingest drops them;
    update must republish despite stale processed metadata.
    """
    from datetime import datetime

    from b3fund.storage.writer import get_daily_metadata, upsert_daily_metadata

    settings = _settings(tmp_path)
    d = date(2026, 8, 10)
    d1 = date(2026, 8, 11)
    d2 = date(2026, 8, 12)
    assert d1.weekday() < 5 and d2.weekday() < 5

    # Build full year partition D+D1+D2 then mark metadata processed
    rows_d = _seed_table(d, n_rows=2, source="brasa-cotahist-yearly", symbol="Y0")
    rows_d1 = _seed_table(d1, n_rows=3, source="brasa-cotahist-daily", symbol="D1")
    rows_d2 = _seed_table(d2, n_rows=4, source="brasa-cotahist-daily", symbol="D2")
    write_year_partition(
        settings.canonical_market,
        2026,
        pa.concat_tables([rows_d, rows_d1, rows_d2], promote_options="default"),
    )
    _refresh(settings)
    now = datetime(2026, 8, 12)
    for day, n in ((d1, 3), (d2, 4)):
        upsert_daily_metadata(
            settings.duckdb_path,
            trade_date=day,
            source="brasa-cotahist-daily",
            provider="fake-provider",
            provider_version="0.0.0",
            status="processed",
            download_status="passed",
            process_status="passed",
            canonical_status="published",
            sha256="X",
            row_count=n,
            source_file=f"COTAHIST_D{day.strftime('%d%m%Y')}.ZIP",
            updated_at=now,
            error=None,
            canonical_glob_pattern=canonical_glob(settings.canonical_market),
        )

    assert _count_rows(settings) == 9
    assert max_canonical_trade_date(settings.duckdb_path, settings.canonical_market) == d2

    # Simulate yearly re-ingest ending at D only
    write_year_partition(settings.canonical_market, 2026, rows_d)
    _refresh(settings)
    assert max_canonical_trade_date(settings.duckdb_path, settings.canonical_market) == d
    assert get_daily_metadata(settings.duckdb_path, d1)["status"] == "processed"
    assert get_daily_metadata(settings.duckdb_path, d2)["status"] == "processed"

    cache = {
        d1: _brasa_like_table(d1, n=3),
        d2: _brasa_like_table(d2, n=4),
    }
    fake = FakeProvider({d1: "ok", d2: "ok"}, rows=3, cache=cache)
    r = update_market(
        settings,
        from_date=d1,
        to_date=d2,
        provider=fake,  # type: ignore[arg-type]
        use_lock=False,
        log=lambda _m: None,
    )
    # recovered via cache preferred (no mandatory fetch)
    assert r.processed == 2
    assert {x.status for x in r.results if x.trade_date in {d1, d2}} == {"recovered"}
    assert max_canonical_trade_date(settings.duckdb_path, settings.canonical_market) == d2
    # D (2) + D1 (3) + D2 (4)
    assert _count_rows(settings) == 2 + 3 + 4
    # no duplicate dates
    con = connect(settings.duckdb_path, read_only=False)
    try:
        refresh_market_view(con, canonical_glob(settings.canonical_market))
        n_dates = con.execute("SELECT COUNT(DISTINCT trade_date) FROM market_daily").fetchone()[0]
        assert int(n_dates) == 3
    finally:
        con.close()
    assert fake.cache_calls  # used cache path


def test_scenario_h_yearly_absorbs_daily(tmp_path: Path) -> None:
    """H — yearly rewrite containing former daily dates → yearly provenance, no dups."""
    settings = _settings(tmp_path)
    d = date(2026, 8, 10)
    d1 = date(2026, 8, 11)
    # Start with daily extension
    write_year_partition(
        settings.canonical_market,
        2026,
        pa.concat_tables(
            [
                _seed_table(d, n_rows=2, source="brasa-cotahist-yearly", symbol="Y0"),
                _seed_table(d1, n_rows=5, source="brasa-cotahist-daily", symbol="DD"),
            ],
            promote_options="default",
        ),
    )
    _refresh(settings)
    assert _count_rows(settings) == 7

    # Yearly consolidates D and D1
    yearly = pa.concat_tables(
        [
            _seed_table(d, n_rows=2, source="brasa-cotahist-yearly", symbol="Y0"),
            _seed_table(d1, n_rows=5, source="brasa-cotahist-yearly", symbol="YY"),
        ],
        promote_options="default",
    )
    write_year_partition(settings.canonical_market, 2026, yearly)
    _refresh(settings)

    con = connect(settings.duckdb_path, read_only=False)
    try:
        refresh_market_view(con, canonical_glob(settings.canonical_market))
        n = con.execute("SELECT COUNT(*) FROM market_daily").fetchone()[0]
        assert int(n) == 7
        n_dates = con.execute("SELECT COUNT(DISTINCT trade_date) FROM market_daily").fetchone()[0]
        assert int(n_dates) == 2
        src = con.execute(
            "SELECT DISTINCT source FROM market_daily WHERE trade_date = ?",
            [d1],
        ).fetchall()
        assert src == [("brasa-cotahist-yearly",)]
    finally:
        con.close()

    # update should skip D1 as already present (yearly absorbed)
    fake = FakeProvider({d1: "ok"})
    r = update_market(
        settings,
        from_date=d1,
        to_date=d1,
        provider=fake,  # type: ignore[arg-type]
        use_lock=False,
        log=lambda _m: None,
    )
    assert r.skipped == 1
    assert r.new_rows == 0
    assert fake.fetch_calls == []


def test_scenario_i_calendar_unknown(tmp_path: Path) -> None:
    """I — beyond calendar coverage is calendar_unknown, not Mon–Fri session."""
    from b3fund.market.calendar import SessionClass, calendar_coverage, classify_b3_day

    settings = _settings(tmp_path)
    _start, end = calendar_coverage()
    beyond = date(end.year + 1, 3, 2)  # weekday-ish after coverage
    assert classify_b3_day(beyond) is SessionClass.CALENDAR_UNKNOWN

    _seed_day(settings, date(2026, 8, 11), n_rows=1)
    fake = FakeProvider({beyond: "ok"})
    r = update_market(
        settings,
        from_date=beyond,
        to_date=beyond,
        provider=fake,  # type: ignore[arg-type]
        use_lock=False,
        log=lambda _m: None,
    )
    assert r.calendar_unknown == 1
    assert r.results[0].status == "calendar_unknown"
    assert fake.fetch_calls == []
    assert max_canonical_trade_date(settings.duckdb_path, settings.canonical_market) == date(
        2026, 8, 11
    )


def test_scenario_j_idempotent_after_recovery(tmp_path: Path) -> None:
    """J — after G recovery, second update adds 0 rows."""
    from datetime import datetime

    from b3fund.storage.writer import upsert_daily_metadata

    settings = _settings(tmp_path)
    d = date(2026, 8, 10)
    d1 = date(2026, 8, 11)
    rows_d = _seed_table(d, n_rows=2, source="brasa-cotahist-yearly")
    write_year_partition(settings.canonical_market, 2026, rows_d)
    _refresh(settings)
    upsert_daily_metadata(
        settings.duckdb_path,
        trade_date=d1,
        source="brasa-cotahist-daily",
        provider="fake-provider",
        provider_version="0.0.0",
        status="processed",
        download_status="passed",
        process_status="passed",
        canonical_status="published",
        sha256="X",
        row_count=3,
        source_file="COTAHIST_D11082026.ZIP",
        updated_at=datetime(2026, 8, 12),
        error=None,
        canonical_glob_pattern=canonical_glob(settings.canonical_market),
    )
    cache = {d1: _brasa_like_table(d1, n=3)}
    fake = FakeProvider({d1: "ok"}, rows=3, cache=cache)
    r1 = update_market(
        settings,
        from_date=d1,
        to_date=d1,
        provider=fake,  # type: ignore[arg-type]
        use_lock=False,
        log=lambda _m: None,
    )
    assert r1.processed == 1
    rows = _count_rows(settings)
    fake2 = FakeProvider({d1: "ok"}, rows=3, cache=cache)
    r2 = update_market(
        settings,
        from_date=d1,
        to_date=d1,
        provider=fake2,  # type: ignore[arg-type]
        use_lock=False,
        log=lambda _m: None,
    )
    assert r2.processed == 0
    assert r2.skipped == 1
    assert r2.new_rows == 0
    assert _count_rows(settings) == rows
    assert fake2.fetch_calls == []
