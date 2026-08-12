"""Parse CVM Formulário Cadastral (FCA) into listing rows.

Official join keys: CNPJ + Codigo_CVM + Codigo_Negociacao.
No name matching.
"""

from __future__ import annotations

import re
import zipfile
from datetime import datetime
from pathlib import Path

import pandas as pd
import pyarrow as pa

from b3fund.providers.cvm.parse import (
    _norm_cnpj,
    _norm_cvm,
    _parse_date,
    _read_csv_bytes,
    company_id_from_cvm,
)

TICKER_RE = re.compile(r"^[A-Z]{4}\d{1,2}$")

EQUITY_TYPES: dict[str, str] = {
    "ACOES ORDINARIAS": "ON",
    "AÇÕES ORDINÁRIAS": "ON",
    "ACOES PREFERENCIAIS": "PN",
    "AÇÕES PREFERENCIAIS": "PN",
    "UNITS": "UNIT",
    "UNIT": "UNIT",
    "CERTIFICADO DE DEPOSITO DE ACOES": "UNIT",
    "CERTIFICADO DE DEPÓSITO DE AÇÕES": "UNIT",
}


def _fold(s: object) -> str:
    raw = str(s or "").strip().upper()
    return (
        raw.replace("Á", "A")
        .replace("À", "A")
        .replace("Ã", "A")
        .replace("Â", "A")
        .replace("É", "E")
        .replace("Ê", "E")
        .replace("Í", "I")
        .replace("Ó", "O")
        .replace("Ô", "O")
        .replace("Õ", "O")
        .replace("Ú", "U")
        .replace("Ç", "C")
    )


def _share_class(valor_mobiliario: object) -> str | None:
    key = _fold(valor_mobiliario)
    if key in EQUITY_TYPES:
        return EQUITY_TYPES[key]
    if "ORDINAR" in key and "ACOE" in key:
        return "ON"
    if "PREFERENC" in key and "ACOE" in key:
        return "PN"
    if "UNIT" in key:
        return "UNIT"
    return None


