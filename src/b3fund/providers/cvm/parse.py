"""Parse CVM DFP/ITR ZIPs and company CSV into canonical-shaped tables."""

from __future__ import annotations

import hashlib
import re
import zipfile
from datetime import date, datetime
from pathlib import Path

import pandas as pd
import pyarrow as pa

SCALE_FACTORS: dict[str, float] = {
    "UNIDADE": 1.0,
    "UNIDADES": 1.0,
    "MIL": 1_000.0,
    "MILHAR": 1_000.0,
    "MILHAO": 1_000_000.0,
    "MILHÃO": 1_000_000.0,
    "MILHOES": 1_000_000.0,
    "MILHÕES": 1_000_000.0,
}

# filename pattern: dfp_cia_aberta_BPA_con_2024.csv
_STMT_RE = re.compile(
    r"^(dfp|itr)_cia_aberta_(BPA|BPP|DRE|DFC_MD|DFC_MI|DRA|DMPL|DVA)_(con|ind)_(\d{4})\.csv$",
    re.I,
)


def _read_csv_bytes(raw: bytes) -> pd.DataFrame:
    for enc in ("latin-1", "cp1252", "utf-8"):
        try:
            from io import BytesIO

            return pd.read_csv(
                BytesIO(raw),
                sep=";",
                dtype=str,
                encoding=enc,
                keep_default_na=False,
                na_values=["", "NA", "N/A", "null", "None"],
            )
        except UnicodeDecodeError:
            continue
    raise ValueError("unable to decode CSV")


def _parse_date(val: object) -> date | None:
    if val is None or (isinstance(val, float) and pd.isna(val)):
        return None
    s = str(val).strip()
    if not s or s.lower() in {"nan", "none", "nat"}:
        return None
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%Y%m%d"):
        try:
            return datetime.strptime(s[:10], fmt).date()
        except ValueError:
            continue
    try:
        return pd.to_datetime(s, dayfirst=False).date()
    except Exception:  # noqa: BLE001
        return None


def _norm_cnpj(val: object) -> str:
    s = re.sub(r"\D", "", str(val or ""))
    return s.zfill(14) if s else ""


def _norm_cvm(val: object) -> str:
    s = re.sub(r"\D", "", str(val or ""))
    return s.lstrip("0") or "0"


def company_id_from_cvm(cvm_code: str) -> str:
    digits = re.sub(r"\D", "", cvm_code)
    return f"cvm-{int(digits):06d}" if digits else "cvm-000000"


def filing_id_from_parts(
    filing_type: str,
    cvm_code: str,
    reference_date: date,
    version: int,
    id_doc: str | None,
) -> str:
    key = f"{filing_type}|{cvm_code}|{reference_date.isoformat()}|{version}|{id_doc or ''}"
    return hashlib.sha256(key.encode("utf-8")).hexdigest()[:32]


def scale_factor(scale: str | None) -> float:
    if not scale:
        return 1.0
    key = str(scale).strip().upper()
    if key not in SCALE_FACTORS:
        # unknown scale: do not invent; leave factor 1 and let validation warn
        return 1.0
    return SCALE_FACTORS[key]


def parse_companies_csv(path: Path, *, source_file: str, ingested_at: datetime) -> pa.Table:
    raw = Path(path).read_bytes()
    df = _read_csv_bytes(raw)
    cols = {c.upper(): c for c in df.columns}

    def col(*names: str) -> pd.Series:
        for n in names:
            if n in cols:
                return df[cols[n]]
        return pd.Series([None] * len(df))

    cvm = col("CD_CVM").map(_norm_cvm)
    cnpj = col("CNPJ_CIA").map(_norm_cnpj)
    out = pd.DataFrame(
        {
            "company_id": cvm.map(company_id_from_cvm),
            "cvm_code": cvm,
            "cnpj": cnpj,
            "legal_name": col("DENOM_SOCIAL").astype(str).str.strip(),
            "trade_name": col("DENOM_COMERC").astype(str).str.strip(),
            "status": col("SIT").astype(str).str.strip(),
            "registration_date": col("DT_REG").map(_parse_date),
            "cancellation_date": col("DT_CANCEL").map(_parse_date),
            "sector_activity": col("SETOR_ATIV").astype(str).str.strip(),
            "source": "cvm-cad",
            "source_file": source_file,
            "ingested_at": ingested_at.replace(tzinfo=None),
        }
    )
    # drop empty cvm
    out = out[out["cvm_code"].astype(str).str.len() > 0]
    return pa.Table.from_pandas(out, preserve_index=False)


