"""Brasa column names → B3Fund canonical schema."""

from __future__ import annotations

from datetime import UTC, datetime

import pyarrow as pa
import pyarrow.compute as pc

# Brasa field → canonical field
COLUMN_MAP: dict[str, str] = {
    "refdate": "trade_date",
    "symbol": "symbol",
    "isin": "isin",
    "instrument_market": "instrument_market",
    "bdi_code": "bdi_code",
    "specification_code": "specification_code",
    "corporation_name": "corporation_name",
    "trading_currency": "currency",
    "open": "open",
    "high": "high",
    "low": "low",
    "average": "average",
    "close": "close",
    "best_bid": "best_bid",
    "best_ask": "best_ask",
    "trade_quantity": "trade_count",
    "traded_contracts": "traded_quantity",
    "volume": "volume",
    "strike_price": "strike_price",
    "maturity_date": "maturity_date",
    "distribution_id": "distribution_id",
    "regtype": "regtype",
    "days_to_settlement": "days_to_settlement",
    "strike_price_adjustment_indicator": "strike_price_adjustment_indicator",
    "allocation_lot_size": "allocation_lot_size",
    "strike_price_in_points": "strike_price_in_points",
}

CANONICAL_COLUMNS: list[str] = [
    "trade_date",
    "symbol",
    "isin",
    "instrument_market",
    "bdi_code",
    "specification_code",
    "corporation_name",
    "currency",
    "open",
    "high",
    "low",
    "average",
    "close",
    "best_bid",
    "best_ask",
    "trade_count",
    "traded_quantity",
    "volume",
    "strike_price",
    "maturity_date",
    "distribution_id",
    "regtype",
    "days_to_settlement",
    "strike_price_adjustment_indicator",
    "allocation_lot_size",
    "strike_price_in_points",
    "source",
    "source_file",
    "ingested_at",
    "year",
]


def normalize_brasa_table(
    table: pa.Table,
    *,
    source_file: str,
    year: int,
    source: str = "brasa-cotahist-yearly",
    ingested_at: datetime | None = None,
) -> pa.Table:
    """
    Rename/trim Brasa columns and attach B3Fund provenance fields.

    Numeric types are preserved as float64/int64 to match Brasa DOUBLE output.
    """
    if table.num_rows == 0:
        return _empty_canonical_table()

    ts = ingested_at or datetime.now(UTC)
    # store naive UTC timestamp for stable Parquet/DuckDB merges across yearly+daily
    if ts.tzinfo is not None:
        ts = ts.replace(tzinfo=None)

    arrays: dict[str, pa.Array] = {}
    names = set(table.column_names)

    for brasa_name, canon_name in COLUMN_MAP.items():
        if brasa_name not in names:
            continue
        col = table.column(brasa_name)
        # trim whitespace from fixed-width strings
        if canon_name in {
            "symbol",
            "isin",
            "corporation_name",
            "currency",
            "specification_code",
            "regtype",
        } and (pa.types.is_string(col.type) or pa.types.is_large_string(col.type)):
            col = pc.utf8_trim_whitespace(col)
        arrays[canon_name] = col

    n = table.num_rows
    arrays["source"] = pa.array([source] * n, type=pa.string())
    arrays["source_file"] = pa.array([source_file] * n, type=pa.string())
    arrays["ingested_at"] = pa.array([ts] * n, type=pa.timestamp("us"))
    arrays["year"] = pa.array([year] * n, type=pa.int32())

    # Build table in stable column order; skip missing optional columns
    ordered_names = [c for c in CANONICAL_COLUMNS if c in arrays]
    return pa.table({name: arrays[name] for name in ordered_names})


def _empty_canonical_table() -> pa.Table:
    schema = pa.schema(
        [
            ("trade_date", pa.date32()),
            ("symbol", pa.string()),
            ("isin", pa.string()),
            ("instrument_market", pa.int64()),
            ("bdi_code", pa.int64()),
            ("specification_code", pa.string()),
            ("corporation_name", pa.string()),
            ("currency", pa.string()),
            ("open", pa.float64()),
            ("high", pa.float64()),
            ("low", pa.float64()),
            ("average", pa.float64()),
            ("close", pa.float64()),
            ("best_bid", pa.float64()),
            ("best_ask", pa.float64()),
            ("trade_count", pa.int64()),
            ("traded_quantity", pa.int64()),
            ("volume", pa.float64()),
            ("strike_price", pa.float64()),
            ("maturity_date", pa.date32()),
            ("distribution_id", pa.int64()),
            ("regtype", pa.string()),
            ("days_to_settlement", pa.int64()),
            ("strike_price_adjustment_indicator", pa.string()),
            ("allocation_lot_size", pa.int64()),
            ("strike_price_in_points", pa.float64()),
            ("source", pa.string()),
            ("source_file", pa.string()),
            ("ingested_at", pa.timestamp("us")),
            ("year", pa.int32()),
        ]
    )
    return schema.empty_table()