def parse_fca_zip(zip_path: Path, *, source_file: str, ingested_at: datetime) -> pa.Table:
    """Return equity listings declared in one FCA yearly package."""
    with zipfile.ZipFile(zip_path) as zf:
        names = {Path(n).name.lower(): n for n in zf.namelist()}
        vm_name = next((n for k, n in names.items() if "valor_mobiliario" in k), None)
        geral_name = next((n for k, n in names.items() if "geral" in k), None)
        if vm_name is None:
            return _empty_listings()
        vm = _read_csv_bytes(zf.read(vm_name))
        geral = _read_csv_bytes(zf.read(geral_name)) if geral_name else pd.DataFrame()

    if vm.empty:
        return _empty_listings()

    vm_cols = {c.upper(): c for c in vm.columns}
    ge_cols = {c.upper(): c for c in geral.columns} if not geral.empty else {}

    def vmcol(*opts: str) -> pd.Series:
        for o in opts:
            if o in vm_cols:
                return vm[vm_cols[o]]
        return pd.Series([None] * len(vm))

    cnpj = vmcol("CNPJ_COMPANHIA", "CNPJ_CIA").map(_norm_cnpj)
    ref = vmcol("DATA_REFERENCIA", "DT_REFER").map(_parse_date)
    vers = pd.to_numeric(vmcol("VERSAO", "VERSÃO"), errors="coerce").fillna(1).astype(int)
    id_doc = vmcol("ID_DOCUMENTO", "ID_DOC").astype(str)
    ticker = vmcol("CODIGO_NEGOCIACAO", "CODIGO_NEGOCIAÇÃO").astype(str).str.strip().str.upper()
    valor = vmcol("VALOR_MOBILIARIO", "VALOR_MOBILIÁRIO")
    mercado = vmcol("MERCADO").astype(str)
    classe_sigla = vmcol("SIGLA_CLASSE_ACAO_PREFERENCIAL", "SIGLA_CLASSE_ACAO_PREFERENCIAL")
    start = vmcol("DATA_INICIO_NEGOCIACAO", "DATA_INÍCIO_NEGOCIACAO").map(_parse_date)
    end = vmcol("DATA_FIM_NEGOCIACAO").map(_parse_date)
    list_start = vmcol("DATA_INICIO_LISTAGEM").map(_parse_date)
    list_end = vmcol("DATA_FIM_LISTAGEM").map(_parse_date)
    segmento = vmcol("SEGMENTO").astype(str).str.strip()
    admin = vmcol("SIGLA_ENTIDADE_ADMINISTRADORA").astype(str).str.strip().str.upper()
    unit_comp = vmcol("COMPOSICAO_BDR_UNIT", "COMPOSIÇÃO_BDR_UNIT").astype(str).str.strip()

    # CNPJ → CVM from geral (same package)
    cnpj_to_cvm: dict[str, str] = {}
    if not geral.empty:
        g_cnpj = None
        g_cvm = None
        for o in ("CNPJ_COMPANHIA", "CNPJ_CIA"):
            if o in ge_cols:
                g_cnpj = geral[ge_cols[o]].map(_norm_cnpj)
                break
        for o in ("CODIGO_CVM", "CD_CVM"):
            if o in ge_cols:
                g_cvm = geral[ge_cols[o]].map(_norm_cvm)
                break
        if g_cnpj is not None and g_cvm is not None:
            for a, b in zip(g_cnpj.tolist(), g_cvm.tolist(), strict=False):
                if a and b and a not in cnpj_to_cvm:
                    cnpj_to_cvm[str(a)] = str(b)

    rows: list[dict[str, object]] = []
    for i in range(len(vm)):
        t = str(ticker.iloc[i] or "").strip().upper()
        if not TICKER_RE.match(t):
            continue
        klass = _share_class(valor.iloc[i])
        if klass is None:
            continue
        merc = _fold(mercado.iloc[i])
        if merc and "BOLSA" not in merc:
            continue
        adm = str(admin.iloc[i] or "")
        if adm and adm not in {"", "B3", "NAN", "NONE", "BVMF", "BOVESPA"}:
            continue
        cn = str(cnpj.iloc[i] or "")
        if not cn:
            continue
        cv = cnpj_to_cvm.get(cn, "")
        sigla = str(classe_sigla.iloc[i] or "").strip().upper()
        if sigla in {"NAN", "NONE"}:
            sigla = ""
        rows.append(
            {
                "ticker": t,
                "company_id": company_id_from_cvm(cv) if cv else "",
                "cvm_code": cv,
                "cnpj": cn,
                "share_class": klass,
                "share_class_detail": sigla or None,
                "unit_composition": unit_comp.iloc[i] or None,
                "segment": segmento.iloc[i] or None,
                "listed_from": start.iloc[i] or list_start.iloc[i],
                "listed_to": end.iloc[i] or list_end.iloc[i],
                "document_reference_date": ref.iloc[i],
                "document_version": int(vers.iloc[i]),
                "document_id": str(id_doc.iloc[i] or "") or None,
                "source": "cvm-fca",
                "source_file": source_file,
                "ingested_at": ingested_at.replace(tzinfo=None),
            }
        )
    if not rows:
        return _empty_listings()
    return pa.Table.from_pandas(pd.DataFrame(rows), preserve_index=False)


def _empty_listings() -> pa.Table:
    return pa.Table.from_pandas(
        pd.DataFrame(
            columns=[
                "ticker",
                "company_id",
                "cvm_code",
                "cnpj",
                "share_class",
                "share_class_detail",
                "unit_composition",
                "segment",
                "listed_from",
                "listed_to",
                "document_reference_date",
                "document_version",
                "document_id",
                "source",
                "source_file",
                "ingested_at",
            ]
        ),
        preserve_index=False,
    )
