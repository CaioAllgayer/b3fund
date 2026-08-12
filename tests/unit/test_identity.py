"""Identity: official keys only, no fuzzy names."""

from __future__ import annotations

import zipfile
from datetime import date, datetime
from pathlib import Path

import pandas as pd

from b3fund.config import Settings, ensure_runtime_dirs
from b3fund.identity.build import collapse_listings, dedup_companies, economic_type
from b3fund.identity.resolve import ResolveError, resolve_instrument
from b3fund.providers.cvm.parse_capital import parse_share_capital_from_zip
from b3fund.providers.cvm.parse_fca import parse_fca_zip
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


def test_economic_type_bank_vs_industry() -> None:
    assert economic_type("Bancos") == "financial"
    assert economic_type("Energia Elétrica", "CEMIG") == "non_financial"


def test_dedup_companies_prefers_ativo() -> None:
    raw = pd.DataFrame(
        [
            {
                "company_id": "cvm-002453",
                "cvm_code": "2453",
                "cnpj": "17155730000164",
                "legal_name": "CEMIG OLD",
                "status": "CANCELADO",
                "registration_date": date(1971, 1, 1),
                "sector_activity": "Energia",
            },
            {
                "company_id": "cvm-002453",
                "cvm_code": "2453",
                "cnpj": "17155730000164",
                "legal_name": "CEMIG",
                "status": "ATIVO",
                "registration_date": date(1971, 1, 1),
                "sector_activity": "Energia Elétrica",
            },
        ]
    )
    out, issues = dedup_companies(raw, ingested_at=datetime(2026, 1, 1))
    assert len(out) == 1
    assert out.iloc[0]["legal_name"] == "CEMIG"
    assert issues.empty


def test_ticker_cnpj_conflict_not_mapped() -> None:
    companies = pd.DataFrame(
        [
            {
                "company_id": "cvm-000001",
                "cvm_code": "1",
                "cnpj": "11111111000191",
                "legal_name": "A",
                "sector_activity": "X",
            },
            {
                "company_id": "cvm-000002",
                "cvm_code": "2",
                "cnpj": "22222222000191",
                "legal_name": "B",
                "sector_activity": "X",
            },
        ]
    )
    raw = pd.DataFrame(
        [
            {
                "ticker": "FAKE3",
                "company_id": "cvm-000001",
                "cvm_code": "1",
                "cnpj": "11111111000191",
                "share_class": "ON",
                "share_class_detail": None,
                "unit_composition": None,
                "segment": None,
                "listed_from": date(2010, 1, 1),
                "listed_to": None,
                "document_reference_date": date(2024, 1, 1),
                "document_version": 1,
                "source_file": "fca.zip",
            },
            {
                "ticker": "FAKE3",
                "company_id": "cvm-000002",
                "cvm_code": "2",
                "cnpj": "22222222000191",
                "share_class": "ON",
                "share_class_detail": None,
                "unit_composition": None,
                "segment": None,
                "listed_from": date(2015, 1, 1),
                "listed_to": None,
                "document_reference_date": date(2024, 1, 1),
                "document_version": 1,
                "source_file": "fca.zip",
            },
        ]
    )
    listings, issues = collapse_listings(raw, companies, ingested_at=datetime(2026, 1, 1))
    assert (listings["mapping_status"] == "conflict").all()
    assert (issues["issue_type"] == "ticker_cnpj_conflict").any()


