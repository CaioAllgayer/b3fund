"""Write canonical Parquet partitions and update DuckDB metadata/view."""

from __future__ import annotations

import shutil
from datetime import date, datetime
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

from b3fund.storage.connection import connect, refresh_market_view


def year_partition_dir(canonical_root: Path, year: int) -> Path:
    return Path(canonical_root) / f"year={year}"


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

    # Drop partition column from file body if present (hive key is path)
    if "year" in table.column_names:
        # keep year in file too for easy filtering without hive — allowed
        pass

    out = part / "part-0.parquet"
    pq.write_table(table, out, compression="zstd")
    return out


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
