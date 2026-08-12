"""Incremental daily market update: extend canonical after last trade_date."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Protocol

from rich.console import Console

from b3fund.config import Settings, ensure_runtime_dirs, load_settings
from b3fund.market.calendar import SessionClass, classify_b3_day, iter_calendar_days
from b3fund.market.lock import UpdateLock, UpdateLockError
from b3fund.market.normalize import normalize_brasa_table
from b3fund.market.validation import ValidationResult, validate_market_table
from b3fund.providers.brasa_provider import BrasaMarketDataProvider, DailyFetchResult
from b3fund.storage.connection import connect, refresh_market_view
from b3fund.storage.writer import (
    canonical_glob,
    get_daily_metadata,
    max_canonical_trade_date,
    merge_day_into_year_partition,
    upsert_daily_metadata,
)

console = Console()

SOURCE_DAILY = "brasa-cotahist-daily"


class DailyProvider(Protocol):
    def info(self) -> object: ...
    def fetch_daily(self, trade_date: date, *, force: bool = False) -> DailyFetchResult: ...

    def try_cached_daily(self, trade_date: date) -> DailyFetchResult | None:
        """Optional: return local Brasa cache without HTTP, or None."""
        ...


@dataclass
class DayUpdateResult:
    trade_date: date
    # processed | no_session | not_available | failed | skipped | calendar_unknown | recovered
    status: str
    row_count: int = 0
    message: str = ""
    validation: ValidationResult | None = None


@dataclass
class UpdateReport:
    canonical_last_before: date | None
    from_date: date | None
    to_date: date
    results: list[DayUpdateResult] = field(default_factory=list)
    provider_version: str = ""
    lock_busy: bool = False

    @property
    def processed(self) -> int:
        return sum(1 for r in self.results if r.status in {"processed", "recovered"})

    @property
    def skipped(self) -> int:
        return sum(1 for r in self.results if r.status == "skipped")

    @property
    def no_session(self) -> int:
        return sum(1 for r in self.results if r.status == "no_session")

    @property
    def not_available(self) -> int:
        return sum(1 for r in self.results if r.status == "not_available")

    @property
    def calendar_unknown(self) -> int:
        return sum(1 for r in self.results if r.status == "calendar_unknown")

    @property
    def failed(self) -> int:
        return sum(1 for r in self.results if r.status == "failed")

    @property
    def new_rows(self) -> int:
        return sum(r.row_count for r in self.results if r.status in {"processed", "recovered"})

    @property
    def warnings(self) -> int:
        n = 0
        for r in self.results:
            if r.validation and r.validation.warnings:
                n += len(r.validation.warnings)
        return n


def update_market(
    settings: Settings | None = None,
    *,
    from_date: date | None = None,
    to_date: date | None = None,
    force: bool = False,
    provider: DailyProvider | None = None,
    log: Callable[[str], None] | None = None,
    use_lock: bool = True,
) -> UpdateReport:
    """
    Extend canonical market_daily with B3 COTAHIST daily files after last date.

    Overlap rule: only dates strictly greater than MAX(canonical.trade_date)
    (unless --from overrides the start). Yearly remains authoritative for dates
    already present; daily never rewrites earlier history.
    """
    settings = settings or load_settings()
    ensure_runtime_dirs(settings)
    _log = log or (lambda m: console.print(m))

    lock_path = settings.root / "data" / ".b3fund_market_update.lock"
    lock: UpdateLock | None = UpdateLock(lock_path) if use_lock else None

    try:
        if lock is not None:
            lock.acquire()
    except UpdateLockError as exc:
        _log(f"[red]{exc}[/red]")
        return UpdateReport(
            canonical_last_before=None,
            from_date=from_date,
            to_date=to_date or date.today(),
            lock_busy=True,
        )

    try:
        return _run_update(
            settings,
            from_date=from_date,
            to_date=to_date,
            force=force,
            provider=provider,
            log=_log,
        )
    finally:
        if lock is not None:
            lock.release()


def _run_update(
    settings: Settings,
    *,
    from_date: date | None,
    to_date: date | None,
    force: bool,
    provider: DailyProvider | None,
    log: Callable[[str], None],
) -> UpdateReport:
    if provider is None:
        provider = BrasaMarketDataProvider(
            settings.brasa_data,
            template_yearly=settings.template_yearly,
            template_daily=getattr(settings, "template_daily", "b3-cotahist-daily"),
            package_name=settings.provider_package,
            expected_version=settings.provider_version,
        )

    pinfo = provider.info()
    provider_version = getattr(pinfo, "version", "unknown")
    provider_package = getattr(pinfo, "package", settings.provider_package)

    last = max_canonical_trade_date(settings.duckdb_path, settings.canonical_market)
    end = to_date or date.today()

    if from_date is not None:
        start = from_date
    elif last is not None:
        start = last + timedelta(days=1)
    else:
        log("[yellow]Canonical is empty; run `b3fund market ingest` first.[/yellow]")
        return UpdateReport(
            canonical_last_before=None,
            from_date=None,
            to_date=end,
            provider_version=provider_version,
        )

    report = UpdateReport(
        canonical_last_before=last,
        from_date=start,
        to_date=end,
        provider_version=provider_version,
    )

    if start > end:
        log(
            f"[bold]B3Fund Market Update[/bold]\n"
            f"Canonical last date: {last}\n"
            f"Nothing to do (start {start} > end {end})."
        )
        return report

    candidates = iter_calendar_days(start, end)
    log("[bold]B3Fund Market Update[/bold]")
    log(f"Canonical last date: {last}")
    log(f"Window: {start} → {end} ({len(candidates)} calendar day(s))")
    log(f"Provider: {provider_package} {provider_version}")

    for d in candidates:
        result = _update_one_day(
            settings,
            provider=provider,
            trade_date=d,
            force=force,
            provider_package=provider_package,
            provider_version=provider_version,
        )
        report.results.append(result)
        icon = {
            "processed": "✓",
            "recovered": "↻",
            "skipped": "·",
            "no_session": "–",
            "not_available": "?",
            "calendar_unknown": "?",
            "failed": "✗",
        }.get(result.status, "?")
        log(
            f"  {icon} {d}: {result.status}"
            + (f" rows={result.row_count}" if result.row_count else "")
            + (f" {result.message}" if result.message else "")
        )

    # refresh duckdb view once at end
    if any(settings.canonical_market.glob("year=*")):
        con = connect(settings.duckdb_path, read_only=False)
        try:
            refresh_market_view(con, canonical_glob(settings.canonical_market))
        finally:
            con.close()

    new_last = max_canonical_trade_date(settings.duckdb_path, settings.canonical_market)
    log("")
    log(f"Downloaded/processed: {report.processed}")
    log(
        f"Skipped: {report.skipped}  no_session: {report.no_session}  "
        f"not_available: {report.not_available}  calendar_unknown: {report.calendar_unknown}  "
        f"failed: {report.failed}"
    )
    log(f"New rows: {report.new_rows:,}")
    log(f"Warnings: {report.warnings}")
    log(f"New canonical last date: {new_last}")
    status = "OK" if report.failed == 0 else "PARTIAL"
    if report.lock_busy:
        status = "LOCKED"
    log(f"Status: [bold]{status}[/bold]")
    return report


def _update_one_day(
    settings: Settings,
    *,
    provider: DailyProvider,
    trade_date: date,
    force: bool,
    provider_package: str,
    provider_version: str,
) -> DayUpdateResult:
    now = datetime.now(UTC).replace(tzinfo=None)
    glob = canonical_glob(settings.canonical_market)
    in_canonical = _canonical_has_date(settings, trade_date)

    # Idempotency: metadata.processed is NOT source of truth by itself.
    # Skip only when the date is still present in canonical.
    existing = get_daily_metadata(settings.duckdb_path, trade_date)
    if (
        not force
        and existing
        and existing.get("status") == "processed"
        and int(existing.get("row_count") or 0) > 0
        and in_canonical
    ):
        return DayUpdateResult(
            trade_date=trade_date,
            status="skipped",
            row_count=int(existing.get("row_count") or 0),
            message="already processed and present in canonical",
        )

    recovering = bool(
        existing
        and existing.get("status") == "processed"
        and not in_canonical
    )

    day_class = classify_b3_day(trade_date)
    if day_class is SessionClass.NO_SESSION:
        upsert_daily_metadata(
            settings.duckdb_path,
            trade_date=trade_date,
            source=SOURCE_DAILY,
            provider=provider_package,
            provider_version=provider_version,
            status="no_session",
            download_status="skipped",
            process_status="skipped",
            canonical_status="unchanged",
            sha256=None,
            row_count=0,
            source_file=None,
            updated_at=now,
            error=None,
            canonical_glob_pattern=glob,
        )
        return DayUpdateResult(
            trade_date=trade_date,
            status="no_session",
            message="not a B3 session",
        )

    if day_class is SessionClass.CALENDAR_UNKNOWN:
        # Never invent Mon–Fri sessions; never treat 404 as holiday either.
        upsert_daily_metadata(
            settings.duckdb_path,
            trade_date=trade_date,
            source=SOURCE_DAILY,
            provider=provider_package,
            provider_version=provider_version,
            status="calendar_unknown",
            download_status="skipped",
            process_status="skipped",
            canonical_status="unchanged",
            sha256=None,
            row_count=0,
            source_file=None,
            updated_at=now,
            error="date outside known B3 calendar coverage",
            canonical_glob_pattern=glob,
        )
        return DayUpdateResult(
            trade_date=trade_date,
            status="calendar_unknown",
            message="outside known B3 calendar coverage",
        )

    # Overlap safety: date already present (yearly or daily) → skip publish
    if not force and in_canonical:
        upsert_daily_metadata(
            settings.duckdb_path,
            trade_date=trade_date,
            source=SOURCE_DAILY,
            provider=provider_package,
            provider_version=provider_version,
            status="skipped",
            download_status="skipped",
            process_status="skipped",
            canonical_status="already_present",
            sha256=None,
            row_count=0,
            source_file=None,
            updated_at=now,
            error=None,
            canonical_glob_pattern=glob,
        )
        return DayUpdateResult(
            trade_date=trade_date,
            status="skipped",
            message="date already in canonical (yearly/daily)",
        )

    # Prefer local Brasa cache when recovering (metadata processed, data missing)
    fetched: DailyFetchResult | None = None
    if recovering and not force:
        try_cached = getattr(provider, "try_cached_daily", None)
        if callable(try_cached):
            try:
                fetched = try_cached(trade_date)
            except Exception:  # noqa: BLE001
                fetched = None
            if fetched is not None and fetched.status != "ok":
                fetched = None

    if fetched is None:
        try:
            fetched = provider.fetch_daily(trade_date, force=force or recovering)
        except Exception as exc:  # noqa: BLE001
            upsert_daily_metadata(
                settings.duckdb_path,
                trade_date=trade_date,
                source=SOURCE_DAILY,
                provider=provider_package,
                provider_version=provider_version,
                status="failed",
                download_status="failed",
                process_status=None,
                canonical_status="unchanged",
                sha256=None,
                row_count=0,
                source_file=None,
                updated_at=now,
                error=str(exc),
                canonical_glob_pattern=glob,
            )
            return DayUpdateResult(trade_date=trade_date, status="failed", message=str(exc))

    if fetched.status == "not_available":
        upsert_daily_metadata(
            settings.duckdb_path,
            trade_date=trade_date,
            source=SOURCE_DAILY,
            provider=provider_package,
            provider_version=provider_version,
            status="not_available",
            download_status="not_available",
            process_status=None,
            canonical_status="unchanged",
            sha256=None,
            row_count=0,
            source_file=fetched.source_file,
            updated_at=now,
            error=fetched.error,
            canonical_glob_pattern=glob,
        )
        return DayUpdateResult(
            trade_date=trade_date,
            status="not_available",
            message=fetched.error or "B3 file not published",
        )

    if fetched.status != "ok" or fetched.table is None:
        upsert_daily_metadata(
            settings.duckdb_path,
            trade_date=trade_date,
            source=SOURCE_DAILY,
            provider=provider_package,
            provider_version=provider_version,
            status="failed",
            download_status=fetched.download_status,
            process_status=fetched.process_status,
            canonical_status="unchanged",
            sha256=None,
            row_count=0,
            source_file=fetched.source_file,
            updated_at=now,
            error=fetched.error,
            canonical_glob_pattern=glob,
        )
        return DayUpdateResult(
            trade_date=trade_date,
            status="failed",
            message=fetched.error or "fetch failed",
        )

    # Normalize + validate BEFORE writing (atomic publish path)
    try:
        canonical = normalize_brasa_table(
            fetched.table,
            source_file=fetched.source_file or f"COTAHIST_D{trade_date.strftime('%d%m%Y')}.ZIP",
            year=trade_date.year,
            source=SOURCE_DAILY,
            ingested_at=datetime.now(UTC),
        )
        v = validate_market_table(canonical)
        if not v.ok:
            notes = "; ".join(v.errors)
            upsert_daily_metadata(
                settings.duckdb_path,
                trade_date=trade_date,
                source=SOURCE_DAILY,
                provider=provider_package,
                provider_version=provider_version,
                status="failed",
                download_status=fetched.download_status,
                process_status=fetched.process_status,
                canonical_status="unchanged",
                sha256=fetched.sha256,
                row_count=canonical.num_rows,
                source_file=fetched.source_file,
                updated_at=now,
                error=notes,
                canonical_glob_pattern=glob,
            )
            return DayUpdateResult(
                trade_date=trade_date,
                status="failed",
                row_count=canonical.num_rows,
                message=notes,
                validation=v,
            )

        # Atomic merge into year partition (creates year=YYYY if needed)
        merge_day_into_year_partition(settings.canonical_market, canonical)

        warn = "; ".join(v.warnings) if v.warnings else None
        final_status = "recovered" if recovering else "processed"
        note = warn or ("recovered missing canonical date" if recovering else "ok")
        upsert_daily_metadata(
            settings.duckdb_path,
            trade_date=trade_date,
            source=SOURCE_DAILY,
            provider=provider_package,
            provider_version=provider_version,
            status="processed",  # operational metadata stays processable
            download_status=fetched.download_status or "passed",
            process_status=fetched.process_status or "passed",
            canonical_status="recovered" if recovering else "published",
            sha256=fetched.sha256,
            row_count=canonical.num_rows,
            source_file=fetched.source_file,
            updated_at=now,
            error=note if recovering or warn else None,
            canonical_glob_pattern=glob,
        )
        return DayUpdateResult(
            trade_date=trade_date,
            status=final_status,
            row_count=canonical.num_rows,
            message=note,
            validation=v,
        )
    except Exception as exc:  # noqa: BLE001
        # Write failed → canonical must remain as before (merge is atomic replace)
        upsert_daily_metadata(
            settings.duckdb_path,
            trade_date=trade_date,
            source=SOURCE_DAILY,
            provider=provider_package,
            provider_version=provider_version,
            status="failed",
            download_status=fetched.download_status,
            process_status=fetched.process_status,
            canonical_status="unchanged",
            sha256=fetched.sha256,
            row_count=0,
            source_file=fetched.source_file,
            updated_at=now,
            error=str(exc),
            canonical_glob_pattern=glob,
        )
        return DayUpdateResult(trade_date=trade_date, status="failed", message=str(exc))


def _canonical_has_date(settings: Settings, trade_date: date) -> bool:
    if not any(settings.canonical_market.glob("year=*")):
        return False
    con = connect(settings.duckdb_path, read_only=False)
    try:
        refresh_market_view(con, canonical_glob(settings.canonical_market))
        n = con.execute(
            "SELECT COUNT(*) FROM market_daily WHERE trade_date = ?",
            [trade_date],
        ).fetchone()
        return bool(n and int(n[0]) > 0)
    except Exception:  # noqa: BLE001
        return False
    finally:
        con.close()