def test_parse_fca_and_resolve(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    zpath = tmp_path / "fca_cia_aberta_2025.zip"
    geral = (
        "CNPJ_Companhia;Data_Referencia;Versao;ID_Documento;Nome_Empresarial;Codigo_CVM\n"
        "17.155.730/0001-64;2025-01-01;1;1;CIA ENERG MINAS GERAIS - CEMIG;2453\n"
    )
    vm = (
        "CNPJ_Companhia;Data_Referencia;Versao;ID_Documento;Nome_Empresarial;"
        "Valor_Mobiliario;Sigla_Classe_Acao_Preferencial;Classe_Acao_Preferencial;"
        "Codigo_Negociacao;Composicao_BDR_Unit;Mercado;Sigla_Entidade_Administradora;"
        "Entidade_Administradora;Data_Inicio_Negociacao;Data_Fim_Negociacao;"
        "Segmento;Data_Inicio_Listagem;Data_Fim_Listagem\n"
        "17.155.730/0001-64;2025-01-01;1;1;CEMIG;Ações Ordinárias;;;CMIG3;;Bolsa;B3;B3;"
        "1971-01-01;;Nível 1;1971-01-01;\n"
        "17.155.730/0001-64;2025-01-01;1;1;CEMIG;Ações Preferenciais;;;CMIG4;;Bolsa;B3;B3;"
        "1971-01-01;;Nível 1;1971-01-01;\n"
        "17.155.730/0001-64;2025-01-01;1;1;CEMIG;Debêntures;;;;;Balcão Organizado;B3;B3;"
        "2020-01-01;;Básico;;\n"
    )
    with zipfile.ZipFile(zpath, "w") as zf:
        zf.writestr("fca_cia_aberta_geral_2025.csv", geral.encode("latin-1"))
        zf.writestr("fca_cia_aberta_valor_mobiliario_2025.csv", vm.encode("latin-1"))
    parsed = parse_fca_zip(zpath, source_file=zpath.name, ingested_at=datetime(2026, 1, 1))
    assert parsed.num_rows == 2
    tickers = set(parsed.column("ticker").to_pylist())
    assert tickers == {"CMIG3", "CMIG4"}

    companies = pd.DataFrame(
        [
            {
                "company_id": "cvm-002453",
                "cvm_code": "2453",
                "cnpj": "17155730000164",
                "legal_name": "CIA ENERG MINAS GERAIS - CEMIG",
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
    companies, _iss0 = dedup_companies(companies, ingested_at=datetime(2026, 1, 1))
    listings, issues = collapse_listings(
        parsed.to_pandas(), companies, ingested_at=datetime(2026, 1, 1)
    )
    assert issues.empty
    assert set(listings["ticker"]) == {"CMIG3", "CMIG4"}
    assert (listings["mapping_status"] == "mapped").all()

    from b3fund.identity.build import tables_from_frames

    co, li, iss = tables_from_frames(companies, listings, issues)
    write_identity_table(settings.canonical_identity, "companies", co)
    write_identity_table(settings.canonical_identity, "listings", li)
    write_identity_table(settings.canonical_identity, "issues", iss)
    refresh_identity_views(settings.duckdb_path, settings.canonical_identity, settings.canonical_cvm)

    r = resolve_instrument("CMIG4", settings=settings)
    assert r.cvm_code == "2453"
    assert r.share_class == "PN"
    assert r.company_id == "cvm-002453"
    try:
        resolve_instrument("XXXX3", settings=settings)
        raise AssertionError("should not resolve unknown ticker")
    except ResolveError as exc:
        assert exc.code == "not_found"


def test_parse_capital_preserves_share_counts(tmp_path: Path) -> None:
    zpath = tmp_path / "dfp_cia_aberta_2024.zip"
    cap = (
        "CNPJ_CIA;DT_REFER;VERSAO;DENOM_CIA;QT_ACAO_ORDIN_CAP_INTEGR;QT_ACAO_PREF_CAP_INTEGR;"
        "QT_ACAO_TOTAL_CAP_INTEGR;QT_ACAO_ORDIN_TESOURO;QT_ACAO_PREF_TESOURO;QT_ACAO_TOTAL_TESOURO\n"
        "17.155.730/0001-64;2024-12-31;1;CEMIG;735852546;1467414292;2203266838;0;0;0\n"
    )
    with zipfile.ZipFile(zpath, "w") as zf:
        zf.writestr("dfp_cia_aberta_composicao_capital_2024.csv", cap.encode("latin-1"))
    table = parse_share_capital_from_zip(
        zpath, filing_type="DFP", source_file=zpath.name, ingested_at=datetime(2026, 1, 1)
    )
    assert table.num_rows == 1
    d = table.to_pydict()
    assert d["ordinary_issued"][0] == 735852546
    assert d["preferred_issued"][0] == 1467414292
    assert d["available_at"][0] is None  # not invented