def parse_filings_and_lines(
    zip_path: Path,
    *,
    filing_type: str,  # DFP | ITR
    source_file: str,
    ingested_at: datetime,
) -> tuple[pa.Table, pa.Table]:
    """
    Parse a DFP/ITR yearly ZIP into (financial_filings, financial_statement_lines).

    Preserves all VERSAO; joins DT_RECEB from meta CSV as available_at.
    """
    filing_type = filing_type.upper()
    prefix = filing_type.lower()
    year_guess = None
    m = re.search(r"(20\d{2})", Path(zip_path).name)
    if m:
        year_guess = int(m.group(1))

    with zipfile.ZipFile(zip_path) as zf:
        names = zf.namelist()
        meta_name = None
        for n in names:
            base = Path(n).name
            if re.fullmatch(rf"{prefix}_cia_aberta_{year_guess}\.csv", base, re.I) if year_guess else False:
                meta_name = n
                break
        if meta_name is None:
            # fallback: shortest matching meta
            candidates = [
                n
                for n in names
                if re.fullmatch(rf"{prefix}_cia_aberta_\d{{4}}\.csv", Path(n).name, re.I)
            ]
            meta_name = candidates[0] if candidates else None

        filings_df = _build_filings(
            zf.read(meta_name) if meta_name else b"",
            filing_type=filing_type,
            source_file=source_file,
            ingested_at=ingested_at,
        )

        # index for join
        if not filings_df.empty:
            filing_lookup = {
                (r.cnpj, r.cvm_code, r.reference_date, r.version): r
                for r in filings_df.itertuples(index=False)
            }
        else:
            filing_lookup = {}

        line_frames: list[pd.DataFrame] = []
        for n in names:
            base = Path(n).name
            mstmt = _STMT_RE.match(base)
            if not mstmt:
                continue
            stmt_type = mstmt.group(2).upper()
            scope = "consolidated" if mstmt.group(3).lower() == "con" else "individual"
            raw = zf.read(n)
            if not raw.strip():
                continue
            df = _read_csv_bytes(raw)
            if df.empty:
                continue
            line_frames.append(
                _lines_from_statement_df(
                    df,
                    filing_type=filing_type,
                    statement_type=stmt_type,
                    scope=scope,
                    source_file=source_file,
                    ingested_at=ingested_at,
                    filing_lookup=filing_lookup,
                )
            )

    lines_df = (
        pd.concat(line_frames, ignore_index=True) if line_frames else _empty_lines_df()
    )
    if filings_df.empty and not lines_df.empty:
        # synthesize filings from lines keys
        filings_df = (
            lines_df[
                [
                    "filing_id",
                    "company_id",
                    "cvm_code",
                    "filing_type",
                    "reference_date",
                    "period_start",
                    "period_end",
                    "version",
                    "available_at",
                    "source",
                    "source_file",
                    "ingested_at",
                ]
            ]
            .drop_duplicates(subset=["filing_id"])
            .copy()
        )
        filings_df["cnpj"] = None
        filings_df["id_doc"] = None
        filings_df["legal_name"] = None

    return (
        pa.Table.from_pandas(filings_df, preserve_index=False),
        pa.Table.from_pandas(lines_df, preserve_index=False),
    )


def _build_filings(
    raw: bytes,
    *,
    filing_type: str,
    source_file: str,
    ingested_at: datetime,
) -> pd.DataFrame:
    if not raw or not raw.strip():
        return _empty_filings_df()
    df = _read_csv_bytes(raw)
    cols = {c.upper(): c for c in df.columns}

    def col(name: str) -> pd.Series:
        return df[cols[name]] if name in cols else pd.Series([None] * len(df))

    cvm = col("CD_CVM").map(_norm_cvm)
    cnpj = col("CNPJ_CIA").map(_norm_cnpj)
    ref = col("DT_REFER").map(_parse_date)
    vers = pd.to_numeric(col("VERSAO"), errors="coerce").fillna(1).astype(int)
    avail = col("DT_RECEB").map(_parse_date)
    id_doc = col("ID_DOC").astype(str).str.strip()
    denom = col("DENOM_CIA").astype(str).str.strip()

    rows = []
    for i in range(len(df)):
        rd = ref.iloc[i]
        if rd is None:
            continue
        v = int(vers.iloc[i])
        cv = str(cvm.iloc[i])
        idd = str(id_doc.iloc[i]) if id_doc.iloc[i] not in {None, "", "nan"} else None
        fid = filing_id_from_parts(filing_type, cv, rd, v, idd)
        rows.append(
            {
                "filing_id": fid,
                "company_id": company_id_from_cvm(cv),
                "cvm_code": cv,
                "cnpj": cnpj.iloc[i],
                "legal_name": denom.iloc[i],
                "filing_type": filing_type,
                "reference_date": rd,
                "period_start": None,
                "period_end": rd,
                "version": v,
                "available_at": avail.iloc[i],
                "id_doc": idd,
                "source": f"cvm-{filing_type.lower()}",
                "source_file": source_file,
                "ingested_at": ingested_at.replace(tzinfo=None),
            }
        )
    return pd.DataFrame(rows) if rows else _empty_filings_df()


