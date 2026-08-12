"""Join official B3 share counts (codeCVM) onto CVM capital to recover scale.

Also persist cash dividends / JCP from the same official supplement.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime

import pandas as pd
import pyarrow as pa

from b3fund.config import Settings
from b3fund.providers.b3.listed import B3ListedClient, parse_br_date, parse_br_number
from b3fund.providers.cvm.parse import company_id_from_cvm
from b3fund.storage.connection import connect
from b3fund.storage.identity_writer import write_identity_table

SCALE_TOLERANCE = 0.06  # ±6% vs B3 current total


def infer_scale(cvm_total: float | None, b3_total: float | None) -> tuple[float | None, str]:
    """Discrete scales used by CVM (UNIDADE / MIL / MILHÃO). Null if not unique."""
    if not cvm_total or cvm_total <= 0 or not b3_total or b3_total <= 0:
        return None, "missing_totals"
    ratio = b3_total / cvm_total
    for factor, name in ((1.0, "units"), (1_000.0, "thousands"), (1_000_000.0, "millions")):
        if abs(ratio - factor) / factor <= SCALE_TOLERANCE:
            return factor, f"matched_{name}"
    return None, "unmatched"


def enrich_identity_from_b3(
    settings: Settings,
    *,
    force: bool = False,
    log: Callable[[str], None] | None = None,
) -> tuple[int, int]:
    _log = log or (lambda m: None)
    raw_dir = settings.raw_cotahist.parent / "listed"
    client = B3ListedClient(raw_dir)
    issuers = client.fetch_initial_companies(force=force)
    by_cvm = {i.cvm_code: i for i in issuers}
    _log(f"B3 listed companies: {len(issuers):,}")

    listings = _read_listings(settings)
    if listings.empty:
        return 0, 0
    mapped = listings[listings["mapping_status"] == "mapped"].copy()
    cvms = sorted({str(c).lstrip("0") or "0" for c in mapped["cvm_code"].tolist()})

    now = datetime.now(UTC).replace(tzinfo=None)
    scale_rows: list[dict[str, object]] = []
    event_rows: list[dict[str, object]] = []
    fetched = 0
    for cvm in cvms:
        issuer = by_cvm.get(cvm)
        if issuer is None or not issuer.issuing_company:
            scale_rows.append(
                _scale_row(cvm, None, None, None, None, None, "no_b3_issuer", now)
            )
            continue
        try:
            sup = client.fetch_supplement(issuer.issuing_company, force=force) or {}
            fetched += 1
        except Exception as exc:  # noqa: BLE001
            _log(f"  · B3 supplement {issuer.issuing_company}: {exc}")
            scale_rows.append(
                _scale_row(cvm, issuer.issuing_company, None, None, None, None, "supplement_failed", now)
            )
            continue
        b3_on = parse_br_number(sup.get("numberCommonShares"))
        b3_pn = parse_br_number(sup.get("numberPreferredShares"))
        b3_tot = parse_br_number(sup.get("totalNumberShares"))
        if b3_tot is None:
            b3_tot = (b3_on or 0.0) + (b3_pn or 0.0) or None
        cvm_tot = _latest_cvm_total(settings, company_id_from_cvm(cvm))
        factor, status = infer_scale(cvm_tot, b3_tot)
        scale_rows.append(
            _scale_row(
                cvm,
                issuer.issuing_company,
                cvm_tot,
                b3_on,
                b3_pn,
                b3_tot,
                status,
                now,
                factor,
            )
        )
        event_rows.extend(
            _events_from_supplement(
                cvm,
                issuer.issuing_company,
                sup.get("cashDividends") or [],
                now,
            )
        )

    write_identity_table(
        settings.canonical_identity,
        "share_scale",
        pa.Table.from_pandas(pd.DataFrame(scale_rows), preserve_index=False),
    )
    write_identity_table(
        settings.canonical_identity,
        "proventos",
        pa.Table.from_pandas(
            pd.DataFrame(event_rows)
            if event_rows
            else pd.DataFrame(
                columns=[
                    "company_id",
                    "cvm_code",
                    "issuing_company",
                    "isin",
                    "event_type",
                    "label",
                    "rate_per_share",
                    "approved_on",
                    "ex_date",
                    "payment_date",
                    "related_to",
                    "source",
                    "ingested_at",
                ]
            ),
            preserve_index=False,
        ),
    )
    matched = sum(1 for r in scale_rows if r.get("scale_factor") is not None)
    _log(f"B3 scale: issuers_fetched={fetched} scale_matched={matched} events={len(event_rows)}")
    return matched, len(event_rows)


def _scale_row(
    cvm: str,
    issuing: str | None,
    cvm_tot: float | None,
    b3_on: float | None,
    b3_pn: float | None,
    b3_tot: float | None,
    status: str,
    now: datetime,
    factor: float | None = None,
) -> dict[str, object]:
    return {
        "company_id": company_id_from_cvm(cvm),
        "cvm_code": cvm,
        "issuing_company": issuing,
        "cvm_total_shares": cvm_tot,
        "b3_ordinary_shares": b3_on,
        "b3_preferred_shares": b3_pn,
        "b3_total_shares": b3_tot,
        "scale_factor": factor,
        "scale_status": status,
        "source": "b3-listed-supplement+cvm-capital",
        "ingested_at": now,
    }


def _events_from_supplement(
    cvm: str, issuing: str, events: object, now: datetime
) -> list[dict[str, object]]:
    if not isinstance(events, list):
        return []
    rows: list[dict[str, object]] = []
    for ev in events:
        if not isinstance(ev, dict):
            continue
        label = str(ev.get("label") or "").strip().upper()
        etype = "jcp" if "JRS" in label or "JCP" in label else "dividend"
        rate = parse_br_number(ev.get("rate"))
        if rate is None:
            continue
        rows.append(
            {
                "company_id": company_id_from_cvm(cvm),
                "cvm_code": cvm,
                "issuing_company": issuing,
                "isin": str(ev.get("isinCode") or ev.get("assetIssued") or "") or None,
                "event_type": etype,
                "label": label or None,
                "rate_per_share": rate,
                "approved_on": parse_br_date(ev.get("approvedOn")),
                "ex_date": parse_br_date(ev.get("lastDatePrior")),
                "payment_date": parse_br_date(ev.get("paymentDate")),
                "related_to": ev.get("relatedTo"),
                "source": "b3-listed-supplement",
                "ingested_at": now,
            }
        )
    return rows


def _latest_cvm_total(settings: Settings, company_id: str) -> float | None:
    try:
        con = connect(settings.duckdb_path, read_only=True)
        try:
            names = {r[0] for r in con.execute("SHOW TABLES").fetchall()}
            if "share_capital" not in names:
                return None
            row = con.execute(
                """
                SELECT COALESCE(total_issued, total_outstanding)
                FROM share_capital
                WHERE company_id = ? AND available_at IS NOT NULL
                ORDER BY available_at DESC, version DESC
                LIMIT 1
                """,
                [company_id],
            ).fetchone()
            if not row or row[0] is None:
                return None
            return float(row[0])
        finally:
            con.close()
    except Exception:  # noqa: BLE001
        return None


def _read_listings(settings: Settings) -> pd.DataFrame:
    path = settings.canonical_identity / "listings" / "part-0.parquet"
    if path.is_file():
        return pd.read_parquet(path)
    return pd.DataFrame()


def load_share_scale(settings: Settings, company_id: str) -> dict[str, object] | None:
    path = settings.canonical_identity / "share_scale" / "part-0.parquet"
    if not path.is_file():
        return None
    df = pd.read_parquet(path)
    hit = df[df["company_id"] == company_id]
    if hit.empty:
        return None
    out = {str(k): v for k, v in hit.iloc[0].to_dict().items()}
    sf = out.get("scale_factor")
    if sf is not None and pd.isna(sf):
        out["scale_factor"] = None
    return out
