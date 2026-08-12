from __future__ import annotations

from datetime import date

import pyarrow as pa

from b3fund.market.validation import validate_market_table


def _base_table(**overrides: object) -> pa.Table:
    data = {
        "trade_date": pa.array([date(2025, 1, 2)], type=pa.date32()),
        "symbol": pa.array(["PETR4"]),
        "isin": pa.array(["BRPETRACNPR6"]),
        "instrument_market": pa.array([10], type=pa.int64()),
        "distribution_id": pa.array([1], type=pa.int64()),
        "open": pa.array([10.0]),
        "high": pa.array([11.0]),
        "low": pa.array([9.0]),
        "close": pa.array([10.5]),
        "volume": pa.array([1000.0]),
        "trade_count": pa.array([5], type=pa.int64()),
        "traded_quantity": pa.array([100], type=pa.int64()),
    }
    data.update(overrides)  # type: ignore[arg-type]
    return pa.table(data)


def test_validation_ok() -> None:
    r = validate_market_table(_base_table())
    assert r.ok
    assert r.metrics["exact_duplicates"] == 0


def test_validation_negative_close() -> None:
    r = validate_market_table(_base_table(close=pa.array([-1.0])))
    assert not r.ok
    assert any("close" in e for e in r.errors)


def test_validation_exact_duplicates_are_warnings() -> None:
    t = _base_table()
    t2 = pa.concat_tables([t, t])
    r = validate_market_table(t2)
    # Source anomalies must not fail ingest; they are warnings only.
    assert r.ok
    assert r.metrics["exact_duplicates"] == 1
    assert any("duplicate" in w for w in r.warnings)
