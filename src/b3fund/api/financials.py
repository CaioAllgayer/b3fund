"""Financials query + PIT quality metadata for the API."""

from __future__ import annotations

from datetime import date
from typing import Any

import pandas as pd

from b3fund.config import Settings
from b3fund.cvm.point_in_time import get_financials_as_of, list_filings_as_of
from b3fund.identity.resolve import ResolvedInstrument
from b3fund.storage.connection import connect


def financials_payload(
    inst: ResolvedInstrument,
    *,
    as_of: date,
    settings: Settings,
    statement: str | None,
    scope: str | None,
    filing_type: str | None,
) -> dict[str, Any]:
    filings = list_filings_as_of(
        cvm_code=inst.cvm_code,
        as_of=as_of,
        settings=settings,
        filing_type=filing_type,
    )
    filing_rows = _filings_json(filings)
    quality = assess_pit_quality(inst.cvm_code, as_of=as_of, settings=settings, filings=filings)

    body: dict[str, Any] = {
        "company_id": inst.company_id,
        "cvm_code": inst.cvm_code,
        "cnpj": inst.cnpj,
        "as_of": as_of.isoformat(),
        "methodology": {
            "id": "available_at_le_as_of_max_version",
            "version": "1",
            "available_at_field": "DT_RECEB",
        },
        "pit": quality,
        "filings": filing_rows,
        "available_statements": [],
        "lines": None,
    }

    if statement is None:
        statement = "DRE"
        scope = scope or "consolidated"

    if statement:
        lines = get_financials_as_of(
            cvm_code=inst.cvm_code,
            as_of=as_of,
            settings=settings,
            filing_type=filing_type,
            statement_type=statement,
            scope=scope,
        )
        body["lines"] = _lines_json(lines)
        body["available_statements"] = [statement.upper()]
    else:
        body["available_statements"] = _available_statements(inst.cvm_code, settings)
    return body


def assess_pit_quality(
    cvm_code: str,
    *,
    as_of: date,
    settings: Settings,
    filings: pd.DataFrame,
) -> dict[str, Any]:
    """
    Distinguish filing-level PIT (always applied) from line-level reconstructability.

    CVM yearly packages often keep only the latest version of statement lines.
    """
    if filings.empty:
        return {
            "quality": "no_filings",
            "note": "no filings with available_at <= as_of",
            "line_versions_missing": 0,
        }
    con = connect(settings.duckdb_path, read_only=True)
    try:
        missing = 0
        checked = 0
        for r in filings.itertuples(index=False):
            fid = getattr(r, "filing_id", None)
            if not fid:
                continue
            checked += 1
            n = con.execute(
                "SELECT COUNT(*) FROM financial_statement_lines WHERE filing_id = ?",
                [str(fid)],
            ).fetchone()
            if n and int(n[0] or 0) == 0:
                missing += 1
    finally:
        con.close()

    if missing == 0:
        quality = "filing_and_lines"
        note = "selected filings have statement lines in the canonical store"
    elif missing == checked:
        quality = "filings_only"
        note = (
            "filings are point-in-time, but statement lines for the selected versions "
            "are absent (CVM yearly package often keeps only the latest line version)"
        )
    else:
        quality = "partial_lines"
        note = (
            f"{missing} of {checked} selected filings have no statement lines; "
            "do not treat missing values as zero"
        )
    return {
        "quality": quality,
        "note": note,
        "filings_checked": checked,
        "line_versions_missing": missing,
        "as_of": as_of.isoformat(),
        "cvm_code": str(cvm_code),
    }


def _available_statements(cvm_code: str, settings: Settings) -> list[str]:
    con = connect(settings.duckdb_path, read_only=True)
    try:
        df = con.execute(
            """
            SELECT DISTINCT statement_type
            FROM financial_statement_lines
            WHERE CAST(regexp_replace(CAST(cvm_code AS VARCHAR), '[^0-9]', '', 'g') AS BIGINT) = ?
            ORDER BY 1
            """,
            [int(str(cvm_code).lstrip("0") or "0")],
        ).df()
    finally:
        con.close()
    return [str(x) for x in df["statement_type"].tolist()] if not df.empty else []


def _filings_json(df: pd.DataFrame) -> list[dict[str, Any]]:
    if df.empty:
        return []
    keep = [
        c
        for c in (
            "filing_id",
            "filing_type",
            "reference_date",
            "version",
            "available_at",
            "id_doc",
            "source",
        )
        if c in df.columns
    ]
    out: list[dict[str, Any]] = []
    for rec in df[keep].to_dict("records"):
        item: dict[str, Any] = {str(k): _jsonable(v) for k, v in rec.items()}
        out.append(item)
    return out


def _lines_json(df: pd.DataFrame) -> list[dict[str, Any]]:
    if df.empty:
        return []
    keep = [
        c
        for c in (
            "filing_id",
            "filing_type",
            "statement_type",
            "scope",
            "account_code",
            "account_name",
            "period_start",
            "period_end",
            "reference_date",
            "available_at",
            "version",
            "order_exercise",
            "value",
            "original_value",
            "original_scale",
            "currency",
        )
        if c in df.columns
    ]
    return [
        {str(k): _jsonable(v) for k, v in rec.items()} for rec in df[keep].to_dict("records")
    ]


def _jsonable(v: object) -> object:
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return None
    if hasattr(v, "isoformat"):
        return v.isoformat()  # type: ignore[no-any-return]
    if hasattr(v, "item"):
        try:
            return v.item()
        except Exception:  # noqa: BLE001
            return str(v)
    return v
