from b3fund.fundamentals.catalog_v1 import BANK_BLOCKED, DEFINITIONS, METHODOLOGY_VERSION
from b3fund.fundamentals.engine import _div_metric, _null_metric


def test_catalog_version_and_bank_blocks() -> None:
    assert METHODOLOGY_VERSION == "1"
    assert "roe" in DEFINITIONS
    assert "roic" in BANK_BLOCKED
    assert "ev" in BANK_BLOCKED


def test_margin_formula() -> None:
    m = _div_metric("gross_margin", 50.0, 200.0, None)
    assert m["value"] == 0.25
    assert m["null_reason"] is None
    z = _div_metric("gross_margin", 50.0, 0.0, None)
    assert z["value"] is None


def test_null_metric_honest() -> None:
    n = _null_metric("ebitda", "da_not_in_dre")
    assert n["value"] is None
    assert n["null_reason"] == "da_not_in_dre"
