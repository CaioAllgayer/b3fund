"""Atomic Parquet writes and DuckDB views for identity + share capital."""

from __future__ import annotations

from pathlib import Path

import pyarrow as pa

from b3fund.storage.connection import connect
from b3fund.storage.cvm_writer import _atomic_write, _esc


def write_identity_table(canonical_identity: Path, name: str, table: pa.Table) -> Path:
    path = Path(canonical_identity) / name / "part-0.parquet"
    return _atomic_write(path, table)


def write_capital_partition(
    canonical_cvm: Path,
    *,
    filing_type: str,
    year: int,
    table: pa.Table,
) -> Path:
    path = (
        Path(canonical_cvm)
        / "share_capital"
        / f"filing_type={filing_type.upper()}"
        / f"year={year}"
        / "part-0.parquet"
    )
    return _atomic_write(path, table)


def refresh_identity_views(duckdb_path: Path, canonical_identity: Path, canonical_cvm: Path) -> None:
    ident = Path(canonical_identity).resolve().as_posix()
    cvm = Path(canonical_cvm).resolve().as_posix()
    con = connect(duckdb_path, read_only=False)
    try:
        for view, glob, exists in (
            (
                "identity_companies",
                f"{ident}/companies/part-*.parquet",
                list(Path(canonical_identity).glob("companies/part-*.parquet")),
            ),
            (
                "identity_listings",
                f"{ident}/listings/part-*.parquet",
                list(Path(canonical_identity).glob("listings/part-*.parquet")),
            ),
            (
                "identity_issues",
                f"{ident}/issues/part-*.parquet",
                list(Path(canonical_identity).glob("issues/part-*.parquet")),
            ),
            (
                "share_scale",
                f"{ident}/share_scale/part-*.parquet",
                list(Path(canonical_identity).glob("share_scale/part-*.parquet")),
            ),
            (
                "proventos",
                f"{ident}/proventos/part-*.parquet",
                list(Path(canonical_identity).glob("proventos/part-*.parquet")),
            ),
        ):
            con.execute(f"DROP VIEW IF EXISTS {view}")
            if exists:
                con.execute(
                    f"CREATE VIEW {view} AS SELECT * FROM read_parquet('{_esc(glob)}', union_by_name=true)"
                )
            else:
                con.execute(f"CREATE VIEW {view} AS SELECT CAST(NULL AS VARCHAR) AS ticker WHERE 1=0")

        con.execute("DROP VIEW IF EXISTS share_capital")
        cap_files = list(Path(canonical_cvm).glob("share_capital/**/part-*.parquet"))
        if cap_files:
            cap_glob = f"{cvm}/share_capital/**/part-*.parquet"
            con.execute(
                f"""
                CREATE VIEW share_capital AS
                SELECT * FROM read_parquet('{_esc(cap_glob)}', hive_partitioning=true, union_by_name=true)
                """
            )
        else:
            con.execute("CREATE VIEW share_capital AS SELECT CAST(NULL AS VARCHAR) AS cnpj WHERE 1=0")
    finally:
        con.close()