def _lines_from_statement_df(
    df: pd.DataFrame,
    *,
    filing_type: str,
    statement_type: str,
    scope: str,
    source_file: str,
    ingested_at: datetime,
    filing_lookup: dict,
) -> pd.DataFrame:
    cols = {c.upper(): c for c in df.columns}

    def col(name: str) -> pd.Series:
        return df[cols[name]] if name in cols else pd.Series([None] * len(df))

    cvm = col("CD_CVM").map(_norm_cvm)
    cnpj = col("CNPJ_CIA").map(_norm_cnpj)
    ref = col("DT_REFER").map(_parse_date)
    vers = pd.to_numeric(col("VERSAO"), errors="coerce").fillna(1).astype(int)
    p_ini = col("DT_INI_EXERC").map(_parse_date) if "DT_INI_EXERC" in cols else pd.Series([None] * len(df))
    p_fim = col("DT_FIM_EXERC").map(_parse_date)
    scale = col("ESCALA_MOEDA").astype(str).str.strip().str.upper()
    moeda = col("MOEDA").astype(str).str.strip().str.upper()
    ordem = col("ORDEM_EXERC").astype(str).str.strip().str.upper()
    cd = col("CD_CONTA").astype(str).str.strip()
    ds = col("DS_CONTA").astype(str).str.strip()
    vl = pd.to_numeric(col("VL_CONTA").astype(str).str.replace(",", ".", regex=False), errors="coerce")

    rows = []
    for i in range(len(df)):
        rd = ref.iloc[i]
        if rd is None:
            continue
        v = int(vers.iloc[i])
        cv = str(cvm.iloc[i])
        cn = str(cnpj.iloc[i])
        key = (cn, cv, rd, v)
        meta = filing_lookup.get(key)
        # also try without leading zeros mismatches
        if meta is None:
            for k, m in filing_lookup.items():
                if k[1] == cv and k[2] == rd and k[3] == v:
                    meta = m
                    break
        fid = meta.filing_id if meta is not None else filing_id_from_parts(filing_type, cv, rd, v, None)
        avail = meta.available_at if meta is not None else None
        company_id = meta.company_id if meta is not None else company_id_from_cvm(cv)
        sc = str(scale.iloc[i] or "")
        factor = scale_factor(sc)
        original = None if pd.isna(vl.iloc[i]) else float(vl.iloc[i])
        value = None if original is None else original * factor
        pe = p_fim.iloc[i] or rd
        ps = p_ini.iloc[i]
        rows.append(
            {
                "filing_id": fid,
                "company_id": company_id,
                "cvm_code": cv,
                "cnpj": cn,
                "filing_type": filing_type,
                "statement_type": statement_type,
                "scope": scope,
                "account_code": cd.iloc[i],
                "account_name": ds.iloc[i],
                "period_start": ps,
                "period_end": pe,
                "reference_date": rd,
                "available_at": avail,
                "version": v,
                "order_exercise": ordem.iloc[i],
                "original_value": original,
                "original_scale": sc or None,
                "scale_factor": factor,
                "value": value,
                "currency": moeda.iloc[i] or None,
                "source": f"cvm-{filing_type.lower()}",
                "source_file": source_file,
                "ingested_at": ingested_at.replace(tzinfo=None),
            }
        )
    return pd.DataFrame(rows) if rows else _empty_lines_df()


def _empty_filings_df() -> pd.DataFrame:
    return pd.DataFrame(
        columns=[
            "filing_id",
            "company_id",
            "cvm_code",
            "cnpj",
            "legal_name",
            "filing_type",
            "reference_date",
            "period_start",
            "period_end",
            "version",
            "available_at",
            "id_doc",
            "source",
            "source_file",
            "ingested_at",
        ]
    )


def _empty_lines_df() -> pd.DataFrame:
    return pd.DataFrame(
        columns=[
            "filing_id",
            "company_id",
            "cvm_code",
            "cnpj",
            "filing_type",
            "statement_type",
            "scope",
            "account_code",
            "account_name",
            "period_start",
            "period_end",
            "reference_date",
            "available_at",
            "version",
            "order_exercise",
            "original_value",
            "original_scale",
            "scale_factor",
            "value",
            "currency",
            "source",
            "source_file",
            "ingested_at",
        ]
    )
