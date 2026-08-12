"""API contract tests on an isolated identity fixture."""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path

import pandas as pd
from fastapi.testclient import TestClient

from b3fund.api.app import create_app
from b3fund.config import Settings, ensure_runtime_dirs
from b3fund.identity.build import collapse_listings, dedup_companies, tables_from_frames
from b3fund.storage.identity_writer import refresh_identity_views, write_identity_table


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


def test_api_instrument_and_unknown(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    companies = pd.DataFrame(
        [
            {
                "company_id": "cvm-002453",
                "cvm_code": "2453",
                "cnpj": "17155730000164",
                "legal_name": "CEMIG",
                "trade_name": "CEMIG",
                "status": "ATIVO",
                "registration_date": date(1971, 1, 1),
                "cancellation_date": None,
                "sector_activity": "Energia Elétrica",
                "source": "cvm-cad",
                "source_file": "cad.csv",
                "ingested_at": datetime(2026, 1, 1),
            }
        ]
    )
    companies, _ = dedup_companies(companies, ingested_at=datetime(2026, 1, 1))
    raw = pd.DataFrame(
        [
            {
                "ticker": "CMIG4",
                "company_id": "cvm-002453",
                "cvm_code": "2453",
                "cnpj": "17155730000164",
                "share_class": "PN",
                "share_class_detail": None,
                "unit_composition": None,
                "segment": "N1",
                "listed_from": date(1971, 1, 1),
                "listed_to": None,
                "document_reference_date": date(2025, 1, 1),
                "document_version": 1,
                "source_file": "fca.zip",
            }
        ]
    )
    listings, issues = collapse_listings(raw, companies, ingested_at=datetime(2026, 1, 1))
    co, li, iss = tables_from_frames(companies, listings, issues)
    write_identity_table(settings.canonical_identity, "companies", co)
    write_identity_table(settings.canonical_identity, "listings", li)
    write_identity_table(settings.canonical_identity, "issues", iss)
    refresh_identity_views(settings.duckdb_path, settings.canonical_identity, settings.canonical_cvm)

    client = TestClient(create_app(settings))
    assert client.get("/v1/health").json()["status"] == "ok"
    r = client.get("/v1/instruments/CMIG4")
    assert r.status_code == 200
    assert r.json()["cvm_code"] == "2453"
    c = client.get("/v1/companies/CMIG4")
    assert c.status_code == 200
    assert c.json()["company_id"] == "cvm-002453"
    missing = client.get("/v1/instruments/XXXX3")
    assert missing.status_code == 404
