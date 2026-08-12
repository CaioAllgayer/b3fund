"""Join DT_RECEB from financial_filings onto share-capital rows."""

from __future__ import annotations

from datetime import date

import pandas as pd
import pyarrow as pa

from b3fund.config import Settings
from b3fund.storage.connection import connect


def attach_available_at(
    table: pa.Table,
    settings: Settings,
    *,
    filing_type: str,
    year: int,
) -> pa.Table:
    """
    available_at comes from the official filing meta (DT_RECEB), never from reference_date.

    Join: CNPJ + reference_date + version + filing_type.
    If unmatched, leave NULL (do not invent).
    Also fill cvm_code / company_id / filing_id from the filing when capital CSV omitted them.
    """
    df = table.to_pandas()
    if df.empty:
        return table
    filings = _load_filings(settings, filing_type=filing_type, year=year)
    if filings.empty:
        return pa.Table.from_pandas(df, preserve_index=False)

    filings = filings.copy()
    filings["cnpj"] = filings["cnpj"].astype(str)
    filings["version"] = filings["version"].astype(int)
    left = df.copy()
    left["cnpj"] = left["cnpj"].astype(str)
    left["version"] = left["version"].astype(int)
    merged = left.merge(
        filings,
        on=["cnpj", "reference_date", "version"],
        how="left",
        suffixes=("", "_fil"),
    )
    if "available_at_fil" in merged.columns:
        merged["available_at"] = merged["available_at_fil"]
    elif "available_at" not in merged.columns:
        merged["available_at"] = None

    def _blank(series: pd.Series) -> pd.Series:
        s = series.astype(str)
        return s.isin(["", "nan", "None", "0", "cvm-000000"])

    if "cvm_code_fil" in merged.columns:
        merged["cvm_code"] = merged["cvm_code_fil"].where(_blank(merged["cvm_code"]), merged["cvm_code"])
    if "company_id_fil" in merged.columns:
        merged["company_id"] = merged["company_id_fil"].where(
            _blank(merged["company_id"]), merged["company_id"]
        )
    if "filing_id_fil" in merged.columns:
        merged["filing_id"] = merged["filing_id_fil"].where(
            merged["filing_id_fil"].notna(), merged["filing_id"]
        )
    drop = [c for c in merged.columns if c.endswith("_fil")]
    merged = merged.drop(columns=drop)
    return pa.Table.from_pandas(merged, preserve_index=False)


def _load_filings(settings: Settings, *, filing_type: str, year: int) -> pd.DataFrame:
    part = (
        settings.canonical_cvm
        / "financial_filings"
        / f"filing_type={filing_type.upper()}"
        / f"year={year}"
        / "part-0.parquet"
    )
    if part.is_file():
        cols = ["filing_id", "company_id", "cvm_code", "cnpj", "reference_date", "version", "available_at"]
        df = pd.read_parquet(part)
        keep = [c for c in cols if c in df.columns]
        return df[keep]
    if not settings.duckdb_path.exists():
        return pd.DataFrame()
    try:
        con = connect(settings.duckdb_path, read_only=True)
        try:
            names = {r[0] for r in con.execute("SHOW TABLES").fetchall()}
            if "financial_filings" not in names:
                return pd.DataFrame()
            return con.execute(
                """
                SELECT filing_id, company_id, cvm_code, cnpj, reference_date, version, available_at
                FROM financial_filings
                WHERE upper(filing_type) = ?
                """,
                [filing_type.upper()],
            ).df()
        finally:
            con.close()
    except Exception:  # noqa: BLE001
        return pd.DataFrame()


def get_capital_as_of(
    *,
    company_id: str,
    as_of: date,
    settings: Settings,
) -> pd.DataFrame:
    """Latest share-capital snapshot with available_at <= as_of. No look-ahead."""
    from b3fund.storage.identity_writer import refresh_identity_views

    try:
        con = connect(settings.duckdb_path, read_only=True)
        try:
            names = {r[0] for r in con.execute("SHOW TABLES").fetchall()}
            if "share_capital" not in names:
                refresh_identity_views(
                    settings.duckdb_path, settings.canonical_identity, settings.canonical_cvm
                )
        finally:
            con.close()
    except Exception:  # noqa: BLE001
        refresh_identity_views(settings.duckdb_path, settings.canonical_identity, settings.canonical_cvm)

    con = connect(settings.duckdb_path, read_only=True)
    try:
        return con.execute(
            """
            WITH eligible AS (
              SELECT * FROM share_capital
              WHERE company_id = ?
                AND available_at IS NOT NULL
                AND available_at <= ?
            ),
            ranked AS (
              SELECT *,
                ROW_NUMBER() OVER (
                  PARTITION BY company_id
                  ORDER BY available_at DESC, version DESC, reference_date DESC
                ) AS rn
              FROM eligible
            )
            SELECT * EXCLUDE (rn) FROM ranked WHERE rn = 1
            """,
            [company_id, as_of],
        ).df()
    finally:
        con.close()
