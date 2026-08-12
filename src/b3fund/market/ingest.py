"""Orchestrate market historical ingest: discover → Brasa → normalize → canonical."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime

import pyarrow as pa
import pyarrow.compute as pc
from rich.console import Console
from rich.progress import Progress, SpinnerColumn, TextColumn, TimeElapsedColumn

from b3fund.config import Settings, ensure_runtime_dirs, load_settings
from b3fund.market.discovery import CotahistFile, discover_yearly_cotahist, sha256_file
from b3fund.market.normalize import normalize_brasa_table
from b3fund.market.validation import ValidationResult, validate_market_table
from b3fund.providers.brasa_provider import BrasaMarketDataProvider
from b3fund.storage.writer import (
    canonical_glob,
    get_metadata_for_year,
    upsert_metadata,
    write_year_partition,
)

console = Console()


@dataclass
class YearIngestResult:
    year: int
    source_file: str
    status: str  # skipped | processed | failed
    sha256: str
    row_count: int = 0
    message: str = ""
    validation: ValidationResult | None = None


@dataclass
class IngestReport:
    results: list[YearIngestResult] = field(default_factory=list)
    provider_version: str = ""

    @property
    def processed(self) -> int:
        return sum(1 for r in self.results if r.status == "processed")

    @property
    def skipped(self) -> int:
        return sum(1 for r in self.results if r.status == "skipped")

    @property
    def failed(self) -> int:
        return sum(1 for r in self.results if r.status == "failed")


def ingest_market(
    settings: Settings | None = None,
    *,
    force: bool = False,
    years: list[int] | None = None,
    progress: bool = True,
    log: Callable[[str], None] | None = None,
) -> IngestReport:
    """
    Full historical backfill (idempotent).

    For each COTAHIST_A*.ZIP:
      - compute SHA256
      - skip if metadata has same year+sha256 and status=ok (unless force)
      - Brasa import+process
      - normalize → write year partition
      - validate
      - write metadata
    """
    settings = settings or load_settings()
    ensure_runtime_dirs(settings)
    _log = log or (lambda m: console.print(m))

    provider = BrasaMarketDataProvider(
        settings.brasa_data,
        template_yearly=settings.template_yearly,
        package_name=settings.provider_package,
        expected_version=settings.provider_version,
    )
    pinfo = provider.info()
    report = IngestReport(provider_version=pinfo.version)

    files = discover_yearly_cotahist(settings.raw_cotahist)
    if years is not None:
        year_set = set(years)
        files = [f for f in files if f.year in year_set]

    if not files:
        _log(f"[yellow]No COTAHIST_A*.ZIP found under {settings.raw_cotahist}[/yellow]")
        return report

    _log(
        f"[bold]B3Fund market ingest[/bold] — {len(files)} file(s) "
        f"({files[0].year}–{files[-1].year}) via {pinfo.package} {pinfo.version}"
    )

    def process_one(cf: CotahistFile) -> YearIngestResult:
        digest = sha256_file(cf.path)
        existing = get_metadata_for_year(settings.duckdb_path, cf.year)
        if (
            not force
            and existing
            and existing.get("status") == "ok"
            and str(existing.get("sha256", "")).upper() == digest.upper()
            and int(existing.get("file_size", -1)) == cf.file_size
        ):
            return YearIngestResult(
                year=cf.year,
                source_file=cf.name,
                status="skipped",
                sha256=digest,
                row_count=int(existing.get("row_count") or 0),
                message="unchanged sha256",
            )

        try:
            provider.ingest_year(cf.year, cf.path, force=force or bool(existing))
            brasa_table = provider.read_year_table(cf.year)
            now = datetime.now(UTC)
            canonical = normalize_brasa_table(
                brasa_table,
                source_file=cf.name,
                year=cf.year,
                ingested_at=now,
            )
            v = validate_market_table(canonical)
            if not v.ok:
                notes = "; ".join(v.errors)
                upsert_metadata(
                    settings.duckdb_path,
                    source_file=cf.name,
                    year=cf.year,
                    sha256=digest,
                    file_size=cf.file_size,
                    processed_at=now.replace(tzinfo=None),
                    provider=pinfo.package,
                    provider_version=pinfo.version,
                    status="failed",
                    row_count=canonical.num_rows,
                    first_date=None,
                    last_date=None,
                    notes=notes,
                    canonical_glob=canonical_glob(settings.canonical_market),
                )
                return YearIngestResult(
                    year=cf.year,
                    source_file=cf.name,
                    status="failed",
                    sha256=digest,
                    row_count=canonical.num_rows,
                    message=notes,
                    validation=v,
                )

            write_year_partition(settings.canonical_market, cf.year, canonical)
            first_d, last_d = _date_bounds(canonical)
            notes = "; ".join(v.warnings) if v.warnings else ""
            upsert_metadata(
                settings.duckdb_path,
                source_file=cf.name,
                year=cf.year,
                sha256=digest,
                file_size=cf.file_size,
                processed_at=now.replace(tzinfo=None),
                provider=pinfo.package,
                provider_version=pinfo.version,
                status="ok",
                row_count=canonical.num_rows,
                first_date=first_d,
                last_date=last_d,
                notes=notes,
                canonical_glob=canonical_glob(settings.canonical_market),
            )
            return YearIngestResult(
                year=cf.year,
                source_file=cf.name,
                status="processed",
                sha256=digest,
                row_count=canonical.num_rows,
                message=notes or "ok",
                validation=v,
            )
        except Exception as exc:  # noqa: BLE001 — surface per-year failure
            return YearIngestResult(
                year=cf.year,
                source_file=cf.name,
                status="failed",
                sha256=digest,
                message=str(exc),
            )

    if progress:
        with Progress(
            SpinnerColumn(),
            TextColumn("[progress.description]{task.description}"),
            TimeElapsedColumn(),
            console=console,
        ) as prog:
            task = prog.add_task("ingest", total=len(files))
            for cf in files:
                prog.update(task, description=f"year {cf.year} ({cf.name})")
                result = process_one(cf)
                report.results.append(result)
                icon = {"skipped": "·", "processed": "✓", "failed": "✗"}.get(result.status, "?")
                _log(
                    f"  {icon} {cf.year}: {result.status} "
                    f"rows={result.row_count} {result.message}"
                )
                prog.advance(task)
    else:
        for cf in files:
            result = process_one(cf)
            report.results.append(result)
            _log(f"  {cf.year}: {result.status} rows={result.row_count} {result.message}")

    # Final view refresh even if all skipped
    from b3fund.storage.connection import connect, refresh_market_view

    if any(
        (settings.canonical_market / f"year={r.year}").exists()
        for r in report.results
        if r.status in {"processed", "skipped"}
    ) or any(settings.canonical_market.glob("year=*")):
        con = connect(settings.duckdb_path, read_only=False)
        try:
            refresh_market_view(con, canonical_glob(settings.canonical_market))
        finally:
            con.close()

    _log(
        f"[bold green]Done[/bold green]: "
        f"processed={report.processed} skipped={report.skipped} failed={report.failed}"
    )
    return report


def _date_bounds(table: object) -> tuple[date | None, date | None]:
    if not isinstance(table, pa.Table):
        return None, None
    if table.num_rows == 0 or "trade_date" not in table.column_names:
        return None, None
    col = table.column("trade_date")
    mn = pc.min(col).as_py()
    mx = pc.max(col).as_py()
    if mn is not None and not isinstance(mn, date):
        mn = None
    if mx is not None and not isinstance(mx, date):
        mx = None
    return mn, mx
