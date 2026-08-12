from b3fund.identity.b3_enrich import infer_scale
from b3fund.providers.b3.listed import parse_br_date, parse_br_number


def test_parse_br_numbers() -> None:
    assert parse_br_number("956.601.911") == 956_601_911
    assert parse_br_number("0,11020257159") == 0.11020257159
    assert parse_br_number("14.308.909.475,00") == 14_308_909_475.0


def test_parse_br_date() -> None:
    assert parse_br_date("18/06/2026").isoformat() == "2026-06-18"  # type: ignore[union-attr]
    assert parse_br_date("31/12/9999") is None


def test_infer_scale_units_and_thousands() -> None:
    # PETRO-like
    f, s = infer_scale(12_888_732_761, 12_888_732_761)
    assert f == 1.0
    assert s == "matched_units"
    # CEMIG-like (CVM thousands vs B3 units)
    f, s = infer_scale(2_861_782, 2_861_781_895)
    assert f == 1000.0
    assert s == "matched_thousands"
    f, s = infer_scale(100.0, 999_999_999.0)
    assert f is None
    assert s == "unmatched"
