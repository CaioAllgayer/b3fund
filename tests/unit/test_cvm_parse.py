"""Unit tests for CVM parse (fixtures, no network)."""

from __future__ import annotations

import zipfile
from datetime import date, datetime
from pathlib import Path

from b3fund.providers.cvm.parse import (
    company_id_from_cvm,
    filing_id_from_parts,
    parse_companies_csv,
    parse_filings_and_lines,
    scale_factor,
)


def test_cvm_c_scale_factor_mil_and_unidade() -> None:
    """CVM-C: monetary scale mapping."""
    assert scale_factor("MIL") == 1000.0
    assert scale_factor("UNIDADE") == 1.0
    assert scale_factor("milhão") == 1_000_000.0
    # unknown → 1.0 (no silent invention of other factors)
    assert scale_factor("XYZ") == 1.0


def test_company_and_filing_ids_stable() -> None:
    assert company_id_from_cvm("9512") == "cvm-009512"
    assert company_id_from_cvm("009512") == "cvm-009512"
    a = filing_id_from_parts("DFP", "9512", date(2024, 12, 31), 1, "144874")
    b = filing_id_from_parts("DFP", "9512", date(2024, 12, 31), 1, "144874")
    c = filing_id_from_parts("DFP", "9512", date(2024, 12, 31), 2, "144874")
    assert a == b
    assert a != c


def test_parse_companies_and_statements_fixture(tmp_path: Path) -> None:
    cad = tmp_path / "cad_cia_aberta.csv"
    cad.write_text(
        "CNPJ_CIA;DENOM_SOCIAL;DENOM_COMERC;DT_REG;DT_CONST;DT_CANCEL;MOTIVO_CANCEL;SIT;"
        "DT_INI_SIT;CD_CVM;SETOR_ATIV\n"
        "33.000.167/0001-01;PETROLEO BRASILEIRO S.A. PETROBRAS;PETROBRAS;1977-01-01;;;"
        ";ATIVO;1977-01-01;9512;Petróleo\n",
        encoding="latin-1",
    )
    companies = parse_companies_csv(
        cad, source_file="cad_cia_aberta.csv", ingested_at=datetime(2026, 1, 1)
    )
    assert companies.num_rows == 1
    row = companies.to_pydict()
    assert row["cvm_code"][0] == "9512"
    assert row["company_id"][0] == "cvm-009512"
    assert row["legal_name"][0].startswith("PETROLEO")

    # build mini DFP zip
    zpath = tmp_path / "dfp_cia_aberta_2024.zip"
    meta = (
        "CNPJ_CIA;DT_REFER;VERSAO;DENOM_CIA;CD_CVM;CATEG_DOC;ID_DOC;DT_RECEB;LINK_DOC\n"
        "33.000.167/0001-01;2024-12-31;1;PETROBRAS;9512;DFP;100;2025-02-20;http://x\n"
        "33.000.167/0001-01;2024-12-31;2;PETROBRAS;9512;DFP;101;2025-03-15;http://y\n"
    )
    dre = (
        "CNPJ_CIA;DT_REFER;VERSAO;DENOM_CIA;CD_CVM;GRUPO_DFP;MOEDA;ESCALA_MOEDA;"
        "ORDEM_EXERC;DT_INI_EXERC;DT_FIM_EXERC;CD_CONTA;DS_CONTA;VL_CONTA;ST_CONTA_FIXA\n"
        "33.000.167/0001-01;2024-12-31;1;PETROBRAS;9512;DF Consolidado - Demonstração do Resultado;"
        "REAL;MIL;ÚLTIMO;2024-01-01;2024-12-31;3.01;Receita;1000.0000000000;S\n"
        "33.000.167/0001-01;2024-12-31;2;PETROBRAS;9512;DF Consolidado - Demonstração do Resultado;"
        "REAL;MIL;ÚLTIMO;2024-01-01;2024-12-31;3.01;Receita;1100.0000000000;S\n"
    )
    with zipfile.ZipFile(zpath, "w") as zf:
        zf.writestr("dfp_cia_aberta_2024.csv", meta.encode("latin-1"))
        zf.writestr("dfp_cia_aberta_DRE_con_2024.csv", dre.encode("latin-1"))

    filings, lines = parse_filings_and_lines(
        zpath,
        filing_type="DFP",
        source_file="dfp_cia_aberta_2024.zip",
        ingested_at=datetime(2026, 1, 1),
    )
    assert filings.num_rows == 2  # both versions preserved
    assert lines.num_rows == 2
    ld = lines.to_pydict()
    # scale MIL → value * 1000
    assert abs(ld["original_value"][0] - 1000.0) < 1e-9
    assert abs(ld["value"][0] - 1_000_000.0) < 1e-6
    assert ld["original_scale"][0] == "MIL"
    assert ld["statement_type"][0] == "DRE"
    assert ld["scope"][0] == "consolidated"
    # point-in-time
    assert ld["reference_date"][0] == date(2024, 12, 31)
    assert ld["available_at"][0] == date(2025, 2, 20)
    assert ld["available_at"][1] == date(2025, 3, 15)
    assert ld["version"][0] == 1
    assert ld["version"][1] == 2
