from __future__ import annotations

from datetime import UTC, date, datetime

import pyarrow as pa

from b3fund.market.normalize import COLUMN_MAP, normalize_brasa_table


def test_column_map_key_renames() -> None:
    assert COLUMN_MAP["refdate"] == "trade_date"
    assert COLUMN_MAP["trade_quantity"] == "trade_count"
    assert COLUMN_MAP["traded_contracts"] == "traded_quantity"
    assert COLUMN_MAP["trading_currency"] == "currency"


def test_normalize_trims_symbol_and_adds_provenance() -> None:
    table = pa.table(
        {
            "refdate": pa.array([date(2025, 1, 2)], type=pa.date32()),
            "symbol": pa.array(["PETR4       "]),
            "isin": pa.array(["BRPETRACNPR6"]),
            "instrument_market": pa.array([10], type=pa.int64()),
            "bdi_code": pa.array([2], type=pa.int64()),
            "specification_code": pa.array(["PN          "]),
            "corporation_name": pa.array(["PETROBRAS   "]),
            "trading_currency": pa.array(["R$  "]),
            "open": pa.array([36.42]),
            "high": pa.array([37.09]),
            "low": pa.array([36.19]),
            "average": pa.array([36.72]),
            "close": pa.array([36.77]),
            "best_bid": pa.array([36.76]),
            "best_ask": pa.array([36.77]),
            "trade_quantity": pa.array([72178], type=pa.int64()),
            "traded_contracts": pa.array([30046800], type=pa.int64()),
            "volume": pa.array([1103499795.0]),
            "strike_price": pa.array([0.0]),
            "maturity_date": pa.array([None], type=pa.date32()),
            "distribution_id": pa.array([199], type=pa.int64()),
            "regtype": pa.array(["01"]),
            "days_to_settlement": pa.array([0], type=pa.int64()),
            "strike_price_adjustment_indicator": pa.array(["0"]),
            "allocation_lot_size": pa.array([1], type=pa.int64()),
            "strike_price_in_points": pa.array([0.0]),
        }
    )
    out = normalize_brasa_table(
        table,
        source_file="COTAHIST_A2025.ZIP",
        year=2025,
        ingested_at=datetime(2026, 1, 1, tzinfo=UTC),
    )
    assert out.num_rows == 1
    row = out.to_pydict()
    assert row["trade_date"][0] == date(2025, 1, 2)
    assert row["symbol"][0] == "PETR4"
    assert row["currency"][0] == "R$"
    assert row["trade_count"][0] == 72178
    assert row["traded_quantity"][0] == 30046800
    assert row["source_file"][0] == "COTAHIST_A2025.ZIP"
    assert row["year"][0] == 2025
    assert abs(row["close"][0] - 36.77) < 1e-9
