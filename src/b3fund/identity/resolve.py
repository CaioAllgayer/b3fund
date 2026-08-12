"""Resolve ticker / CNPJ / CVM / company_id. Never fuzzy-match names."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

from b3fund.config import Settings, load_settings
from b3fund.storage.connection import connect
from b3fund.storage.identity_writer import refresh_identity_views


class ResolveError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class ResolvedInstrument:
    ticker: str
    company_id: str
    cvm_code: str
    cnpj: str
    share_class: str
    share_class_detail: str | None
    isin: str | None
    economic_type: str
    legal_name: str | None
    mapping_status: str
    listed_from: date | None
    listed_to: date | None


def _ensure_views(settings: Settings) -> None:
    try:
        con = connect(settings.duckdb_path, read_only=True)
        try:
            names = {r[0] for r in con.execute("SHOW TABLES").fetchall()}
            if "identity_listings" in names and "identity_companies" in names:
                return
        finally:
            con.close()
    except Exception:  # noqa: BLE001
        pass
    refresh_identity_views(settings.duckdb_path, settings.canonical_identity, settings.canonical_cvm)


def resolve_instrument(
    key: str,
    *,
    as_of: date | None = None,
    settings: Settings | None = None,
) -> ResolvedInstrument:
    """
    Resolve a public key: ticker (CMIG4), company_id (cvm-002453), cvm digits, or CNPJ.
    """
    settings = settings or load_settings()
    _ensure_views(settings)
    raw = str(key or "").strip()
    if not raw:
        raise ResolveError("invalid_key", "empty identifier")

    con = connect(settings.duckdb_path, read_only=True)
    try:
        tables = {r[0] for r in con.execute("SHOW TABLES").fetchall()}
        if "identity_listings" not in tables:
            raise ResolveError("identity_empty", "identity layer not ingested")

        ticker_key = raw.upper()
        # ticker first
        listings = con.execute(
            """
            SELECT ticker, company_id, cvm_code, cnpj, share_class, share_class_detail,
                   isin, mapping_status, listed_from, listed_to
            FROM identity_listings
            WHERE upper(ticker) = ?
            """,
            [ticker_key],
        ).fetchall()
        if listings:
            return _pick_listing(con, listings, as_of)

        # company_id
        if raw.lower().startswith("cvm-"):
            return _resolve_company(con, company_id=raw.lower(), as_of=as_of)

        digits = "".join(ch for ch in raw if ch.isdigit())
        if len(digits) == 14:
            return _resolve_company(con, cnpj=digits.zfill(14), as_of=as_of)
        if digits:
            return _resolve_company(con, cvm_code=digits.lstrip("0") or "0", as_of=as_of)

        raise ResolveError("not_found", f"no identity mapping for {raw!r}")
    finally:
        con.close()


def _pick_listing(
    con: Any,
    rows: list[tuple[object, ...]],
    as_of: date | None,
) -> ResolvedInstrument:
    cols = [
        "ticker",
        "company_id",
        "cvm_code",
        "cnpj",
        "share_class",
        "share_class_detail",
        "isin",
        "mapping_status",
        "listed_from",
        "listed_to",
    ]
    parsed = [dict(zip(cols, r, strict=True)) for r in rows]
    if as_of is not None:
        parsed = [r for r in parsed if _active(r, as_of)]
    mapped = [r for r in parsed if r["mapping_status"] == "mapped"]
    if not mapped:
        if parsed and all(r["mapping_status"] == "conflict" for r in parsed):
            raise ResolveError("conflict", "ticker maps to overlapping issuers; not resolved")
        raise ResolveError("not_found", "ticker not mapped at requested as_of")
    companies = {str(r["company_id"]) for r in mapped}
    if len(companies) > 1:
        raise ResolveError("ambiguous", "ticker maps to more than one company at as_of")
    row = mapped[0]
    return _with_company(con, row)


def _resolve_company(
    con: Any,
    *,
    company_id: str | None = None,
    cnpj: str | None = None,
    cvm_code: str | None = None,
    as_of: date | None,
) -> ResolvedInstrument:
    sql = "SELECT company_id, cvm_code, cnpj, legal_name, economic_type FROM identity_companies WHERE 1=1"
    params: list[object] = []
    if company_id:
        sql += " AND company_id = ?"
        params.append(company_id)
    if cnpj:
        sql += " AND cnpj = ?"
        params.append(cnpj)
    if cvm_code:
        sql += (
            " AND CAST(regexp_replace(CAST(cvm_code AS VARCHAR), '[^0-9]', '', 'g') AS BIGINT) = ?"
        )
        params.append(int(cvm_code))
    rows = con.execute(sql, params).fetchall()
    if not rows:
        raise ResolveError("not_found", "company not found")
    if len(rows) > 1:
        raise ResolveError("ambiguous", "identifier matches multiple companies")
    cid, cvm, cn, legal, eco = rows[0]
    # prefer ON listing as representative instrument, else any mapped
    listings = con.execute(
        """
        SELECT ticker, company_id, cvm_code, cnpj, share_class, share_class_detail,
               isin, mapping_status, listed_from, listed_to
        FROM identity_listings
        WHERE company_id = ? AND mapping_status = 'mapped'
        """,
        [cid],
    ).fetchall()
    recs = [
        dict(
            zip(
                [
                    "ticker",
                    "company_id",
                    "cvm_code",
                    "cnpj",
                    "share_class",
                    "share_class_detail",
                    "isin",
                    "mapping_status",
                    "listed_from",
                    "listed_to",
                ],
                r,
                strict=True,
            )
        )
        for r in listings
    ]
    if as_of is not None:
        recs = [r for r in recs if _active(r, as_of)]
    if recs:
        recs.sort(key=lambda r: (0 if r["share_class"] == "ON" else 1, str(r["ticker"])))
        return _with_company(con, recs[0], legal_name=str(legal or ""), economic_type=str(eco or "non_financial"))
    return ResolvedInstrument(
        ticker="",
        company_id=str(cid),
        cvm_code=str(cvm),
        cnpj=str(cn or ""),
        share_class="",
        share_class_detail=None,
        isin=None,
        economic_type=str(eco or "non_financial"),
        legal_name=str(legal or "") or None,
        mapping_status="unlisted",
        listed_from=None,
        listed_to=None,
    )


def _with_company(
    con: Any,
    row: dict[str, object],
    legal_name: str | None = None,
    economic_type: str | None = None,
) -> ResolvedInstrument:
    if legal_name is None or economic_type is None:
        info = con.execute(
            "SELECT legal_name, economic_type FROM identity_companies WHERE company_id = ?",
            [row["company_id"]],
        ).fetchone()
        if info:
            legal_name = str(info[0] or "") or None
            economic_type = str(info[1] or "non_financial")
    return ResolvedInstrument(
        ticker=str(row["ticker"]),
        company_id=str(row["company_id"]),
        cvm_code=str(row["cvm_code"]),
        cnpj=str(row["cnpj"] or ""),
        share_class=str(row["share_class"] or ""),
        share_class_detail=str(row["share_class_detail"]) if row.get("share_class_detail") else None,
        isin=str(row["isin"]) if row.get("isin") else None,
        economic_type=economic_type or "non_financial",
        legal_name=legal_name,
        mapping_status=str(row["mapping_status"]),
        listed_from=_as_date(row.get("listed_from")),
        listed_to=_as_date(row.get("listed_to")),
    )


def _active(row: dict[str, object], as_of: date) -> bool:
    start = _as_date(row.get("listed_from"))
    end = _as_date(row.get("listed_to"))
    if start is not None and as_of < start:
        return False
    return not (end is not None and as_of > end)


def _as_date(v: object) -> date | None:
    if v is None or (isinstance(v, float) and pd_isna(v)):
        return None
    if isinstance(v, date) and not isinstance(v, datetime):
        return v
    if isinstance(v, datetime):
        return v.date()
    try:
        return date.fromisoformat(str(v)[:10])
    except ValueError:
        return None


def pd_isna(v: object) -> bool:
    return v is None or v != v


def list_company_listings(
    company_id: str, *, settings: Settings | None = None, as_of: date | None = None
) -> list[ResolvedInstrument]:
    settings = settings or load_settings()
    _ensure_views(settings)
    con = connect(settings.duckdb_path, read_only=True)
    try:
        rows = con.execute(
            """
            SELECT ticker, company_id, cvm_code, cnpj, share_class, share_class_detail,
                   isin, mapping_status, listed_from, listed_to
            FROM identity_listings
            WHERE company_id = ? AND mapping_status = 'mapped'
            ORDER BY ticker
            """,
            [company_id],
        ).fetchall()
        out: list[ResolvedInstrument] = []
        for r in rows:
            rec = dict(
                zip(
                    [
                        "ticker",
                        "company_id",
                        "cvm_code",
                        "cnpj",
                        "share_class",
                        "share_class_detail",
                        "isin",
                        "mapping_status",
                        "listed_from",
                        "listed_to",
                    ],
                    r,
                    strict=True,
                )
            )
            if as_of is not None and not _active(rec, as_of):
                continue
            out.append(_with_company(con, rec))
        return out
    finally:
        con.close()
