"""Point-in-time financials resolver (no look-ahead)."""

from __future__ import annotations

from datetime import date

import pandas as pd

from b3fund.config import Settings, load_settings
from b3fund.storage.connection import connect
from b3fund.storage.cvm_writer import refresh_cvm_views


def get_financials_as_of(
    *,
    cvm_code: str | int,
    as_of: date,
    settings: Settings | None = None,
    filing_type: str | None = None,
    statement_type: str | None = None,
    scope: str | None = None,
    order_exercise: str = "ÚLTIMO",
    company_id: str | None = None,
) -> pd.DataFrame:
    """
    Return statement lines available on `as_of` for a company.

    Rules:
    - Only rows with available_at IS NOT NULL AND available_at <= as_of
    - Among versions of the same logical filing period/statement, keep the
      latest version that was already available on as_of
      (max version with available_at <= as_of, per
       company + filing_type + reference_date + statement_type + scope + account + order)
    """
    settings = settings or load_settings()
    code = str(cvm_code).lstrip("0") or "0"
    _ensure_cvm_views(settings)

    con = connect(settings.duckdb_path, read_only=True)
    try:
        filters = [
            "available_at IS NOT NULL",
            "available_at <= ?",
            "CAST(regexp_replace(CAST(cvm_code AS VARCHAR), '[^0-9]', '', 'g') AS BIGINT) = ?",
        ]
        params: list[object] = [as_of, int(code)]

        if company_id:
            filters.append("company_id = ?")
            params.append(company_id)
        if filing_type:
            filters.append("upper(filing_type) = ?")
            params.append(filing_type.upper())
        if statement_type:
            filters.append("upper(statement_type) = ?")
            params.append(statement_type.upper())
        if scope:
            filters.append("lower(scope) = ?")
            params.append(scope.lower())
        if order_exercise:
            filters.append("upper(COALESCE(order_exercise, '')) = ?")
            params.append(order_exercise.upper())

        where = " AND ".join(filters)
        sql = f"""
        WITH eligible AS (
          SELECT *
          FROM financial_statement_lines
          WHERE {where}
        ),
        ranked AS (
          SELECT
            *,
            ROW_NUMBER() OVER (
              PARTITION BY
                company_id,
                filing_type,
                reference_date,
                statement_type,
                scope,
                account_code,
                COALESCE(order_exercise, ''),
                COALESCE(CAST(period_start AS VARCHAR), ''),
                COALESCE(CAST(period_end AS VARCHAR), '')
              ORDER BY version DESC, available_at DESC, filing_id DESC
            ) AS rn
          FROM eligible
        )
        SELECT * EXCLUDE (rn)
        FROM ranked
        WHERE rn = 1
        ORDER BY reference_date, statement_type, scope, account_code
        """
        return con.execute(sql, params).df()
    finally:
        con.close()


def _ensure_cvm_views(settings: Settings) -> None:
    """Refresh views only when missing (avoids RW open while RO connections exist)."""
    try:
        con = connect(settings.duckdb_path, read_only=True)
        try:
            names = {r[0] for r in con.execute("SHOW TABLES").fetchall()}
            # DuckDB lists views together with tables
            if "financial_statement_lines" in names and "financial_filings" in names:
                return
        finally:
            con.close()
    except Exception:  # noqa: BLE001
        pass
    refresh_cvm_views(settings.duckdb_path, settings.canonical_cvm)


def list_filings_as_of(
    *,
    cvm_code: str | int,
    as_of: date,
    settings: Settings | None = None,
    filing_type: str | None = None,
) -> pd.DataFrame:
    """Return filings available on as_of, latest version per reference_date/type."""
    settings = settings or load_settings()
    _ensure_cvm_views(settings)
    code = int(str(cvm_code).lstrip("0") or "0")
    con = connect(settings.duckdb_path, read_only=True)
    try:
        filters = [
            "available_at IS NOT NULL",
            "available_at <= ?",
            "CAST(regexp_replace(CAST(cvm_code AS VARCHAR), '[^0-9]', '', 'g') AS BIGINT) = ?",
        ]
        params: list[object] = [as_of, code]
        if filing_type:
            filters.append("upper(filing_type) = ?")
            params.append(filing_type.upper())
        where = " AND ".join(filters)
        sql = f"""
        WITH eligible AS (
          SELECT * FROM financial_filings WHERE {where}
        ),
        ranked AS (
          SELECT *,
            ROW_NUMBER() OVER (
              PARTITION BY company_id, filing_type, reference_date
              ORDER BY version DESC, available_at DESC, filing_id DESC
            ) AS rn
          FROM eligible
        )
        SELECT * EXCLUDE (rn) FROM ranked WHERE rn = 1
        ORDER BY reference_date, filing_type
        """
        return con.execute(sql, params).df()
    finally:
        con.close()
