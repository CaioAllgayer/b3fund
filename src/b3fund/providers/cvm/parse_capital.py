"""Parse CVM composicao_capital CSVs inside DFP/ITR ZIPs."""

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
    filing_id_from_parts,
)

_CAP_RE = re.compile(r"^(dfp|itr)_cia_aberta_composicao_capital_(\d{4})\.csv$", re.I)


def parse_share_capital_from_zip(
    zip_path: Path,
    *,
    filing_type: str,
    source_file: str,
    ingested_at: datetime,
) -> pa.Table:
    filing_type = filing_type.upper()
    frames: list[pd.DataFrame] = []
    with zipfile.ZipFile(zip_path) as zf:
        for name in zf.namelist():
            base = Path(name).name
            if not _CAP_RE.match(base):
                continue
            raw = zf.read(name)
            if not raw.strip():
                continue
            df = _read_csv_bytes(raw)
            if df.empty:
                continue
            frames.append(_capital_from_df(df, filing_type, source_file, ingested_at))
    if not frames:
        return _empty()
    out = pd.concat(frames, ignore_index=True)
    return pa.Table.from_pandas(out, preserve_index=False)


def _num(s: pd.Series) -> pd.Series:
    # CVM typically emits integers or dot-decimal; do not treat '.' as thousands.
    return pd.to_numeric(s.astype(str).str.replace(",", ".", regex=False), errors="coerce")


def _capital_from_df(
    df: pd.DataFrame,
    filing_type: str,
    source_file: str,
    ingested_at: datetime,
) -> pd.DataFrame:
    cols = {c.upper(): c for c in df.columns}

    def col(*names: str) -> pd.Series:
        for n in names:
            if n in cols:
                return df[cols[n]]
        return pd.Series([None] * len(df))

    cnpj = col("CNPJ_CIA", "CNPJ_COMPANHIA").map(_norm_cnpj)
    cvm = col("CD_CVM", "CODIGO_CVM").map(_norm_cvm)
    ref = col("DT_REFER", "DATA_REFERENCIA").map(_parse_date)
    vers = pd.to_numeric(col("VERSAO"), errors="coerce").fillna(1).astype(int)
    ord_i = _num(col("QT_ACAO_ORDIN_CAP_INTEGR"))
    pref_i = _num(col("QT_ACAO_PREF_CAP_INTEGR"))
    tot_i = _num(col("QT_ACAO_TOTAL_CAP_INTEGR"))
    ord_t = _num(col("QT_ACAO_ORDIN_TESOURO"))
    pref_t = _num(col("QT_ACAO_PREF_TESOURO"))
    tot_t = _num(col("QT_ACAO_TOTAL_TESOURO"))

    rows: list[dict[str, object]] = []
    for i in range(len(df)):
        rd = ref.iloc[i]
        if rd is None:
            continue
        cn = str(cnpj.iloc[i] or "")
        cv = str(cvm.iloc[i] or "")
        v = int(vers.iloc[i])
        oi = _f(ord_i.iloc[i])
        pi = _f(pref_i.iloc[i])
        ti = _f(tot_i.iloc[i])
        ot = _f(ord_t.iloc[i]) or 0.0
        pt = _f(pref_t.iloc[i]) or 0.0
        tt = _f(tot_t.iloc[i]) or 0.0
        if ti is None:
            ti = (oi or 0.0) + (pi or 0.0)
        if tt == 0.0:
            tt = ot + pt
        if cv in {"", "0"}:
            cv = ""
        fid = filing_id_from_parts(filing_type, cv or cn, rd, v, None)
        rows.append(
            {
                "filing_id": fid,
                "company_id": company_id_from_cvm(cv) if cv else "",
                "cvm_code": cv,
                "cnpj": cn,
                "filing_type": filing_type,
                "reference_date": rd,
                "version": v,
                "available_at": None,
                "ordinary_issued": oi,
                "preferred_issued": pi,
                "total_issued": ti,
                "ordinary_treasury": ot,
                "preferred_treasury": pt,
                "total_treasury": tt,
                "ordinary_outstanding": None if oi is None else max(oi - ot, 0.0),
                "preferred_outstanding": None if pi is None else max(pi - pt, 0.0),
                "total_outstanding": None if ti is None else max(ti - tt, 0.0),
                "source": f"cvm-{filing_type.lower()}-capital",
                "source_file": source_file,
                "ingested_at": ingested_at.replace(tzinfo=None),
            }
        )
    return pd.DataFrame(rows) if rows else _empty().to_pandas()


def _f(v: object) -> float | None:
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return None
    try:
        return float(str(v))
    except (TypeError, ValueError):
        return None


def _empty() -> pa.Table:
    return pa.Table.from_pandas(
        pd.DataFrame(
            columns=[
                "filing_id",
                "company_id",
                "cvm_code",
                "cnpj",
                "filing_type",
                "reference_date",
                "version",
                "available_at",
                "ordinary_issued",
                "preferred_issued",
                "total_issued",
                "ordinary_treasury",
                "preferred_treasury",
                "total_treasury",
                "ordinary_outstanding",
                "preferred_outstanding",
                "total_outstanding",
                "source",
                "source_file",
                "ingested_at",
            ]
        ),
        preserve_index=False,
    )
