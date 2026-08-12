"""Compute catalog v1 metrics as_of. Same engine for latest and history."""

from __future__ import annotations

from datetime import date
from typing import Any

import pandas as pd

from b3fund.api.prices import prices_series
from b3fund.capital.attach import get_capital_as_of
from b3fund.config import Settings
from b3fund.fundamentals.catalog_v1 import (
    ACCOUNTS,
    BANK_ACCOUNT_OVERRIDES,
    METHODOLOGY_VERSION,
)
from b3fund.identity.b3_enrich import load_share_scale
from b3fund.identity.resolve import ResolvedInstrument, list_company_listings
from b3fund.storage.connection import connect

PB_SANE = (0.05, 40.0)


def _load_concept_lines(
    cvm_code: str, *, as_of: date, settings: Settings, bank: bool = False
) -> pd.DataFrame:
    """Narrow PIT extract: only concept accounts, no full statement dump."""
    code_set = {code for _n, (_s, code) in ACCOUNTS.items()} | {"3.09"}
    if bank:
        code_set |= {code for _n, (_s, code) in BANK_ACCOUNT_OVERRIDES.items()}
    codes = sorted(code_set)
    placeholders = ",".join(["?"] * len(codes))
    code_int = int(str(cvm_code).lstrip("0") or "0")
    con = connect(settings.duckdb_path, read_only=True)
    try:
        return con.execute(
            f"""
            WITH eligible AS (
              SELECT *
              FROM financial_statement_lines
              WHERE available_at IS NOT NULL
                AND available_at <= ?
                AND CAST(regexp_replace(CAST(cvm_code AS VARCHAR), '[^0-9]', '', 'g') AS BIGINT) = ?
                AND lower(scope) = 'consolidated'
                AND upper(COALESCE(order_exercise, '')) = 'ÚLTIMO'
                AND statement_type IN ('DRE', 'BPA', 'BPP')
                AND account_code IN ({placeholders})
            ),
            ranked AS (
              SELECT *,
                ROW_NUMBER() OVER (
                  PARTITION BY
                    company_id, filing_type, reference_date, statement_type, scope,
                    account_code, COALESCE(order_exercise, '')
                  ORDER BY version DESC, available_at DESC, filing_id DESC
                ) AS rn
              FROM eligible
            )
            SELECT * EXCLUDE (rn) FROM ranked WHERE rn = 1
            """,
            [as_of, code_int, *codes],
        ).df()
    finally:
        con.close()


def compute_fundamentals(
    inst: ResolvedInstrument,
    *,
    as_of: date,
    settings: Settings,
) -> dict[str, Any]:
    bank = inst.economic_type == "financial"
    lines = _load_concept_lines(inst.cvm_code, as_of=as_of, settings=settings, bank=bank)
    concepts = _extract_concepts(lines, bank=bank)
    capital = get_capital_as_of(company_id=inst.company_id, as_of=as_of, settings=settings)
    listings = list_company_listings(inst.company_id, settings=settings, as_of=as_of)
    cap = _market_cap(listings, capital, as_of, settings, concepts)

    metrics: list[dict[str, Any]] = []
    metrics.extend(_book_metrics(concepts, bank=bank))
    metrics.extend(_ratio_metrics(concepts, bank=bank))
    metrics.append(cap)
    metrics.extend(_price_multiples(concepts, cap, bank=bank))
    metrics.extend(_growth_from_lines(lines))
    metrics.extend(_dividends(inst, listings, as_of, settings, concepts, capital))
    metrics.append(_null_metric("ebitda", "da_not_in_dre"))

    return {
        "company_id": inst.company_id,
        "cvm_code": inst.cvm_code,
        "cnpj": inst.cnpj,
        "legal_name": inst.legal_name,
        "ticker": inst.ticker,
        "economic_type": inst.economic_type,
        "as_of": as_of.isoformat(),
        "methodology_version": METHODOLOGY_VERSION,
        "methodology": "available_at_le_as_of_max_version",
        "metrics": metrics,
    }


