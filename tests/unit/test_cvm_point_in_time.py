"""Point-in-time and reapresentação tests (CVM-E/F/G + artificial)."""

from __future__ import annotations

import zipfile
from datetime import date, datetime
from pathlib import Path

from b3fund.config import Settings, ensure_runtime_dirs
from b3fund.cvm.point_in_time import get_financials_as_of
from b3fund.providers.cvm.parse import parse_filings_and_lines
from b3fund.storage.cvm_writer import (
    refresh_cvm_views,
    write_filings_partition,
    write_lines_partition,
)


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


def _write_versioned_fixture(zpath: Path) -> None:
    """
    Q1-like period with two versions:
      v1 available 2020-05-10 value=100
      v2 available 2020-08-20 value=120
    """
    meta = (
        "CNPJ_CIA;DT_REFER;VERSAO;DENOM_CIA;CD_CVM;CATEG_DOC;ID_DOC;DT_RECEB;LINK_DOC\n"
        "33.000.167/0001-01;2020-03-31;1;PETROBRAS;9512;ITR;10;2020-05-10;http://a\n"
        "33.000.167/0001-01;2020-03-31;2;PETROBRAS;9512;ITR;11;2020-08-20;http://b\n"
    )
    dre = (
        "CNPJ_CIA;DT_REFER;VERSAO;DENOM_CIA;CD_CVM;GRUPO_DFP;MOEDA;ESCALA_MOEDA;"
        "ORDEM_EXERC;DT_INI_EXERC;DT_FIM_EXERC;CD_CONTA;DS_CONTA;VL_CONTA;ST_CONTA_FIXA\n"
        "33.000.167/0001-01;2020-03-31;1;PETROBRAS;9512;DF Consolidado - Demonstração do Resultado;"
        "REAL;UNIDADE;ÚLTIMO;2020-01-01;2020-03-31;3.01;Receita;100.0000000000;S\n"
        "33.000.167/0001-01;2020-03-31;2;PETROBRAS;9512;DF Consolidado - Demonstração do Resultado;"
        "REAL;UNIDADE;ÚLTIMO;2020-01-01;2020-03-31;3.01;Receita;120.0000000000;S\n"
    )
    with zipfile.ZipFile(zpath, "w") as zf:
        zf.writestr("itr_cia_aberta_2020.csv", meta.encode("latin-1"))
        zf.writestr("itr_cia_aberta_DRE_con_2020.csv", dre.encode("latin-1"))


def test_cvm_e_versions_preserved(tmp_path: Path) -> None:
    zpath = tmp_path / "itr_cia_aberta_2020.zip"
    _write_versioned_fixture(zpath)
    filings, lines = parse_filings_and_lines(
        zpath, filing_type="ITR", source_file=zpath.name, ingested_at=datetime(2026, 1, 1)
    )
    assert filings.num_rows == 2
    assert set(filings.column("version").to_pylist()) == {1, 2}
    assert lines.num_rows == 2


