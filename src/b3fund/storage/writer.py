"""Write canonical Parquet partitions and update DuckDB metadata/view."""

from __future__ import annotations

import os
import shutil
from datetime import date, datetime
from pathlib import Path

import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

from b3fund.storage.connection import connect, refresh_market_view


def year_partition_dir(canonical_root: Path, year: int) -> Path:
    return Path(canonical_root) / f"year={year}"


def year_partition_file(canonical_root: Path, year: int) -> Path:
    return year_partition_dir(canonical_root, year) / "part-0.parquet"


def write_year_partition(canonical_root: Path, year: int, table: pa.Table) -> Path:
    """
    Atomically replace the year=YYYY partition with a single parquet file.

    Removes any previous partition for that year to keep idempotent overwrites clean.
    """
    canonical_root = Path(canonical_root)
    canonical_root.mkdir(parents=True, exist_ok=True)
    part = year_partition_dir(canonical_root, year)
    if part.exists():
        shutil.rmtree(part)
    part.mkdir(parents=True, exist_ok=True)
    return _atomic_write_parquet(year_partition_file(canonical_root, year), table)


def _atomic_write_parquet(final_path: Path, table: pa.Table) -> Path:
    """Write parquet via temp file + os.replace (crash-safer than in-place rewrite)."""
    final_path = Path(final_path)
    final_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = final_path.with_suffix(final_path.suffix + ".tmp")
    if tmp.exists():
        tmp.unlink()
    pq.write_table(table, tmp, compression="zstd")
    os.replace(tmp, final_path)
    return final_path


def merge_day_into_year_partition(
    canonical_root: Path,
    day_table: pa.Table,
) -> Path:
    """
    Merge one (or more) daily trade_date slices into year=YYYY partition.

    - Creates year partition if missing (year rollover).
    - Drops any existing rows with the same trade_date(s) before append
      (idempotent re-publish of the same day; does NOT invent source dedup).
    - Atomic replace of part-0.parquet.
    """
    if day_table.num_rows == 0:
        raise ValueError("day_table is empty")
    if "trade_date" not in day_table.column_names or "year" not in day_table.column_names:
        raise ValueError("day_table must contain trade_date and year")

    years = set(day_table.column("year").to_pylist())
    if len(years) != 1:
        raise ValueError(f"day_table must cover a single year, got {years}")
    year = int(next(iter(years)))

    dates = set(day_table.column("trade_date").to_pylist())
    final = year_partition_file(canonical_root, year)

    if final.exists():
        existing = pq.read_table(final)
        # remove rows for dates we are (re)publishing
        keep_mask = pc.invert(pc.is_in(existing.column("trade_date"), value_set=pa.array(list(dates))))
        existing = existing.filter(keep_mask)
        combined = pa.concat_tables([existing, day_table], promote_options="default")
    else:
        combined = day_table

    return _atomic_write_parquet(final, combined)


def delete_year_partition(canonical_root: Path, year: int) -> None:
    part = year_partition_dir(canonical_root, year)
    if part.exists():
        shutil.rmtree(part)


