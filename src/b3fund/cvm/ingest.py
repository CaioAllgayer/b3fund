"""Orchestrate CVM companies + DFP/ITR download and canonical publish."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime

from rich.console import Console

from b3fund.config import Settings, ensure_runtime_dirs, load_settings
from b3fund.providers.cvm.client import CvmOpenDataClient, RemoteArtifact
from b3fund.providers.cvm.parse import parse_companies_csv, parse_filings_and_lines
from b3fund.storage.cvm_writer import (
    get_cvm_ingestion_metadata,
    refresh_cvm_views,
    upsert_cvm_ingestion_metadata,
    write_companies_table,
    write_filings_partition,
    write_lines_partition,
)

console = Console()


@dataclass
class CvmArtifactResult:
    key: str
    kind: str
    year: int | None
    status: str  # processed | skipped | failed
    sha256: str = ""
    filings: int = 0
    lines: int = 0
    message: str = ""


@dataclass
class CvmIngestReport:
    results: list[CvmArtifactResult] = field(default_factory=list)

    @property
    def processed(self) -> int:
        return sum(1 for r in self.results if r.status == "processed")

    @property
    def skipped(self) -> int:
        return sum(1 for r in self.results if r.status == "skipped")

    @property
    def failed(self) -> int:
        return sum(1 for r in self.results if r.status == "failed")


def ingest_cvm(
    settings: Settings | None = None,
    *,
    years: list[int] | None = None,
    kinds: list[str] | None = None,
    force: bool = False,
    log: Callable[[str], None] | None = None,
) -> CvmIngestReport:
    """
    Download official CVM open-data artifacts and publish canonical tables.

    kinds: subset of companies, dfp, itr (default: all)
    years: optional filter for DFP/ITR packages
    """
    settings = settings or load_settings()
    ensure_runtime_dirs(settings)
    _log = log or (lambda m: console.print(m))
    report = CvmIngestReport()
    raw_root = settings.raw_cvm
    canon = settings.canonical_cvm
    client = CvmOpenDataClient(raw_root)
    want = set(k.lower() for k in (kinds or ["companies", "dfp", "itr"]))

    _log("[bold]B3Fund CVM ingest[/bold]")

    # --- companies ---
    if "companies" in want:
        art = client.companies_artifact()
        report.results.append(
            _ingest_companies(settings, client, art, force=force, log=_log)
        )

    # --- DFP / ITR yearly packages ---
    for kind in ("dfp", "itr"):
        if kind not in want:
            continue
        artifacts = client.list_dfp_years() if kind == "dfp" else client.list_itr_years()
        if years is not None:
            yset = set(years)
            artifacts = [a for a in artifacts if a.year in yset]
        _log(f"{kind.upper()}: {len(artifacts)} package(s)")
        for art in artifacts:
            report.results.append(
                _ingest_statement_package(
                    settings,
                    client,
                    art,
                    force=force,
                    log=_log,
                )
            )

    refresh_cvm_views(settings.duckdb_path, canon)
    _log(
        f"[bold green]Done[/bold green]: processed={report.processed} "
        f"skipped={report.skipped} failed={report.failed}"
    )
    return report


def _ingest_companies(
    settings: Settings,
    client: CvmOpenDataClient,
    art: RemoteArtifact,
    *,
    force: bool,
    log: Callable[[str], None],
) -> CvmArtifactResult:
    key = "companies:cad_cia_aberta.csv"
    try:
        dl = client.download(art, force=force)
        meta = get_cvm_ingestion_metadata(settings.duckdb_path, key)
        if (
            not force
            and not dl.changed
            and meta
            and meta.get("status") == "ok"
            and str(meta.get("sha256", "")).upper() == dl.sha256
        ):
            log(f"  · companies: skipped unchanged {dl.sha256[:8]}")
            return CvmArtifactResult(
                key=key,
                kind="companies",
                year=None,
                status="skipped",
                sha256=dl.sha256,
                message="unchanged",
            )

        now = datetime.now(UTC).replace(tzinfo=None)
        table = parse_companies_csv(dl.path, source_file=art.filename, ingested_at=now)
        write_companies_table(settings.canonical_cvm, table)
        upsert_cvm_ingestion_metadata(
            settings.duckdb_path,
            artifact_key=key,
            kind="companies",
            year=None,
            filename=art.filename,
            sha256=dl.sha256,
            file_size=dl.file_size,
            status="ok",
            processed_at=now,
            row_count_filings=table.num_rows,
            row_count_lines=0,
            notes="companies registry",
        )
        log(f"  ✓ companies: {table.num_rows:,} rows sha={dl.sha256[:8]}")
        return CvmArtifactResult(
            key=key,
            kind="companies",
            year=None,
            status="processed",
            sha256=dl.sha256,
            filings=table.num_rows,
        )
    except Exception as exc:  # noqa: BLE001
        log(f"  ✗ companies: failed {exc}")
        return CvmArtifactResult(
            key=key, kind="companies", year=None, status="failed", message=str(exc)
        )


def _ingest_statement_package(
    settings: Settings,
    client: CvmOpenDataClient,
    art: RemoteArtifact,
    *,
    force: bool,
    log: Callable[[str], None],
) -> CvmArtifactResult:
    key = f"{art.kind}:{art.filename}"
    try:
        dl = client.download(art, force=force)
        meta = get_cvm_ingestion_metadata(settings.duckdb_path, key)
        if (
            not force
            and not dl.changed
            and meta
            and meta.get("status") == "ok"
            and str(meta.get("sha256", "")).upper() == dl.sha256
        ):
            log(f"  · {art.kind} {art.year}: skipped unchanged")
            return CvmArtifactResult(
                key=key,
                kind=art.kind,
                year=art.year,
                status="skipped",
                sha256=dl.sha256,
                filings=int(meta.get("row_count_filings") or 0),
                lines=int(meta.get("row_count_lines") or 0),
                message="unchanged",
            )

        now = datetime.now(UTC).replace(tzinfo=None)
        filing_type = art.kind.upper()
        filings, lines = parse_filings_and_lines(
            dl.path,
            filing_type=filing_type,
            source_file=art.filename,
            ingested_at=now,
        )
        year = art.year or 0
        write_filings_partition(
            settings.canonical_cvm, filing_type=filing_type, year=year, table=filings
        )
        write_lines_partition(
            settings.canonical_cvm, filing_type=filing_type, year=year, table=lines
        )
        upsert_cvm_ingestion_metadata(
            settings.duckdb_path,
            artifact_key=key,
            kind=art.kind,
            year=art.year,
            filename=art.filename,
            sha256=dl.sha256,
            file_size=dl.file_size,
            status="ok",
            processed_at=now,
            row_count_filings=filings.num_rows,
            row_count_lines=lines.num_rows,
            notes="reprocessed" if dl.changed and meta else "ok",
        )
        log(
            f"  ✓ {art.kind} {art.year}: filings={filings.num_rows:,} "
            f"lines={lines.num_rows:,} sha={dl.sha256[:8]}"
        )
        return CvmArtifactResult(
            key=key,
            kind=art.kind,
            year=art.year,
            status="processed",
            sha256=dl.sha256,
            filings=filings.num_rows,
            lines=lines.num_rows,
        )
    except Exception as exc:  # noqa: BLE001
        log(f"  ✗ {art.kind} {art.year}: failed {exc}")
        return CvmArtifactResult(
            key=key,
            kind=art.kind,
            year=art.year,
            status="failed",
            message=str(exc),
        )
