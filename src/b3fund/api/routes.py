"""Public /v1 routes."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Query, Request

from b3fund.api.dates import parse_as_of
from b3fund.api.errors import http_resolve
from b3fund.api.financials import financials_payload
from b3fund.api.prices import prices_series
from b3fund.config import Settings
from b3fund.identity.resolve import ResolveError, list_company_listings, resolve_instrument
from b3fund.storage.connection import connect

router = APIRouter()


def _settings(request: Request) -> Settings:
    return request.app.state.settings  # type: ignore[no-any-return]


@router.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/status")
def status(request: Request) -> dict[str, Any]:
    settings = _settings(request)
    con = connect(settings.duckdb_path, read_only=True)
    try:

        def n(view: str) -> int:
            try:
                row = con.execute(f"SELECT COUNT(*) FROM {view}").fetchone()
                return int(row[0] or 0) if row else 0
            except Exception:  # noqa: BLE001
                return 0

        mapped = 0
        try:
            row = con.execute(
                "SELECT COUNT(*) FROM identity_listings WHERE mapping_status = 'mapped'"
            ).fetchone()
            mapped = int(row[0] or 0) if row else 0
        except Exception:  # noqa: BLE001
            pass
        return {
            "status": "ok",
            "market_rows": n("market_daily"),
            "cvm_filings": n("financial_filings"),
            "cvm_statement_lines": n("financial_statement_lines"),
            "identity_companies": n("identity_companies"),
            "identity_listings_mapped": mapped,
            "share_capital_rows": n("share_capital"),
        }
    finally:
        con.close()


@router.get("/instruments/{ticker}")
def get_instrument(ticker: str, request: Request, as_of: str | None = None) -> dict[str, Any]:
    settings = _settings(request)
    day = parse_as_of(as_of)
    try:
        inst = resolve_instrument(ticker, as_of=day, settings=settings)
    except ResolveError as exc:
        raise http_resolve(exc.code, exc.message) from exc
    if not inst.ticker:
        raise http_resolve("not_found", "identifier is a company without a mapped ticker")
    return _instrument_json(inst, as_of=day.isoformat())


@router.get("/instruments/{ticker}/prices")
def get_prices(
    ticker: str,
    request: Request,
    date_from: str | None = Query(default=None, alias="from"),
    date_to: str | None = Query(default=None, alias="to"),
    as_of: str | None = None,
) -> dict[str, Any]:
    settings = _settings(request)
    try:
        inst = resolve_instrument(ticker, settings=settings)
    except ResolveError as exc:
        raise http_resolve(exc.code, exc.message) from exc
    d0 = parse_as_of(date_from) if date_from else None
    d1 = parse_as_of(date_to) if date_to else None
    a = parse_as_of(as_of) if as_of else None
    # as_of clips the series so future prices never leak
    bars = prices_series(inst.ticker, settings=settings, date_from=d0, date_to=d1, as_of=a)
    return {
        "ticker": inst.ticker,
        "isin": inst.isin,
        "adjustment": "none",
        "as_of": a.isoformat() if a else None,
        "bars": bars,
    }


@router.get("/instruments/{ticker}/prices/last")
def get_last_price(ticker: str, request: Request, as_of: str | None = None) -> dict[str, Any]:
    settings = _settings(request)
    try:
        inst = resolve_instrument(ticker, settings=settings)
    except ResolveError as exc:
        raise http_resolve(exc.code, exc.message) from exc
    day = parse_as_of(as_of)
    bars = prices_series(
        inst.ticker, settings=settings, date_from=None, date_to=None, as_of=day, last_only=True
    )
    return {
        "ticker": inst.ticker,
        "as_of": day.isoformat(),
        "bar": bars[0] if bars else None,
        "adjustment": "none",
    }


@router.get("/companies/{key}")
def get_company(key: str, request: Request, as_of: str | None = None) -> dict[str, Any]:
    settings = _settings(request)
    day = parse_as_of(as_of)
    try:
        inst = resolve_instrument(key, as_of=day, settings=settings)
    except ResolveError as exc:
        raise http_resolve(exc.code, exc.message) from exc
    listings = list_company_listings(inst.company_id, settings=settings, as_of=day)
    return {
        "company_id": inst.company_id,
        "cvm_code": inst.cvm_code,
        "cnpj": inst.cnpj,
        "legal_name": inst.legal_name,
        "economic_type": inst.economic_type,
        "as_of": day.isoformat(),
        "listings": [_instrument_json(x, as_of=day.isoformat()) for x in listings],
    }


@router.get("/companies/{key}/listings")
def get_listings(key: str, request: Request, as_of: str | None = None) -> dict[str, Any]:
    return get_company(key, request, as_of=as_of)


@router.get("/companies/{key}/financials")
def get_financials(
    key: str,
    request: Request,
    as_of: str | None = None,
    statement: str | None = None,
    scope: str | None = None,
    filing_type: str | None = None,
) -> dict[str, Any]:
    settings = _settings(request)
    day = parse_as_of(as_of)
    try:
        inst = resolve_instrument(key, as_of=day, settings=settings)
    except ResolveError as exc:
        raise http_resolve(exc.code, exc.message) from exc
    return financials_payload(
        inst,
        as_of=day,
        settings=settings,
        statement=statement,
        scope=scope,
        filing_type=filing_type,
    )


@router.get("/companies/{key}/filings")
def get_filings(key: str, request: Request, as_of: str | None = None) -> dict[str, Any]:
    return get_financials(key, request, as_of=as_of)


@router.get("/companies/{key}/fundamentals")
def get_fundamentals(
    key: str,
    request: Request,
    as_of: str | None = None,
) -> dict[str, Any]:
    settings = _settings(request)
    day = parse_as_of(as_of)
    try:
        inst = resolve_instrument(key, as_of=day, settings=settings)
    except ResolveError as exc:
        raise http_resolve(exc.code, exc.message) from exc
    from b3fund.fundamentals.engine import compute_fundamentals

    return compute_fundamentals(inst, as_of=day, settings=settings)


def _instrument_json(inst: object, *, as_of: str) -> dict[str, Any]:
    return {
        "ticker": getattr(inst, "ticker", None),
        "company_id": getattr(inst, "company_id", None),
        "cvm_code": getattr(inst, "cvm_code", None),
        "cnpj": getattr(inst, "cnpj", None),
        "isin": getattr(inst, "isin", None),
        "share_class": getattr(inst, "share_class", None),
        "share_class_detail": getattr(inst, "share_class_detail", None),
        "economic_type": getattr(inst, "economic_type", None),
        "mapping_status": getattr(inst, "mapping_status", None),
        "listed_from": _iso(getattr(inst, "listed_from", None)),
        "listed_to": _iso(getattr(inst, "listed_to", None)),
        "as_of": as_of,
    }


def _iso(v: object) -> str | None:
    if v is None:
        return None
    if hasattr(v, "isoformat"):
        return v.isoformat()  # type: ignore[no-any-return]
    return str(v)