def upsert_metadata(
    duckdb_path: Path,
    *,
    source_file: str,
    year: int,
    sha256: str,
    file_size: int,
    processed_at: datetime,
    provider: str,
    provider_version: str,
    status: str,
    row_count: int,
    first_date: date | None,
    last_date: date | None,
    notes: str = "",
    canonical_glob: str,
) -> None:
    con = connect(duckdb_path, read_only=False)
    try:
        refresh_market_view(con, canonical_glob)
        con.execute("DELETE FROM ingestion_metadata WHERE year = ?", [year])
        con.execute(
            """
            INSERT INTO ingestion_metadata (
                source_file, year, sha256, file_size, processed_at,
                provider, provider_version, status, row_count,
                first_date, last_date, notes
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                source_file,
                year,
                sha256,
                file_size,
                processed_at,
                provider,
                provider_version,
                status,
                row_count,
                first_date,
                last_date,
                notes,
            ],
        )
    finally:
        con.close()


def get_metadata_for_year(duckdb_path: Path, year: int) -> dict | None:
    if not Path(duckdb_path).exists():
        return None
    con = connect(duckdb_path, read_only=True)
    try:
        # metadata table may not exist yet
        tables = {r[0] for r in con.execute("SHOW TABLES").fetchall()}
        if "ingestion_metadata" not in tables:
            return None
        row = con.execute(
            """
            SELECT source_file, year, sha256, file_size, processed_at,
                   provider, provider_version, status, row_count,
                   first_date, last_date, notes
            FROM ingestion_metadata
            WHERE year = ?
            """,
            [year],
        ).fetchone()
        if not row:
            return None
        keys = [
            "source_file",
            "year",
            "sha256",
            "file_size",
            "processed_at",
            "provider",
            "provider_version",
            "status",
            "row_count",
            "first_date",
            "last_date",
            "notes",
        ]
        return dict(zip(keys, row, strict=True))
    finally:
        con.close()


def list_metadata(duckdb_path: Path) -> list[dict]:
    if not Path(duckdb_path).exists():
        return []
    con = connect(duckdb_path, read_only=True)
    try:
        tables = {r[0] for r in con.execute("SHOW TABLES").fetchall()}
        if "ingestion_metadata" not in tables:
            return []
        rows = con.execute(
            """
            SELECT source_file, year, sha256, file_size, processed_at,
                   provider, provider_version, status, row_count,
                   first_date, last_date, notes
            FROM ingestion_metadata
            ORDER BY year
            """
        ).fetchall()
        keys = [
            "source_file",
            "year",
            "sha256",
            "file_size",
            "processed_at",
            "provider",
            "provider_version",
            "status",
            "row_count",
            "first_date",
            "last_date",
            "notes",
        ]
        return [dict(zip(keys, r, strict=True)) for r in rows]
    finally:
        con.close()


def canonical_glob(canonical_root: Path) -> str:
    # DuckDB on Windows prefers forward slashes
    root = Path(canonical_root).resolve().as_posix()
    return f"{root}/year=*/part-*.parquet"


def upsert_daily_metadata(
    duckdb_path: Path,
    *,
    trade_date: date,
    source: str,
    provider: str,
    provider_version: str,
    status: str,
    download_status: str | None,
    process_status: str | None,
    canonical_status: str | None,
    sha256: str | None,
    row_count: int,
    source_file: str | None,
    updated_at: datetime,
    error: str | None,
    canonical_glob_pattern: str,
) -> None:
    con = connect(duckdb_path, read_only=False)
    try:
        refresh_market_view(con, canonical_glob_pattern)
        con.execute("DELETE FROM daily_update_metadata WHERE trade_date = ?", [trade_date])
        con.execute(
            """
            INSERT INTO daily_update_metadata (
                trade_date, source, provider, provider_version, status,
                download_status, process_status, canonical_status,
                sha256, row_count, source_file, updated_at, error
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                trade_date,
                source,
                provider,
                provider_version,
                status,
                download_status,
                process_status,
                canonical_status,
                sha256,
                row_count,
                source_file,
                updated_at,
                error,
            ],
        )
    finally:
        con.close()


def get_daily_metadata(duckdb_path: Path, trade_date: date) -> dict | None:
    if not Path(duckdb_path).exists():
        return None
    con = connect(duckdb_path, read_only=True)
    try:
        tables = {r[0] for r in con.execute("SHOW TABLES").fetchall()}
        if "daily_update_metadata" not in tables:
            return None
        row = con.execute(
            """
            SELECT trade_date, source, provider, provider_version, status,
                   download_status, process_status, canonical_status,
                   sha256, row_count, source_file, updated_at, error
            FROM daily_update_metadata
            WHERE trade_date = ?
            """,
            [trade_date],
        ).fetchone()
        if not row:
            return None
        keys = [
            "trade_date",
            "source",
            "provider",
            "provider_version",
            "status",
            "download_status",
            "process_status",
            "canonical_status",
            "sha256",
            "row_count",
            "source_file",
            "updated_at",
            "error",
        ]
        return dict(zip(keys, row, strict=True))
    finally:
        con.close()


def list_daily_metadata(
    duckdb_path: Path,
    *,
    status: str | None = None,
    limit: int | None = None,
) -> list[dict]:
    if not Path(duckdb_path).exists():
        return []
    con = connect(duckdb_path, read_only=True)
    try:
        tables = {r[0] for r in con.execute("SHOW TABLES").fetchall()}
        if "daily_update_metadata" not in tables:
            return []
        sql = """
            SELECT trade_date, source, provider, provider_version, status,
                   download_status, process_status, canonical_status,
                   sha256, row_count, source_file, updated_at, error
            FROM daily_update_metadata
        """
        params: list[object] = []
        if status:
            sql += " WHERE status = ?"
            params.append(status)
        sql += " ORDER BY trade_date DESC"
        if limit is not None:
            sql += f" LIMIT {int(limit)}"
        rows = con.execute(sql, params).fetchall()
        keys = [
            "trade_date",
            "source",
            "provider",
            "provider_version",
            "status",
            "download_status",
            "process_status",
            "canonical_status",
            "sha256",
            "row_count",
            "source_file",
            "updated_at",
            "error",
        ]
        return [dict(zip(keys, r, strict=True)) for r in rows]
    finally:
        con.close()


def max_canonical_trade_date(duckdb_path: Path, canonical_root: Path) -> date | None:
    """Return MAX(trade_date) from market_daily, or None if empty/missing."""
    if not any(Path(canonical_root).glob("year=*")):
        return None
    con = connect(duckdb_path, read_only=False)
    try:
        refresh_market_view(con, canonical_glob(canonical_root))
        row = con.execute("SELECT MAX(trade_date) FROM market_daily").fetchone()
        if not row or row[0] is None:
            return None
        value = row[0]
        if isinstance(value, date):
            return value
        return None
    finally:
        con.close()
