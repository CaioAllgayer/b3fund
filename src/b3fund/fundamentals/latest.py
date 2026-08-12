"""Read/write materialized latest fundamentals (fast path)."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path
from typing import Any

import pandas as pd
import pyarrow as pa

from b3fund.config import Settings
from b3fund.storage.cvm_writer import _atomic_write


def latest_dir(settings: Settings) -> Path:
    return settings.canonical_identity.parent / "fundamentals" / "latest"


def latest_path(settings: Settings) -> Path:
    return latest_dir(settings) / "part-0.parquet"


def write_latest_table(settings: Settings, rows: list[dict[str, Any]]) -> Path:
    frame = pd.DataFrame(rows)
    table = pa.Table.from_pandas(frame, preserve_index=False)
    return _atomic_write(latest_path(settings), table)


def read_latest(settings: Settings, *, ticker: str | None = None, company_id: str | None = None) -> dict[str, Any] | None:
    path = latest_path(settings)
    if not path.is_file():
        return None
    df = pd.read_parquet(path)
    if df.empty:
        return None
    if ticker:
        hit = df[df["ticker"].astype(str).str.upper() == ticker.upper()]
        if hit.empty:
            hit = df[df["tickers"].astype(str).str.contains(ticker.upper(), na=False)]
    elif company_id:
        hit = df[df["company_id"] == company_id]
    else:
        return None
    if hit.empty:
        return None
    raw = hit.iloc[0].get("payload_json")
    if raw is None:
        return None
    data = json.loads(str(raw))
    return data if isinstance(data, dict) else None


def cached_tickers(settings: Settings) -> list[str]:
    path = latest_path(settings)
    if not path.is_file():
        return []
    df = pd.read_parquet(path, columns=["ticker"])
    return sorted({str(t).upper() for t in df["ticker"].tolist() if t})


def upsert_latest_payload(
    settings: Settings,
    payload: dict[str, Any],
    tickers: list[str],
) -> None:
    path = latest_path(settings)
    rows: list[dict[str, Any]] = []
    if path.is_file():
        old = pd.read_parquet(path)
        keep = old[old["company_id"] != payload.get("company_id")]
        rows.extend({str(k): v for k, v in rec.items()} for rec in keep.to_dict("records"))
    as_of = str(payload.get("as_of") or "")
    for t in tickers:
        body = dict(payload)
        body["ticker"] = t
        rows.append(
            {
                "company_id": payload.get("company_id"),
                "cvm_code": payload.get("cvm_code"),
                "ticker": t,
                "tickers": ",".join(tickers),
                "as_of": as_of,
                "payload_json": json.dumps(body, default=str),
            }
        )
    write_latest_table(settings, rows)


def latest_as_of(settings: Settings) -> date | None:
    path = latest_path(settings)
    if not path.is_file():
        return None
    df = pd.read_parquet(path, columns=["as_of"])
    if df.empty:
        return None
    try:
        return date.fromisoformat(str(df.iloc[0]["as_of"])[:10])
    except ValueError:
        return None
