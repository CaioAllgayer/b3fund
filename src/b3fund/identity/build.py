"""Build identity companies/listings from CVM cadastro + FCA. No fuzzy names."""

from __future__ import annotations

from datetime import date, datetime

import pandas as pd
import pyarrow as pa

from b3fund.providers.cvm.parse import company_id_from_cvm

FINANCIAL_TOKENS = (
    "BANCO",
    "BANCOS",
    "FINANCEIR",
    "INTERMEDIACAO FINANCEIRA",
    "INTERMEDIAÇÃO FINANCEIRA",
    "SEGURO",
    "SEGURADOR",
    "PREVIDEN",
    "HOLDINGS FINANCEIR",
)


def economic_type(sector: object, legal_name: object = "") -> str:
    blob = f"{sector or ''} {legal_name or ''}".upper()
    if any(tok in blob for tok in FINANCIAL_TOKENS):
        return "financial"
    return "non_financial"


def dedup_companies(raw: pd.DataFrame, *, ingested_at: datetime) -> tuple[pd.DataFrame, pd.DataFrame]:
    """One row per cvm_code. Issues recorded; no silent merge of distinct CNPJs."""
    if raw.empty:
        return raw.copy(), _empty_issues()
    df = raw.copy()
    df["cvm_code"] = df["cvm_code"].astype(str)
    issues: list[dict[str, object]] = []
    picked: list[pd.Series] = []

    for cvm, grp in df.groupby("cvm_code", sort=False):
        cnpjs = sorted({str(x) for x in grp["cnpj"].dropna() if str(x)})
        if len(cnpjs) > 1:
            issues.append(
                {
                    "issue_type": "cvm_multiple_cnpj",
                    "ticker": None,
                    "cvm_code": str(cvm),
                    "cnpj": ",".join(cnpjs),
                    "detail": "same cvm_code has more than one CNPJ in cadastro; kept highest-rank row",
                    "source": "cvm-cad",
                    "ingested_at": ingested_at.replace(tzinfo=None),
                }
            )
        picked.append(_rank_company_row(grp))

    out = pd.DataFrame(picked).reset_index(drop=True)
    out["economic_type"] = [
        economic_type(s, n)
        for s, n in zip(out.get("sector_activity", []), out.get("legal_name", []), strict=False)
    ]
    out["company_id"] = out["cvm_code"].map(lambda c: company_id_from_cvm(str(c)))
    return out, pd.DataFrame(issues) if issues else _empty_issues()


def _rank_company_row(grp: pd.DataFrame) -> pd.Series:
    def score(row: pd.Series) -> tuple[int, date]:
        sit = str(row.get("status") or "").upper()
        ativo = 1 if "ATIVO" in sit and "CANCEL" not in sit else 0
        rd = row.get("registration_date")
        if isinstance(rd, datetime):
            rd = rd.date()
        if not isinstance(rd, date):
            rd = date.min
        return (ativo, rd)

    return max((r for _, r in grp.iterrows()), key=score)


