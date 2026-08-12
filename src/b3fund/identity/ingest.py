"""Ingest CVM FCA + build identity; extract share capital from existing DFP/ITR ZIPs."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime

import pandas as pd
from rich.console import Console

from b3fund.capital.attach import attach_available_at
from b3fund.config import Settings, ensure_runtime_dirs, load_settings
from b3fund.identity.build import (
    attach_isin_from_market,
    collapse_listings,
    dedup_companies,
    tables_from_frames,
)
from b3fund.providers.cvm.client import CvmOpenDataClient
from b3fund.providers.cvm.parse_capital import parse_share_capital_from_zip
from b3fund.providers.cvm.parse_fca import parse_fca_zip
from b3fund.storage.connection import connect
from b3fund.storage.cvm_writer import (
    get_cvm_ingestion_metadata,
    upsert_cvm_ingestion_metadata,
)
from b3fund.storage.identity_writer import (
    refresh_identity_views,
    write_capital_partition,
    write_identity_table,
)

console = Console()


def _is_not_found(exc: Exception) -> bool:
    text = str(exc).lower()
    return "404" in text or "not found" in text


@dataclass
class IdentityIngestReport:
    fca_processed: int = 0
    fca_skipped: int = 0
    fca_failed: int = 0
    companies: int = 0
    listings_mapped: int = 0
    listings_conflict: int = 0
    issues: int = 0
    capital_rows: int = 0
    messages: list[str] = field(default_factory=list)


def ingest_identity(
    settings: Settings | None = None,
    *,
    force: bool = False,
    years: list[int] | None = None,
    log: Callable[[str], None] | None = None,
) -> IdentityIngestReport:
    settings = settings or load_settings()
    ensure_runtime_dirs(settings)
    _log = log or (lambda m: console.print(m))
    report = IdentityIngestReport()
    client = CvmOpenDataClient(settings.raw_cvm)
    now = datetime.now(UTC).replace(tzinfo=None)

    artifacts = client.list_fca_years()
    if years is not None:
        yset = set(years)
        artifacts = [a for a in artifacts if a.year in yset]
    _log(f"FCA: {len(artifacts)} package(s) to refresh")

    for art in artifacts:
        key = f"fca:{art.filename}"
        try:
            try:
                dl = client.download(art, force=force)
            except Exception as exc:  # noqa: BLE001
                if _is_not_found(exc):
                    _log(f"  · fca {art.year}: not published (404)")
                    continue
                raise
            meta = get_cvm_ingestion_metadata(settings.duckdb_path, key)
            if (
                not force
                and not dl.changed
                and meta
                and meta.get("status") == "ok"
                and str(meta.get("sha256", "")).upper() == dl.sha256
            ):
                report.fca_skipped += 1
                _log(f"  · fca {art.year}: unchanged")
                continue
            upsert_cvm_ingestion_metadata(
                settings.duckdb_path,
                artifact_key=key,
                kind="fca",
                year=art.year,
                filename=art.filename,
                sha256=dl.sha256,
                file_size=dl.file_size,
                status="ok",
                processed_at=now,
                row_count_filings=0,
                row_count_lines=0,
                notes="fca listings",
            )
            report.fca_processed += 1
            _log(f"  ✓ fca {art.year}: downloaded {dl.file_size:,} bytes")
        except Exception as exc:  # noqa: BLE001
            report.fca_failed += 1
            report.messages.append(f"fca {art.year}: {exc}")
            _log(f"  ✗ fca {art.year}: {exc}")

    # Always rebuild listings from every local FCA zip (year filter is download-only).
    listing_frames: list[pd.DataFrame] = []
    for zpath in sorted((settings.raw_cvm / "fca").glob("fca_cia_aberta_*.zip")):
        table = parse_fca_zip(zpath, source_file=zpath.name, ingested_at=now)
        if table.num_rows:
            listing_frames.append(table.to_pandas())
        _log(f"  · parse {zpath.name}: {table.num_rows:,} rows")

    companies_raw = _read_cvm_companies(settings)
    companies, company_issues = dedup_companies(companies_raw, ingested_at=now)
    listings_raw = (
        pd.concat(listing_frames, ignore_index=True) if listing_frames else pd.DataFrame()
    )
    listings, listing_issues = collapse_listings(listings_raw, companies, ingested_at=now)
    listings = attach_isin_from_market(listings, _isin_by_ticker(settings))
    issues = pd.concat([company_issues, listing_issues], ignore_index=True)

    report.companies = len(companies)
    if not listings.empty:
        report.listings_mapped = int((listings["mapping_status"] == "mapped").sum())
        report.listings_conflict = int((listings["mapping_status"] == "conflict").sum())
    report.issues = len(issues)

    co_t, li_t, is_t = tables_from_frames(companies, listings, issues)
    write_identity_table(settings.canonical_identity, "companies", co_t)
    write_identity_table(settings.canonical_identity, "listings", li_t)
    write_identity_table(settings.canonical_identity, "issues", is_t)

    cap_n = _ingest_share_capital(settings, now, force=force, years=years, log=_log)
    report.capital_rows = cap_n

    refresh_identity_views(settings.duckdb_path, settings.canonical_identity, settings.canonical_cvm)
    try:
        from b3fund.identity.b3_enrich import enrich_identity_from_b3

        enrich_identity_from_b3(settings, force=force, log=_log)
    except Exception as exc:  # noqa: BLE001
        report.messages.append(f"b3 enrich: {exc}")
        _log(f"  · B3 enrich skipped: {exc}")

    refresh_identity_views(settings.duckdb_path, settings.canonical_identity, settings.canonical_cvm)
    _log(
        f"[bold green]Identity done[/bold green]: companies={report.companies:,} "
        f"mapped={report.listings_mapped:,} conflict={report.listings_conflict:,} "
        f"issues={report.issues:,} capital_rows={report.capital_rows:,}"
    )
    return report


def _read_cvm_companies(settings: Settings) -> pd.DataFrame:
    path = settings.canonical_cvm / "companies" / "part-0.parquet"
    if not path.is_file():
        return pd.DataFrame()
    return pd.read_parquet(path)


def _isin_by_ticker(settings: Settings) -> dict[str, str]:
    if not settings.duckdb_path.exists():
        return {}
    try:
        con = connect(settings.duckdb_path, read_only=True)
        try:
            names = {r[0] for r in con.execute("SHOW TABLES").fetchall()}
            if "market_daily" not in names:
                return {}
            df = con.execute(
                """
                SELECT symbol, isin, count(*) AS n
                FROM market_daily
                WHERE instrument_market = 10 AND isin IS NOT NULL AND trim(isin) <> ''
                GROUP BY 1, 2
                """
            ).df()
        finally:
            con.close()
    except Exception:  # noqa: BLE001
        return {}
    if df.empty:
        return {}
    df = df.sort_values("n", ascending=False).drop_duplicates("symbol")
    return {str(r.symbol): str(r.isin) for r in df.itertuples(index=False)}


def _ingest_share_capital(
    settings: Settings,
    now: datetime,
    *,
    force: bool,
    years: list[int] | None,
    log: Callable[[str], None],
) -> int:
    total = 0
    yset = set(years) if years is not None else None
    for kind, folder in (("DFP", settings.raw_cvm / "dfp"), ("ITR", settings.raw_cvm / "itr")):
        if not folder.is_dir():
            continue
        for zpath in sorted(folder.glob(f"{kind.lower()}_cia_aberta_*.zip")):
            year_s = zpath.stem.split("_")[-1]
            if not year_s.isdigit():
                continue
            year = int(year_s)
            if yset is not None and year not in yset:
                continue
            dest = (
                settings.canonical_cvm
                / "share_capital"
                / f"filing_type={kind}"
                / f"year={year}"
                / "part-0.parquet"
            )
            if dest.is_file() and not force:
                # still count
                try:
                    import pyarrow.parquet as pq

                    total += pq.read_table(dest).num_rows
                except Exception:  # noqa: BLE001
                    pass
                continue
            table = parse_share_capital_from_zip(
                zpath, filing_type=kind, source_file=zpath.name, ingested_at=now
            )
            table = attach_available_at(table, settings, filing_type=kind, year=year)
            write_capital_partition(
                settings.canonical_cvm, filing_type=kind, year=year, table=table
            )
            total += table.num_rows
            log(f"  ✓ capital {kind} {year}: {table.num_rows:,} rows")
    return total