def _extract_concepts(lines: pd.DataFrame, *, bank: bool = False) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    if lines.empty:
        return out
    df = lines.copy()
    df["reference_date"] = pd.to_datetime(df["reference_date"]).dt.date
    df["available_at"] = pd.to_datetime(df["available_at"]).dt.date

    accounts = dict(ACCOUNTS)
    if bank:
        accounts.update(BANK_ACCOUNT_OVERRIDES)
    for name, (stmt, code) in accounts.items():
        annual = name in {
            "revenue",
            "cogs",
            "gross_profit",
            "ebit",
            "income_tax",
            "profit_before_tax",
            "net_income",
            "net_income_continued",
        }
        hit = _pick_line(df, stmt, code, annual=annual)
        if hit is None and name == "net_income":
            hit = _pick_line(df, "DRE", "3.09", annual=True)
        if hit is not None:
            out[name] = hit
    return out


def _pick_line(
    df: pd.DataFrame, statement: str, code: str, *, annual: bool
) -> dict[str, Any] | None:
    sub = df[
        (df["statement_type"].astype(str).str.upper() == statement)
        & (df["account_code"].astype(str) == code)
    ]
    if sub.empty:
        return None
    if annual:
        sub = sub.copy()
        sub["_y"] = pd.to_datetime(sub["reference_date"]).dt.month.eq(12)
        # prefer full-year DFP / Dec reference
        yearly = sub[sub["_y"]]
        if yearly.empty:
            return None
        sub = yearly
    sub = sub.sort_values(["available_at", "reference_date", "version"], ascending=False)
    row = sub.iloc[0]
    return {
        "value": _f(row.get("value")),
        "available_at": row.get("available_at"),
        "reference_date": row.get("reference_date"),
        "filing_id": row.get("filing_id"),
        "filing_type": row.get("filing_type"),
        "account_code": code,
        "statement_type": statement,
        "version": int(row.get("version") or 1),
    }


def _book_metrics(concepts: dict[str, dict[str, Any]], *, bank: bool) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for key in ("revenue", "net_income", "equity", "total_assets", "cash"):
        c = concepts.get(key)
        if c is None:
            out.append(_null_metric(key, "account_not_found"))
        else:
            out.append(_metric(key, c["value"], c))
    # gross / net debt
    if bank:
        out.append(_null_metric("gross_debt", "metric_not_applicable_to_bank"))
        out.append(_null_metric("net_debt", "metric_not_applicable_to_bank"))
        return out
    dc = concepts.get("debt_current")
    dn = concepts.get("debt_noncurrent")
    if dc is None and dn is None:
        out.append(_null_metric("gross_debt", "account_not_found"))
        out.append(_null_metric("net_debt", "account_not_found"))
    else:
        gd = (dc["value"] if dc else 0.0) + (dn["value"] if dn else 0.0)
        src = dc or dn
        out.append(_metric("gross_debt", gd, src))
        cash = concepts.get("cash", {}).get("value")
        if cash is None:
            out.append(_null_metric("net_debt", "cash_not_found"))
        else:
            out.append(_metric("net_debt", gd - cash, src))
    return out


def _ratio_metrics(concepts: dict[str, dict[str, Any]], *, bank: bool) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    ni = _val(concepts, "net_income")
    eq = _val(concepts, "equity")
    rev = _val(concepts, "revenue")
    gp = _val(concepts, "gross_profit")
    ebit = _val(concepts, "ebit")

    if ni is None or eq is None or eq == 0:
        out.append(_null_metric("roe", "missing_or_zero_equity" if eq == 0 else "missing_inputs"))
    else:
        out.append(_metric("roe", ni / eq, concepts.get("net_income")))

    if bank:
        for m in ("gross_margin", "ebit_margin", "net_margin", "roic"):
            out.append(_null_metric(m, "metric_not_applicable_to_bank"))
        return out

    out.append(_div_metric("gross_margin", gp, rev, concepts.get("gross_profit")))
    out.append(_div_metric("ebit_margin", ebit, rev, concepts.get("ebit")))
    out.append(_div_metric("net_margin", ni, rev, concepts.get("net_income")))

    # ROIC
    gd = None
    dc = concepts.get("debt_current")
    dn = concepts.get("debt_noncurrent")
    if dc or dn:
        gd = (dc["value"] if dc else 0.0) + (dn["value"] if dn else 0.0)
    cash = _val(concepts, "cash")
    if ebit is None or eq is None or gd is None or cash is None:
        out.append(_null_metric("roic", "missing_inputs"))
    else:
        invested = eq + gd - cash
        if invested <= 0:
            out.append(_null_metric("roic", "non_positive_invested_capital"))
        else:
            pbt = _val(concepts, "profit_before_tax")
            tax = _val(concepts, "income_tax")
            rate = 0.34
            if pbt not in (None, 0) and tax is not None:
                rate = min(max(abs(tax) / abs(pbt), 0.0), 0.5)
            nopat = ebit * (1.0 - rate)
            out.append(_metric("roic", nopat / invested, concepts.get("ebit")))
    return out


