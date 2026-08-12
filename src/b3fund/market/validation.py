"""Data-quality checks on canonical market_daily tables. Never auto-correct."""

from __future__ import annotations

from dataclasses import dataclass, field

import pyarrow as pa
import pyarrow.compute as pc


@dataclass
class ValidationResult:
    ok: bool
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    metrics: dict[str, int] = field(default_factory=dict)


def validate_market_table(table: pa.Table) -> ValidationResult:
    """Run mandatory DQ checks. Errors = hard fail for ingestion; warnings = log only."""
    result = ValidationResult(ok=True)
    if table.num_rows == 0:
        result.warnings.append("empty table")
        result.metrics["rows"] = 0
        return result

    n = table.num_rows
    result.metrics["rows"] = n

    def count_true(mask: pa.Array | pa.ChunkedArray) -> int:
        return int(pc.sum(pc.cast(mask, pa.int64())).as_py() or 0)

    # NULLs
    null_date = count_true(pc.is_null(table.column("trade_date")))
    result.metrics["trade_date_null"] = null_date
    if null_date:
        result.errors.append(f"trade_date NULL: {null_date}")

    sym = table.column("symbol")
    null_sym = count_true(pc.is_null(sym))
    empty_sym = count_true(pc.equal(pc.fill_null(sym, ""), ""))
    result.metrics["symbol_null_or_empty"] = null_sym + empty_sym
    if null_sym + empty_sym:
        result.errors.append(f"symbol NULL/empty: {null_sym + empty_sym}")

    # Negative prices / volumes
    for col in ("open", "high", "low", "close", "volume"):
        if col not in table.column_names:
            continue
        c = count_true(pc.less(table.column(col), 0))
        result.metrics[f"{col}_negative"] = c
        if c:
            result.errors.append(f"{col} < 0: {c}")

    for col in ("trade_count", "traded_quantity"):
        if col not in table.column_names:
            continue
        c = count_true(pc.less(table.column(col), 0))
        result.metrics[f"{col}_negative"] = c
        if c:
            result.errors.append(f"{col} < 0: {c}")

    # OHLC consistency
    high = table.column("high")
    low = table.column("low")
    open_ = table.column("open")
    close = table.column("close")

    checks = {
        "high_lt_low": pc.less(high, low),
        "high_lt_open": pc.less(high, open_),
        "high_lt_close": pc.less(high, close),
        "low_gt_open": pc.greater(low, open_),
        "low_gt_close": pc.greater(low, close),
    }
    for name, mask in checks.items():
        # nulls in comparison → false-ish; only count true
        c = count_true(pc.fill_null(mask, False))
        result.metrics[name] = c
        if c:
            # Source may have edge cases; treat as warning (do not rewrite)
            result.warnings.append(f"OHLC anomaly {name}: {c}")

    # Exact duplicates — possible in source COTAHIST; do not auto-drop.
    # Record as warning so ingest still publishes raw-faithful data.
    dup = count_exact_duplicates(table)
    result.metrics["exact_duplicates"] = dup
    if dup:
        result.warnings.append(f"exact duplicate rows (source preserved): {dup}")

    result.ok = len(result.errors) == 0
    return result


def count_exact_duplicates(table: pa.Table) -> int:
    """Count rows that are exact duplicates of another on the logical key set."""
    key_cols = [
        c
        for c in (
            "trade_date",
            "symbol",
            "instrument_market",
            "isin",
            "distribution_id",
            "open",
            "high",
            "low",
            "close",
            "volume",
            "trade_count",
            "traded_quantity",
        )
        if c in table.column_names
    ]
    if not key_cols:
        return 0

    # Use pandas groupby for reliable multi-column duplicate count (Arrow group_by varies by version)
    df = table.select(key_cols).to_pandas()
    if df.empty:
        return 0
    # number of rows that are not the first occurrence of their key
    return int(df.duplicated(keep="first").sum())
