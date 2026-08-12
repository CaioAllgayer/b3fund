"""Write CVM canonical parquet datasets and DuckDB views."""

from __future__ import annotations

import os
from datetime import datetime
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

from b3fund.storage.connection import connect
from b3fund.storage.schema import CVM_INGESTION_METADATA_DDL


def cvm_canonical_root(settings_root: Path) -> Path:
    return Path(settings_root) / "data" / "canonical" / "cvm"


def write_companies_table(canonical_root: Path, table: pa.Table) -> Path:
    path = Path(canonical_root) / "companies" / "part-0.parquet"
    return _atomic_write(path, table)


def write_filings_partition(
    canonical_root: Path,
    *,
    filing_type: str,
    year: int,
    table: pa.Table,
) -> Path:
    path = (
        Path(canonical_root)
        / "financial_filings"
        / f"filing_type={filing_type.upper()}"
        / f"year={year}"
        / "part-0.parquet"
    )
    return _atomic_write(path, table)


def write_lines_partition(
    canonical_root: Path,
    *,
    filing_type: str,
    year: int,
    table: pa.Table,
) -> Path:
    path = (
        Path(canonical_root)
        / "financial_statement_lines"
        / f"filing_type={filing_type.upper()}"
        / f"year={year}"
        / "part-0.parquet"
    )
    return _atomic_write(path, table)


def _atomic_write(path: Path, table: pa.Table) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    if tmp.exists():
        tmp.unlink()
    pq.write_table(table, tmp, compression="zstd")
    os.replace(tmp, path)
    return path


def refresh_cvm_views(duckdb_path: Path, canonical_root: Path) -> None:
    """Create/refresh DuckDB views over CVM canonical parquet."""
    root = Path(canonical_root).resolve().as_posix()
    con = connect(duckdb_path, read_only=False)
    try:
        con.execute(CVM_INGESTION_METADATA_DDL)
        companies = f"{root}/companies/part-*.parquet"
        filings = f"{root}/financial_filings/**/part-*.parquet"
        lines = f"{root}/financial_statement_lines/**/part-*.parquet"

        con.execute("DROP VIEW IF EXISTS companies")
        con.execute("DROP VIEW IF EXISTS financial_filings")
        con.execute("DROP VIEW IF EXISTS financial_statement_lines")

        if list(Path(canonical_root).glob("companies/part-*.parquet")):
            con.execute(
                f"""
                CREATE VIEW companies AS
                SELECT * FROM read_parquet('{_esc(companies)}', union_by_name=true)
                """
            )
        else:
            con.execute(
                """
                CREATE VIEW companies AS
                SELECT
                  CAST(NULL AS VARCHAR) AS company_id,
                  CAST(NULL AS VARCHAR) AS cvm_code
                WHERE 1=0
                """
            )

        if list(Path(canonical_root).glob("financial_filings/**/part-*.parquet")):
            con.execute(
                f"""
                CREATE VIEW financial_filings AS
                SELECT * FROM read_parquet('{_esc(filings)}', hive_partitioning=true, union_by_name=true)
                """
            )
        else:
            con.execute(
                """
                CREATE VIEW financial_filings AS
                SELECT CAST(NULL AS VARCHAR) AS filing_id WHERE 1=0
                """
            )

        if list(Path(canonical_root).glob("financial_statement_lines/**/part-*.parquet")):
            con.execute(
                f"""
                CREATE VIEW financial_statement_lines AS
                SELECT * FROM read_parquet('{_esc(lines)}', hive_partitioning=true, union_by_name=true)
                """
            )
        else:
            con.execute(
                """
                CREATE VIEW financial_statement_lines AS
                SELECT CAST(NULL AS VARCHAR) AS filing_id WHERE 1=0
                """
            )
    finally:
        con.close()


def upsert_cvm_ingestion_metadata(
    duckdb_path: Path,
    *,
    artifact_key: str,
    kind: str,
    year: int | None,
    filename: str,
    sha256: str,
    file_size: int,
    status: str,
    processed_at: datetime,
    row_count_filings: int | None = None,
    row_count_lines: int | None = None,
    notes: str = "",
) -> None:
    con = connect(duckdb_path, read_only=False)
    try:
        con.execute(CVM_INGESTION_METADATA_DDL)
        con.execute("DELETE FROM cvm_ingestion_metadata WHERE artifact_key = ?", [artifact_key])
        con.execute(
            """
            INSERT INTO cvm_ingestion_metadata (
                artifact_key, kind, year, filename, sha256, file_size, status,
                processed_at, row_count_filings, row_count_lines, notes
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                artifact_key,
                kind,
                year,
                filename,
                sha256,
                file_size,
                status,
                processed_at,
                row_count_filings,
                row_count_lines,
                notes,
            ],
        )
    finally:
        con.close()


def get_cvm_ingestion_metadata(duckdb_path: Path, artifact_key: str) -> dict | None:
    if not Path(duckdb_path).exists():
        return None
    con = connect(duckdb_path, read_only=True)
    try:
        tables = {r[0] for r in con.execute("SHOW TABLES").fetchall()}
        if "cvm_ingestion_metadata" not in tables:
            return None
        row = con.execute(
            """
            SELECT artifact_key, kind, year, filename, sha256, file_size, status,
                   processed_at, row_count_filings, row_count_lines, notes
            FROM cvm_ingestion_metadata WHERE artifact_key = ?
            """,
            [artifact_key],
        ).fetchone()
        if not row:
            return None
        keys = [
            "artifact_key",
            "kind",
            "year",
            "filename",
            "sha256",
            "file_size",
            "status",
            "processed_at",
            "row_count_filings",
            "row_count_lines",
            "notes",
        ]
        return dict(zip(keys, row, strict=True))
    finally:
        con.close()


def list_cvm_ingestion_metadata(duckdb_path: Path) -> list[dict]:
    if not Path(duckdb_path).exists():
        return []
    con = connect(duckdb_path, read_only=True)
    try:
        tables = {r[0] for r in con.execute("SHOW TABLES").fetchall()}
        if "cvm_ingestion_metadata" not in tables:
            return []
        rows = con.execute(
            """
            SELECT artifact_key, kind, year, filename, sha256, file_size, status,
                   processed_at, row_count_filings, row_count_lines, notes
            FROM cvm_ingestion_metadata
            ORDER BY kind, year NULLS LAST, filename
            """
        ).fetchall()
        keys = [
            "artifact_key",
            "kind",
            "year",
            "filename",
            "sha256",
            "file_size",
            "status",
            "processed_at",
            "row_count_filings",
            "row_count_lines",
            "notes",
        ]
        return [dict(zip(keys, r, strict=True)) for r in rows]
    finally:
        con.close()


def _esc(path: str) -> str:
    return path.replace("\\", "/").replace("'", "''")