def _market_cap(
    listings: list[Any],
    capital: pd.DataFrame,
    as_of: date,
    settings: Settings,
    concepts: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    if capital.empty:
        return _null_metric("market_cap", "capital_not_available")
    row = capital.iloc[0]
    ons = [x for x in listings if x.share_class == "ON"]
    pns = [x for x in listings if x.share_class == "PN"]
    units = [x for x in listings if x.share_class == "UNIT"]
    if len(ons) > 1 or len(pns) > 1:
        return _null_metric("market_cap", "multiple_listings_same_class")
    if not ons and not pns:
        if units:
            return _null_metric("market_cap", "unit_composition_not_applied")
        return _null_metric("market_cap", "no_mapped_listings")

    scale_info = load_share_scale(
        settings, str(row.get("company_id") or listings[0].company_id)
    )
    if scale_info is not None and scale_info.get("scale_factor") is None:
        return _null_metric(
            "market_cap",
            "share_count_scale_unmatched",
            extra={"scale_status": scale_info.get("scale_status")},
        )
    scale = _f((scale_info or {}).get("scale_factor")) or 1.0

    total = 0.0
    parts: list[dict[str, Any]] = []
    used_price_dates: list[str] = []
    for lst, field in ((ons[0] if ons else None, "ordinary_outstanding"), (pns[0] if pns else None, "preferred_outstanding")):
        if lst is None:
            continue
        shares = _f(row.get(field))
        if shares is None:
            return _null_metric("market_cap", "share_count_missing")
        shares = shares * scale
        bars = prices_series(
            lst.ticker, settings=settings, date_from=None, date_to=None, as_of=as_of, last_only=True
        )
        if not bars or bars[0].get("close") is None:
            return _null_metric("market_cap", f"price_unavailable:{lst.ticker}")
        px = float(bars[0]["close"])
        used_price_dates.append(str(bars[0]["trade_date"]))
        parts.append({"ticker": lst.ticker, "class": lst.share_class, "shares": shares, "price": px})
        total += shares * px

    eq = _val(concepts, "equity")
    if eq not in (None, 0):
        pb = total / eq
        if not (PB_SANE[0] <= pb <= PB_SANE[1]):
            return _null_metric(
                "market_cap",
                "share_count_scale_implausible",
                extra={
                    "raw_market_cap": total,
                    "implied_pb": pb,
                    "parts": parts,
                    "note": "CVM composicao_capital has no scale; raw P/B outside [0.05, 40]",
                },
            )
    extra = {
        "parts": parts,
        "price_dates": used_price_dates,
        "capital_reference_date": _iso(row.get("reference_date")),
        "capital_available_at": _iso(row.get("available_at")),
        "capital_filing_id": row.get("filing_id"),
        "scale_factor": scale,
        "scale_status": (scale_info or {}).get("scale_status"),
    }
    m = _metric("market_cap", total, None, extra=extra)
    m["available_at"] = _iso(row.get("available_at"))
    return m


def _price_multiples(
    concepts: dict[str, dict[str, Any]], cap: dict[str, Any], *, bank: bool
) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    mv = cap.get("value")
    ni = _val(concepts, "net_income")
    eq = _val(concepts, "equity")
    if mv is None:
        reason = cap.get("null_reason") or "market_cap_unavailable"
        out.append(_null_metric("pe_ratio", str(reason)))
        out.append(_null_metric("pb_ratio", str(reason)))
    else:
        if ni is None or ni <= 0:
            out.append(_null_metric("pe_ratio", "non_positive_earnings"))
        else:
            out.append(_metric("pe_ratio", mv / ni, concepts.get("net_income")))
        if eq is None or eq <= 0:
            out.append(_null_metric("pb_ratio", "non_positive_equity"))
        else:
            out.append(_metric("pb_ratio", mv / eq, concepts.get("equity")))
    if bank:
        out.append(_null_metric("ev", "metric_not_applicable_to_bank"))
        return out
    nd = None
    # net_debt already computed conceptually
    dc = concepts.get("debt_current")
    dn = concepts.get("debt_noncurrent")
    cash = _val(concepts, "cash")
    if (dc or dn) and cash is not None:
        nd = (dc["value"] if dc else 0.0) + (dn["value"] if dn else 0.0) - cash
    if mv is None or nd is None:
        out.append(_null_metric("ev", "missing_inputs" if mv else str(cap.get("null_reason") or "missing_inputs")))
    else:
        out.append(_metric("ev", mv + nd, None))
    return out


def _dividends(
    inst: ResolvedInstrument,
    listings: list[Any],
    as_of: date,
    settings: Settings,
    concepts: dict[str, dict[str, Any]],
    capital: pd.DataFrame,
) -> list[dict[str, Any]]:
    from datetime import timedelta

    path = settings.canonical_identity / "proventos" / "part-0.parquet"
    if not path.is_file():
        return [
            _null_metric("dps", "source_unavailable"),
            _null_metric("dividend_yield", "source_unavailable"),
            _null_metric("payout", "source_unavailable"),
        ]
    ev = pd.read_parquet(path)
    ev = ev[ev["company_id"] == inst.company_id]
    if ev.empty:
        return [
            _null_metric("dps", "no_official_events"),
            _null_metric("dividend_yield", "no_official_events"),
            _null_metric("payout", "no_official_events"),
        ]
    start = as_of - timedelta(days=365)
    ev["approved_on"] = pd.to_datetime(ev["approved_on"], errors="coerce").dt.date
    ev["ex_date"] = pd.to_datetime(ev["ex_date"], errors="coerce").dt.date
    ev["payment_date"] = pd.to_datetime(ev["payment_date"], errors="coerce").dt.date
    ev["_when"] = ev["ex_date"].fillna(ev["payment_date"])
    known = ev[(ev["approved_on"].isna()) | (ev["approved_on"] <= as_of)]
    window = known[known["_when"].notna() & (known["_when"] <= as_of) & (known["_when"] > start)]

    isin = inst.isin
    dps = None
    if isin:
        mine = window[window["isin"].astype(str) == isin]
        if not mine.empty:
            dps = float(mine["rate_per_share"].sum())
    if dps is None:
        dps_m = _null_metric("dps", "no_events_for_isin")
    else:
        dps_m = _metric("dps", dps, None, extra={"window_start": start.isoformat(), "event_count": int(len(window))})

    if dps is None:
        yld = _null_metric("dividend_yield", "dps_unavailable")
    else:
        bars = prices_series(
            inst.ticker, settings=settings, date_from=None, date_to=None, as_of=as_of, last_only=True
        )
        if not bars or not bars[0].get("close"):
            yld = _null_metric("dividend_yield", "price_unavailable")
        else:
            yld = _metric("dividend_yield", dps / float(bars[0]["close"]), None)

    ni = _val(concepts, "net_income")
    if capital.empty or ni in (None, 0) or window.empty:
        pay = _null_metric("payout", "missing_inputs" if ni in (None, 0) else "no_official_events")
    else:
        scale_info = load_share_scale(settings, inst.company_id)
        scale = _f((scale_info or {}).get("scale_factor")) or 1.0
        if scale_info is not None and scale_info.get("scale_factor") is None:
            pay = _null_metric("payout", "share_count_scale_unmatched")
        else:
            row = capital.iloc[0]
            by_isin = {str(x.isin): x for x in listings if x.isin}
            cash = 0.0
            for rec in window.to_dict("records"):
                rate = _f(rec.get("rate_per_share"))
                if rate is None:
                    continue
                lst = by_isin.get(str(rec.get("isin") or ""))
                if lst is None:
                    continue
                field = "ordinary_outstanding" if lst.share_class == "ON" else "preferred_outstanding"
                sh = _f(row.get(field))
                if sh is None:
                    continue
                cash += rate * sh * scale
            pay = _metric("payout", cash / ni, None, extra={"cash_distributed": cash})
    return [dps_m, yld, pay]


def _growth_from_lines(lines: pd.DataFrame) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for mid, code in (("revenue_yoy", "3.01"), ("net_income_yoy", "3.11")):
        y = yoy_from_lines(lines, "DRE", code)
        if y is None and mid == "net_income_yoy":
            y = yoy_from_lines(lines, "DRE", "3.09")
        if y is None:
            out.append(_null_metric(mid, "prior_annual_period_missing"))
        else:
            out.append(_metric(mid, y["value"], None, extra={"from": y["from"], "to": y["to"]}))
    return out


def yoy_from_lines(lines: pd.DataFrame, statement: str, code: str) -> dict[str, Any] | None:
    if lines.empty:
        return None
    sub = lines[
        (lines["statement_type"].astype(str).str.upper() == statement)
        & (lines["account_code"].astype(str) == code)
    ].copy()
    if sub.empty:
        return None
    sub["reference_date"] = pd.to_datetime(sub["reference_date"]).dt.date
    sub = sub[pd.to_datetime(sub["reference_date"]).dt.month.eq(12)]
    if sub.empty:
        return None
    sub = sub.sort_values(["reference_date", "available_at", "version"])
    last_by_year = sub.groupby(pd.to_datetime(sub["reference_date"]).dt.year, as_index=False).tail(1)
    last_by_year = last_by_year.sort_values("reference_date")
    if len(last_by_year) < 2:
        return None
    a = last_by_year.iloc[-2]
    b = last_by_year.iloc[-1]
    va, vb = _f(a.get("value")), _f(b.get("value"))
    if va in (None, 0) or vb is None:
        return None
    return {"value": vb / va - 1.0, "from": _iso(a.get("reference_date")), "to": _iso(b.get("reference_date"))}


def _div_metric(
    name: str, num: float | None, den: float | None, src: dict[str, Any] | None
) -> dict[str, Any]:
    if num is None or den in (None, 0):
        return _null_metric(name, "missing_or_zero_denominator")
    return _metric(name, num / den, src)


def _val(concepts: dict[str, dict[str, Any]], key: str) -> float | None:
    c = concepts.get(key)
    return None if c is None else c.get("value")


def _metric(
    name: str,
    value: float | None,
    src: dict[str, Any] | None,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    item: dict[str, Any] = {
        "id": name,
        "value": None if value is None else float(value),
        "null_reason": None if value is not None else "missing_inputs",
        "period": _period_for(name),
        "methodology_version": METHODOLOGY_VERSION,
        "available_at": _iso(src.get("available_at")) if src else None,
        "reference_date": _iso(src.get("reference_date")) if src else None,
        "filing_id": src.get("filing_id") if src else None,
        "inputs": extra or {},
    }
    if src:
        item["inputs"] = {
            **(extra or {}),
            "account_code": src.get("account_code"),
            "filing_type": src.get("filing_type"),
            "version": src.get("version"),
        }
    return item


def _null_metric(name: str, reason: str, extra: dict[str, Any] | None = None) -> dict[str, Any]:
    return {
        "id": name,
        "value": None,
        "null_reason": reason,
        "period": _period_for(name),
        "methodology_version": METHODOLOGY_VERSION,
        "available_at": None,
        "reference_date": None,
        "filing_id": None,
        "inputs": extra or {},
    }


def _period_for(name: str) -> str:
    if name in {"dps", "dividend_yield", "payout"}:
        return "ttm_365d"
    if name in {"market_cap", "pe_ratio", "pb_ratio", "ev"}:
        return "point_in_time"
    return "annual"


def _f(v: object) -> float | None:
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return None
    try:
        return float(str(v))
    except (TypeError, ValueError):
        return None


def _iso(v: object) -> str | None:
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return None
    if hasattr(v, "isoformat"):
        return v.isoformat()  # type: ignore[no-any-return]
    return str(v)[:10]
