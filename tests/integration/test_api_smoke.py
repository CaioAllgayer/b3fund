"""Smoke: PETR4 VALE3 ITUB4 BBAS3 CMIG4 against the real local canonical store."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from b3fund.api.app import create_app
from b3fund.config import load_settings

TICKERS = ["PETR4", "VALE3", "ITUB4", "BBAS3", "CMIG4"]


@pytest.fixture(scope="module")
def client() -> TestClient:
    settings = load_settings()
    if not (settings.canonical_identity / "listings" / "part-0.parquet").is_file():
        pytest.skip("identity listings not ingested")
    return TestClient(create_app(settings))


def test_status_and_methodology(client: TestClient) -> None:
    st = client.get("/v1/status")
    assert st.status_code == 200
    body = st.json()
    assert body["status"] in {"ok", "partial", "stale", "empty", "failed"}
    md = client.get("/v1/methodology")
    assert md.status_code == 200
    assert "definitions" in md.json()


def test_unknown_ticker_404(client: TestClient) -> None:
    r = client.get("/v1/instruments/XXXX3")
    assert r.status_code == 404


@pytest.mark.parametrize("ticker", TICKERS)
def test_instrument_and_fundamentals(client: TestClient, ticker: str) -> None:
    inst = client.get(f"/v1/instruments/{ticker}")
    assert inst.status_code == 200, inst.text
    assert inst.json()["ticker"] == ticker
    fund = client.get(f"/v1/companies/{ticker}/fundamentals")
    assert fund.status_code == 200, fund.text
    payload = fund.json()
    assert payload["as_of"]
    ids = {m["id"] for m in payload["metrics"]}
    assert "roe" in ids
    assert "pe_ratio" in ids
    hist = client.get(f"/v1/companies/{ticker}/fundamentals", params={"as_of": "2020-05-15"})
    assert hist.status_code == 200, hist.text
    assert hist.json()["as_of"] == "2020-05-15"
