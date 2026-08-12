from datetime import date
from pathlib import Path

from b3fund.api.dates import resolve_as_of
from b3fund.config import Settings, ensure_runtime_dirs


def _settings(tmp: Path) -> Settings:
    s = Settings(
        root=tmp,
        raw_cotahist=tmp / "raw_b3",
        brasa_data=tmp / "brasa",
        canonical_market=tmp / "canonical_market",
        duckdb_path=tmp / "b3fund.duckdb",
        raw_cvm=tmp / "raw_cvm",
        canonical_cvm=tmp / "canonical_cvm",
        canonical_identity=tmp / "canonical_identity",
    )
    ensure_runtime_dirs(s)
    return s


def test_resolve_as_of_explicit(tmp_path: Path) -> None:
    s = _settings(tmp_path)
    assert resolve_as_of("2020-05-15", s) == date(2020, 5, 15)


def test_null_metric_has_period() -> None:
    from b3fund.fundamentals.engine import _null_metric

    m = _null_metric("roe", "x")
    assert m["period"] == "annual"
    y = _null_metric("dividend_yield", "x")
    assert y["period"] == "ttm_365d"