def collapse_listings(
    raw: pd.DataFrame,
    companies: pd.DataFrame,
    *,
    ingested_at: datetime,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """
    Collapse FCA document rows into listings.

    Join company by CNPJ (official). If CNPJ unknown in companies: do not invent cvm_code.
    Ticker mapped to two CNPJs with overlapping windows → conflict, not mapped.
    """
    issues: list[dict[str, object]] = []
    if raw.empty:
        return _empty_listings_df(), _empty_issues()

    cnpj_to_company = {}
    if not companies.empty:
        for r in companies.itertuples(index=False):
            cn = str(getattr(r, "cnpj", "") or "")
            if cn and cn not in cnpj_to_company:
                cnpj_to_company[cn] = r

    # fill cvm from companies when FCA geral missed it
    rows = raw.copy()
    filled_cvm: list[str] = []
    filled_cid: list[str] = []
    for r in rows.itertuples(index=False):
        cn = str(r.cnpj or "")
        cv = str(r.cvm_code or "")
        cid = str(r.company_id or "")
        if (not cv or not cid) and cn in cnpj_to_company:
            co = cnpj_to_company[cn]
            cv = str(co.cvm_code)
            cid = str(co.company_id)
        filled_cvm.append(cv)
        filled_cid.append(cid)
    rows["cvm_code"] = filled_cvm
    rows["company_id"] = filled_cid

    missing = rows[rows["cvm_code"].astype(str).str.len() == 0]
    for r in missing.itertuples(index=False):
        issues.append(
            {
                "issue_type": "listing_cnpj_not_in_cadastro",
                "ticker": r.ticker,
                "cvm_code": None,
                "cnpj": r.cnpj,
                "detail": "FCA listing CNPJ not present in CVM cadastro snapshot; not mapped",
                "source": "cvm-fca",
                "ingested_at": ingested_at.replace(tzinfo=None),
            }
        )
    rows = rows[rows["cvm_code"].astype(str).str.len() > 0].copy()

    # collapse same ticker+cnpj+class across FCA versions
    collapsed_rows: list[dict[str, object]] = []
    key_cols = ["ticker", "cnpj", "share_class", "share_class_detail"]
    if rows.empty:
        return _empty_listings_df(), pd.DataFrame(issues) if issues else _empty_issues()

    rows["share_class_detail"] = rows["share_class_detail"].fillna("")
    for key, grp in rows.groupby(key_cols, dropna=False):
        ticker, cnpj, klass, detail = key
        starts = [d for d in grp["listed_from"].tolist() if d is not None and not pd.isna(d)]
        ends = [d for d in grp["listed_to"].tolist() if d is not None and not pd.isna(d)]
        open_ended = grp["listed_to"].isna().any() or any(
            x is None for x in grp["listed_to"].tolist()
        )
        latest = grp.sort_values(
            ["document_reference_date", "document_version"], ascending=False
        ).iloc[0]
        collapsed_rows.append(
            {
                "ticker": ticker,
                "company_id": latest["company_id"],
                "cvm_code": latest["cvm_code"],
                "cnpj": cnpj,
                "share_class": klass,
                "share_class_detail": detail or None,
                "unit_composition": latest.get("unit_composition"),
                "segment": latest.get("segment"),
                "isin": None,
                "listed_from": min(starts) if starts else None,
                "listed_to": None if open_ended or not ends else max(ends),
                "mapping_status": "mapped",
                "source": "cvm-fca",
                "source_file": latest.get("source_file"),
                "ingested_at": ingested_at.replace(tzinfo=None),
            }
        )

    listings = pd.DataFrame(collapsed_rows)

    # ticker → overlapping distinct companies = conflict
    if not listings.empty:
        conflict_tickers: set[str] = set()
        for ticker, grp in listings.groupby("ticker"):
            companies_n = grp[["cnpj", "company_id"]].drop_duplicates()
            if len(companies_n) <= 1:
                continue
            recs: list[dict[str, object]] = [
                {str(k): v for k, v in rec.items()} for rec in grp.to_dict("records")
            ]
            if _windows_overlap(recs):
                conflict_tickers.add(str(ticker))
                issues.append(
                    {
                        "issue_type": "ticker_cnpj_conflict",
                        "ticker": str(ticker),
                        "cvm_code": ",".join(sorted({str(x) for x in grp["cvm_code"]})),
                        "cnpj": ",".join(sorted({str(x) for x in grp["cnpj"]})),
                        "detail": "same ticker assigned to distinct CNPJs with overlapping windows; not mapped",
                        "source": "cvm-fca",
                        "ingested_at": ingested_at.replace(tzinfo=None),
                    }
                )
        if conflict_tickers:
            listings.loc[listings["ticker"].isin(conflict_tickers), "mapping_status"] = "conflict"

    return listings, pd.DataFrame(issues) if issues else _empty_issues()


def attach_isin_from_market(listings: pd.DataFrame, isin_by_ticker: dict[str, str]) -> pd.DataFrame:
    """ISIN is an attribute of the already-mapped ticker (COTAHIST), not a name match."""
    if listings.empty:
        return listings
    out = listings.copy()
    out["isin"] = out["ticker"].map(lambda t: isin_by_ticker.get(str(t)))
    return out


def _windows_overlap(rows: list[dict[str, object]]) -> bool:
    def interval(r: dict[str, object]) -> tuple[date, date]:
        a = r.get("listed_from") or date.min
        b = r.get("listed_to") or date.max
        if isinstance(a, datetime):
            a = a.date()
        if isinstance(b, datetime):
            b = b.date()
        if not isinstance(a, date):
            a = date.min
        if not isinstance(b, date):
            b = date.max
        return a, b

    for i in range(len(rows)):
        for j in range(i + 1, len(rows)):
            if rows[i].get("cnpj") == rows[j].get("cnpj"):
                continue
            a1, b1 = interval(rows[i])
            a2, b2 = interval(rows[j])
            if a1 <= b2 and a2 <= b1:
                return True
    return False


def _empty_issues() -> pd.DataFrame:
    return pd.DataFrame(
        columns=["issue_type", "ticker", "cvm_code", "cnpj", "detail", "source", "ingested_at"]
    )


def _empty_listings_df() -> pd.DataFrame:
    return pd.DataFrame(
        columns=[
            "ticker",
            "company_id",
            "cvm_code",
            "cnpj",
            "share_class",
            "share_class_detail",
            "unit_composition",
            "segment",
            "isin",
            "listed_from",
            "listed_to",
            "mapping_status",
            "source",
            "source_file",
            "ingested_at",
        ]
    )


def tables_from_frames(
    companies: pd.DataFrame, listings: pd.DataFrame, issues: pd.DataFrame
) -> tuple[pa.Table, pa.Table, pa.Table]:
    return (
        pa.Table.from_pandas(companies, preserve_index=False),
        pa.Table.from_pandas(listings, preserve_index=False),
        pa.Table.from_pandas(issues, preserve_index=False),
    )
