"""Build fundamentals_latest for every mapped issuer (one line scan)."""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import date

from b3fund.config import Settings
from b3fund.fundamentals.engine import compute_fundamentals
from b3fund.fundamentals.latest import write_latest_table
from b3fund.identity.resolve import list_company_listings, resolve_instrument
from b3fund.market.calendar_info import last_trade_date


def refresh_fundamentals_latest(
    settings: Settings,
    *,
    as_of: date | None = None,
    tickers: list[str] | None = None,
    log: Callable[[str], None] | None = None,
) -> int:
    _log = log or (lambda _m: None)
    day = as_of or last_trade_date(settings)
    if day is None:
        _log("fundamentals latest: no last_trade_date")
        return 0

    from b3fund.fundamentals.latest import cached_tickers

    smoke = ["PETR4", "VALE3", "ITUB4", "BBAS3", "CMIG4"]
    if tickers:
        keys = [t.upper() for t in tickers]
    else:
        keys = sorted(set(smoke) | set(cached_tickers(settings)))
    _log(f"fundamentals latest: {len(keys)} tickers as_of={day.isoformat()}")

    rows: list[dict[str, object]] = []
    seen: set[str] = set()
    errors = 0
    for key in keys:
        try:
            inst = resolve_instrument(key, as_of=day, settings=settings)
        except Exception:  # noqa: BLE001
            errors += 1
            continue
        if inst.company_id in seen:
            continue
        seen.add(inst.company_id)
        try:
            payload = compute_fundamentals(inst, as_of=day, settings=settings)
        except Exception as exc:  # noqa: BLE001
            _log(f"  · fundamentals {key}: {exc}")
            errors += 1
            continue
        listings = list_company_listings(inst.company_id, settings=settings, as_of=day)
        tick_list = [x.ticker for x in listings if x.ticker]
        # one row per listing ticker so GET /CMIG4 and /CMIG3 both hit cache
        for t in tick_list or [inst.ticker]:
            body = dict(payload)
            body["ticker"] = t
            rows.append(
                {
                    "company_id": inst.company_id,
                    "cvm_code": inst.cvm_code,
                    "ticker": t,
                    "tickers": ",".join(tick_list),
                    "as_of": day.isoformat(),
                    "payload_json": json.dumps(body, default=str),
                }
            )
    if rows:
        write_latest_table(settings, rows)
    _log(f"fundamentals latest: wrote {len(rows)} rows errors={errors}")
    return len(rows)


