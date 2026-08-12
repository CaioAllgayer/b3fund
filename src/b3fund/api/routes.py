"""Public /v1 routes."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Query, Request

from b3fund.api.dates import parse_as_of, resolve_as_of
from b3fund.api.errors import http_resolve
from b3fund.api.financials import financials_payload
from b3fund.api.prices import prices_series
from b3fund.config import Settings
from b3fund.cvm.point_in_time import list_filings_as_of
from b3fund.fundamentals.catalog_v1 import DEFINITIONS, METHODOLOGY_VERSION
from b3fund.fundamentals.latest import latest_as_of, read_latest, upsert_latest_payload
from b3fund.identity.resolve import ResolveError, list_company_listings, resolve_instrument
from b3fund.ops.status_data import collect_status

router = APIRouter()


def _settings(request: Request) -> Settings:
    return request.app.state.settings  # type: ignore[no-any-return]


@router.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/status")
def status(request: Request) -> dict[str, Any]:
    return collect_status(_settings(request))


@router.get("/methodology")
def methodology() -> dict[str, Any]:
    return {
        "methodology_version": METHODOLOGY_VERSION,
        "rule": "available_at_le_as_of_max_version",
        "available_at_field": "DT_RECEB",
        "as_of_default": "last canonical B3 trade_date (not OS today)",
        "income_period": "annual (DFP / December). Not TTM unless metric period=ttm_365d.",
        "definitions": DEFINITIONS,
    }


@router.get("/instruments/{ticker}")
def get_instrument(ticker: str, request: Request, as_of: str | None = None) -> dict[str, Any]:
    settings = _settings(request)
    day = resolve_as_of(as_of, settings)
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
    a = resolve_as_of(as_of, settings) if as_of else None
    if as_of is None and date_to is None:
        a = resolve_as_of(None, settings)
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
    day = resolve_as_of(as_of, settings)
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
    day = resolve_as_of(as_of, settings)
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
    day = resolve_as_of(as_of, settings)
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
    settings = _settings(request)
    day = resolve_as_of(as_of, settings)
    try:
        inst = resolve_instrument(key, as_of=day, settings=settings)
    except ResolveError as exc:
        raise http_resolve(exc.code, exc.message) from exc
    filings = list_filings_as_of(cvm_code=inst.cvm_code, as_of=day, settings=settings)
    from b3fund.api.financials import _filings_json

    return {
        "company_id": inst.company_id,
        "cvm_code": inst.cvm_code,
        "as_of": day.isoformat(),
        "filings": _filings_json(filings),
    }


@router.get("/companies/{key}/fundamentals")
def get_fundamentals(
    key: str,
    request: Request,
    as_of: str | None = None,
) -> dict[str, Any]:
    settings = _settings(request)
    day = resolve_as_of(as_of, settings)
    try:
        inst = resolve_instrument(key, as_of=day, settings=settings)
    except ResolveError as exc:
        raise http_resolve(exc.code, exc.message) from exc

    cached_day = latest_as_of(settings)
    if as_of is None or (cached_day is not None and day == cached_day):
        cached = read_latest(settings, ticker=inst.ticker) or read_latest(
            settings, company_id=inst.company_id
        )
        if cached is not None:
            return cached

    from b3fund.fundamentals.engine import compute_fundamentals

    payload = compute_fundamentals(inst, as_of=day, settings=settings)
    if as_of is None or (cached_day is not None and day == cached_day) or cached_day is None:
        try:
            listings = list_company_listings(inst.company_id, settings=settings, as_of=day)
            upsert_latest_payload(
                settings,
                payload,
                [x.ticker for x in listings if x.ticker] or [inst.ticker],
            )
        except Exception:  # noqa: BLE001
            pass
    return payload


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