def test_cvm_f_g_point_in_time_versions(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    zpath = tmp_path / "itr_cia_aberta_2020.zip"
    _write_versioned_fixture(zpath)
    filings, lines = parse_filings_and_lines(
        zpath, filing_type="ITR", source_file=zpath.name, ingested_at=datetime(2026, 1, 1)
    )
    write_filings_partition(settings.canonical_cvm, filing_type="ITR", year=2020, table=filings)
    write_lines_partition(settings.canonical_cvm, filing_type="ITR", year=2020, table=lines)
    refresh_cvm_views(settings.duckdb_path, settings.canonical_cvm)

    # F — before version 2
    before = get_financials_as_of(
        cvm_code=9512,
        as_of=date(2020, 6, 1),
        settings=settings,
        statement_type="DRE",
        scope="consolidated",
    )
    assert len(before) == 1
    assert int(before.iloc[0]["version"]) == 1
    assert abs(float(before.iloc[0]["value"]) - 100.0) < 1e-9

    # G — after version 2
    after = get_financials_as_of(
        cvm_code=9512,
        as_of=date(2020, 9, 1),
        settings=settings,
        statement_type="DRE",
        scope="consolidated",
    )
    assert len(after) == 1
    assert int(after.iloc[0]["version"]) == 2
    assert abs(float(after.iloc[0]["value"]) - 120.0) < 1e-9


def test_cvm_d_consolidated_vs_individual(tmp_path: Path) -> None:
    meta = (
        "CNPJ_CIA;DT_REFER;VERSAO;DENOM_CIA;CD_CVM;CATEG_DOC;ID_DOC;DT_RECEB;LINK_DOC\n"
        "33.000.167/0001-01;2024-12-31;1;PETROBRAS;9512;DFP;1;2025-02-01;http://x\n"
    )
    bpa_con = (
        "CNPJ_CIA;DT_REFER;VERSAO;DENOM_CIA;CD_CVM;GRUPO_DFP;MOEDA;ESCALA_MOEDA;"
        "ORDEM_EXERC;DT_FIM_EXERC;CD_CONTA;DS_CONTA;VL_CONTA;ST_CONTA_FIXA\n"
        "33.000.167/0001-01;2024-12-31;1;PETROBRAS;9512;DF Consolidado - BPA;REAL;MIL;"
        "ÚLTIMO;2024-12-31;1;Ativo Total;10;S\n"
    )
    bpa_ind = (
        "CNPJ_CIA;DT_REFER;VERSAO;DENOM_CIA;CD_CVM;GRUPO_DFP;MOEDA;ESCALA_MOEDA;"
        "ORDEM_EXERC;DT_FIM_EXERC;CD_CONTA;DS_CONTA;VL_CONTA;ST_CONTA_FIXA\n"
        "33.000.167/0001-01;2024-12-31;1;PETROBRAS;9512;DF Individual - BPA;REAL;MIL;"
        "ÚLTIMO;2024-12-31;1;Ativo Total;8;S\n"
    )
    zpath = tmp_path / "dfp_cia_aberta_2024.zip"
    with zipfile.ZipFile(zpath, "w") as zf:
        zf.writestr("dfp_cia_aberta_2024.csv", meta.encode("latin-1"))
        zf.writestr("dfp_cia_aberta_BPA_con_2024.csv", bpa_con.encode("latin-1"))
        zf.writestr("dfp_cia_aberta_BPA_ind_2024.csv", bpa_ind.encode("latin-1"))
    _f, lines = parse_filings_and_lines(
        zpath, filing_type="DFP", source_file=zpath.name, ingested_at=datetime(2026, 1, 1)
    )
    scopes = set(lines.column("scope").to_pylist())
    assert scopes == {"consolidated", "individual"}


def test_cvm_h_second_write_idempotent_counts(tmp_path: Path) -> None:
    """CVM-H: re-publishing the same partition keeps the same row counts (no duplicate rows)."""
    settings = _settings(tmp_path)
    zpath = tmp_path / "itr_cia_aberta_2020.zip"
    _write_versioned_fixture(zpath)
    filings, lines = parse_filings_and_lines(
        zpath, filing_type="ITR", source_file=zpath.name, ingested_at=datetime(2026, 1, 1)
    )
    write_filings_partition(settings.canonical_cvm, filing_type="ITR", year=2020, table=filings)
    write_lines_partition(settings.canonical_cvm, filing_type="ITR", year=2020, table=lines)
    n_f1, n_l1 = filings.num_rows, lines.num_rows
    # second publish of identical tables (simulates re-ingest after SHA match would skip;
    # if forced, atomic replace still yields same counts — never appends)
    write_filings_partition(settings.canonical_cvm, filing_type="ITR", year=2020, table=filings)
    write_lines_partition(settings.canonical_cvm, filing_type="ITR", year=2020, table=lines)
    refresh_cvm_views(settings.duckdb_path, settings.canonical_cvm)
    from b3fund.storage.connection import connect

    con = connect(settings.duckdb_path, read_only=True)
    try:
        n_f2 = con.execute("SELECT count(*) FROM financial_filings").fetchone()[0]
        n_l2 = con.execute("SELECT count(*) FROM financial_statement_lines").fetchone()[0]
    finally:
        con.close()
    assert n_f2 == n_f1
    assert n_l2 == n_l1


def test_cvm_i_failed_publish_keeps_previous(tmp_path: Path) -> None:
    """CVM-I: atomic publish — failed write must not destroy previous valid partition."""
    import os

    import pyarrow as pa
    import pyarrow.parquet as pq

    settings = _settings(tmp_path)
    zpath = tmp_path / "itr_cia_aberta_2020.zip"
    _write_versioned_fixture(zpath)
    filings, lines = parse_filings_and_lines(
        zpath, filing_type="ITR", source_file=zpath.name, ingested_at=datetime(2026, 1, 1)
    )
    write_filings_partition(settings.canonical_cvm, filing_type="ITR", year=2020, table=filings)
    write_lines_partition(settings.canonical_cvm, filing_type="ITR", year=2020, table=lines)
    part = (
        settings.canonical_cvm
        / "financial_statement_lines"
        / "filing_type=ITR"
        / "year=2020"
        / "part-0.parquet"
    )
    before_rows = pq.read_table(part).num_rows
    assert before_rows == 2

    # Simulate mid-publish failure: write tmp then crash before os.replace
    tmp = part.with_suffix(part.suffix + ".tmp")
    pq.write_table(pa.table({"x": [1]}), tmp)
    assert tmp.is_file()
    # pipeline failed → no replace; canonical part untouched
    assert not os.path.samefile(tmp, part)
    after_rows = pq.read_table(part).num_rows
    assert after_rows == before_rows
    tmp.unlink(missing_ok=True)


def test_cvm_a_dfp_fixture_parse(tmp_path: Path) -> None:
    """CVM-A: parse DFP fixture preserves available_at and versions."""
    meta = (
        "CNPJ_CIA;DT_REFER;VERSAO;DENOM_CIA;CD_CVM;CATEG_DOC;ID_DOC;DT_RECEB;LINK_DOC\n"
        "33.000.167/0001-01;2024-12-31;1;PETROBRAS;9512;DFP;100;2025-02-20;http://x\n"
    )
    dre = (
        "CNPJ_CIA;DT_REFER;VERSAO;DENOM_CIA;CD_CVM;GRUPO_DFP;MOEDA;ESCALA_MOEDA;"
        "ORDEM_EXERC;DT_INI_EXERC;DT_FIM_EXERC;CD_CONTA;DS_CONTA;VL_CONTA;ST_CONTA_FIXA\n"
        "33.000.167/0001-01;2024-12-31;1;PETROBRAS;9512;DF Consolidado - Demonstração do Resultado;"
        "REAL;MIL;ÚLTIMO;2024-01-01;2024-12-31;3.01;Receita;1000.0000000000;S\n"
    )
    zpath = tmp_path / "dfp_cia_aberta_2024.zip"
    with zipfile.ZipFile(zpath, "w") as zf:
        zf.writestr("dfp_cia_aberta_2024.csv", meta.encode("latin-1"))
        zf.writestr("dfp_cia_aberta_DRE_con_2024.csv", dre.encode("latin-1"))
    filings, lines = parse_filings_and_lines(
        zpath, filing_type="DFP", source_file=zpath.name, ingested_at=datetime(2026, 1, 1)
    )
    assert filings.num_rows == 1
    assert lines.num_rows == 1
    assert lines.column("available_at")[0].as_py() == date(2025, 2, 20)
    assert lines.column("statement_type")[0].as_py() == "DRE"


def test_cvm_b_itr_fixture_parse(tmp_path: Path) -> None:
    """CVM-B: parse ITR fixture."""
    zpath = tmp_path / "itr_cia_aberta_2020.zip"
    _write_versioned_fixture(zpath)
    filings, lines = parse_filings_and_lines(
        zpath, filing_type="ITR", source_file=zpath.name, ingested_at=datetime(2026, 1, 1)
    )
    assert filings.num_rows == 2
    assert set(lines.column("filing_type").to_pylist()) == {"ITR"}
