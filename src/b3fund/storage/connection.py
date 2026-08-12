"""DuckDB connection helpers."""

from __future__ import annotations

from pathlib import Path

import duckdb

from b3fund.storage.schema import DAILY_METADATA_DDL, METADATA_DDL

_EMPTY_MARKET_SQL = """
CREATE VIEW market_daily AS
SELECT
  CAST(NULL AS DATE) AS trade_date,
  CAST(NULL AS VARCHAR) AS symbol,
  CAST(NULL AS VARCHAR) AS isin,
  CAST(NULL AS BIGINT) AS instrument_market,
  CAST(NULL AS BIGINT) AS bdi_code,
  CAST(NULL AS VARCHAR) AS specification_code,
  CAST(NULL AS VARCHAR) AS corporation_name,
  CAST(NULL AS VARCHAR) AS currency,
  CAST(NULL AS DOUBLE) AS open,
  CAST(NULL AS DOUBLE) AS high,
  CAST(NULL AS DOUBLE) AS low,
  CAST(NULL AS DOUBLE) AS average,
  CAST(NULL AS DOUBLE) AS close,
  CAST(NULL AS DOUBLE) AS best_bid,
  CAST(NULL AS DOUBLE) AS best_ask,
  CAST(NULL AS BIGINT) AS trade_count,
  CAST(NULL AS BIGINT) AS traded_quantity,
  CAST(NULL AS DOUBLE) AS volume,
  CAST(NULL AS DOUBLE) AS strike_price,
  CAST(NULL AS DATE) AS maturity_date,
  CAST(NULL AS BIGINT) AS distribution_id,
  CAST(NULL AS VARCHAR) AS regtype,
  CAST(NULL AS BIGINT) AS days_to_settlement,
  CAST(NULL AS VARCHAR) AS strike_price_adjustment_indicator,
  CAST(NULL AS BIGINT) AS allocation_lot_size,
  CAST(NULL AS DOUBLE) AS strike_price_in_points,
  CAST(NULL AS VARCHAR) AS source,
  CAST(NULL AS VARCHAR) AS source_file,
  CAST(NULL AS TIMESTAMP) AS ingested_at,
  CAST(NULL AS INTEGER) AS year
WHERE 1 = 0
"""


def connect(
    db_path: Path,
    *,
    read_only: bool = False,
    retries: int = 8,
) -> duckdb.DuckDBPyConnection:
    """Open DuckDB, retrying briefly if the file is locked by serve/update."""
    import time

    db_path = Path(db_path)
    if not read_only:
        db_path.parent.mkdir(parents=True, exist_ok=True)
    last: Exception | None = None
    delay = 0.15
    for _ in range(max(1, retries)):
        try:
            return duckdb.connect(str(db_path), read_only=read_only)
        except Exception as exc:  # noqa: BLE001
            last = exc
            msg = str(exc).lower()
            if "lock" not in msg and "conflicting" not in msg and "being used" not in msg:
                raise
            time.sleep(delay)
            delay = min(delay * 1.6, 2.0)
    assert last is not None
    raise last


def init_catalog(con: duckdb.DuckDBPyConnection, canonical_glob: str) -> None:
    """Ensure metadata tables and market_daily view exist."""
    con.execute(METADATA_DDL)
    con.execute(DAILY_METADATA_DDL)
    con.execute("DROP VIEW IF EXISTS market_daily")

    # Detect any matching parquet files without failing on empty globs
    has_data = _glob_has_files(canonical_glob)
    if not has_data:
        con.execute(_EMPTY_MARKET_SQL)
        return

    path = _escape(canonical_glob)
    con.execute(
        f"""
        CREATE VIEW market_daily AS
        SELECT *
        FROM read_parquet('{path}', hive_partitioning=true, union_by_name=true)
        """
    )


def refresh_market_view(con: duckdb.DuckDBPyConnection, canonical_glob: str) -> None:
    init_catalog(con, canonical_glob)


def _escape(path: str) -> str:
    return path.replace("\\", "/").replace("'", "''")


def _glob_has_files(glob_pattern: str) -> bool:
    """Return True if at least one file matches a simple year=*/part-*.parquet pattern."""
    # Pattern is always: <root>/year=*/part-*.parquet
    normalized = glob_pattern.replace("\\", "/")
    if "/year=*/part-" in normalized:
        root = normalized.split("/year=*/")[0]
        base = Path(root)
        if not base.exists():
            return False
        return any(base.glob("year=*/part-*.parquet"))
    # fallback
    from glob import glob

    return bool(glob(glob_pattern)) or bool(glob(glob_pattern.replace("/", "\\")))
