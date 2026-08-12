"""Brasa adapter — sole module allowed to import `brasa`."""

from __future__ import annotations

import hashlib
import os
import time
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path

import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.dataset as ds


@dataclass(frozen=True)
class ProviderInfo:
    name: str
    package: str
    version: str
    template_yearly: str
    template_daily: str


@dataclass(frozen=True)
class DailyFetchResult:
    """Outcome of fetching one COTAHIST daily file via Brasa."""

    trade_date: date
    status: str  # ok | not_available | failed
    table: pa.Table | None = None
    source_file: str | None = None
    sha256: str | None = None
    error: str | None = None
    download_status: str | None = None
    process_status: str | None = None
    attempts: int = 1


class BrasaMarketDataProvider:
    """
    Thin adapter over brasa-marketdata for COTAHIST yearly + daily.

    Isolates BRASA_DATA_PATH and all `import brasa` usage from the rest of B3Fund.
    """

    def __init__(
        self,
        brasa_data_path: Path,
        *,
        template_yearly: str = "b3-cotahist-yearly",
        template_daily: str = "b3-cotahist-daily",
        package_name: str = "brasa-marketdata",
        expected_version: str = "0.3.0",
        download_retries: int = 3,
        retry_delay_seconds: float = 2.0,
    ) -> None:
        self.brasa_data_path = Path(brasa_data_path).resolve()
        self.template_yearly = template_yearly
        self.template_daily = template_daily
        self.package_name = package_name
        self.expected_version = expected_version
        self.download_retries = max(1, download_retries)
        self.retry_delay_seconds = retry_delay_seconds
        self.brasa_data_path.mkdir(parents=True, exist_ok=True)

    def info(self) -> ProviderInfo:
        version = self._installed_version()
        return ProviderInfo(
            name="brasa",
            package=self.package_name,
            version=version,
            template_yearly=self.template_yearly,
            template_daily=self.template_daily,
        )

    def _installed_version(self) -> str:
        import importlib.metadata as metadata

        try:
            return metadata.version(self.package_name)
        except metadata.PackageNotFoundError:
            return "unknown"

    def _activate_env(self) -> None:
        # Must win over any user config.toml / LOCALAPPDATA defaults.
        target = str(self.brasa_data_path)
        os.environ["BRASA_DATA_PATH"] = target
        # CacheManager is a process-wide singleton; reset if path changed
        # (important for tests and multi-home scenarios).
        try:
            from brasa.engine.cache import CacheManager  # noqa: PLC0415

            existing = CacheManager.__dict__.get("__it__")
            if existing is not None:
                current = getattr(existing, "_cache_folder", None)
                if current is not None and Path(current).resolve() != Path(target).resolve():
                    CacheManager.__it__ = None  # type: ignore[attr-defined]
        except Exception:  # noqa: BLE001
            # If Brasa internals change, env var alone still works on cold start.
            pass

    # ------------------------------------------------------------------ yearly
    def ingest_year(self, year: int, zip_path: Path, *, force: bool = False) -> None:
        """Import a local yearly COTAHIST ZIP into Brasa and process to Parquet."""
        zip_path = Path(zip_path).resolve()
        if not zip_path.is_file():
            raise FileNotFoundError(f"COTAHIST zip not found: {zip_path}")

        self._activate_env()
        from brasa import import_marketdata, process_marketdata  # noqa: PLC0415

        import_marketdata(
            self.template_yearly,
            path=str(zip_path),
            year=year,
            force=force,
        )
        process_marketdata(self.template_yearly, reprocess=force)

    def dataset_path_yearly(self) -> Path:
        return self.brasa_data_path / "db" / "input" / self.template_yearly

    def dataset_path(self) -> Path:
        """Backward-compatible alias for yearly dataset path."""
        return self.dataset_path_yearly()

    def read_year_table(self, year: int) -> pa.Table:
        """Read Brasa yearly output for a calendar year as a PyArrow Table."""
        path = self.dataset_path_yearly()
        if not path.exists():
            raise FileNotFoundError(f"Brasa dataset not found: {path}")

        self._activate_env()
        prefix = f"refdate={year}-"
        part_dirs = sorted(p for p in path.iterdir() if p.is_dir() and p.name.startswith(prefix))
        if not part_dirs:
            return pa.table({})

        tables: list[pa.Table] = []
        for part in part_dirs:
            date_str = part.name.split("=", 1)[1]
            t = ds.dataset(str(part), format="parquet").to_table()
            if "refdate" in t.column_names:
                t = t.drop_columns(["refdate"])
            ref = pa.array([date_str] * t.num_rows, type=pa.string())
            t = t.append_column("refdate", ref)
            tables.append(t)

        table = pa.concat_tables(tables, promote_options="default")
        return self._ensure_refdate_date32(table)

    # ------------------------------------------------------------------ daily
    def dataset_path_daily(self) -> Path:
        return self.brasa_data_path / "db" / "input" / self.template_daily

    def download_daily(self, trade_date: date, *, force: bool = False) -> DailyFetchResult:
        """
        Download one COTAHIST daily ZIP via Brasa (no process).

        Maps HTTP 404 / missing file → status `not_available`.
        Transient errors retry with simple backoff.
        """
        self._activate_env()
        from brasa import download_marketdata  # noqa: PLC0415
        from brasa.engine.reporting import TaskStatus, Verbosity  # noqa: PLC0415

        ref = datetime(trade_date.year, trade_date.month, trade_date.day)
        last_err = ""
        last_http: str | None = None

        for attempt in range(1, self.download_retries + 1):
            try:
                report = download_marketdata(
                    self.template_daily,
                    refdate=ref,
                    force=force,
                    verbosity=Verbosity.QUIET,
                )
            except Exception as exc:  # noqa: BLE001
                last_err = str(exc)
                if attempt < self.download_retries and self._is_transient_error(last_err):
                    time.sleep(self.retry_delay_seconds * attempt)
                    continue
                return DailyFetchResult(
                    trade_date=trade_date,
                    status="failed",
                    error=last_err,
                    download_status="failed",
                    attempts=attempt,
                )

            result = report.results[0] if report.results else None
            if result is None:
                return DailyFetchResult(
                    trade_date=trade_date,
                    status="failed",
                    error="empty download report",
                    download_status="failed",
                    attempts=attempt,
                )

            status = result.status
            extra = result.extra_info or {}
            http = str(extra.get("http_status") or "")
            msg = result.error_message or extra.get("download_status_reason") or ""
            last_err = str(msg)
            last_http = http or None

            if status == TaskStatus.PASSED:
                return DailyFetchResult(
                    trade_date=trade_date,
                    status="ok",
                    download_status="passed",
                    source_file=f"COTAHIST_D{trade_date.strftime('%d%m%Y')}.ZIP",
                    attempts=attempt,
                )

            # FAILED / ERROR
            if self._is_not_available(http=http, message=str(msg)):
                return DailyFetchResult(
                    trade_date=trade_date,
                    status="not_available",
                    error=str(msg) or f"HTTP {http}",
                    download_status="not_available",
                    attempts=attempt,
                )

            if attempt < self.download_retries and self._is_transient_error(str(msg), http=http):
                time.sleep(self.retry_delay_seconds * attempt)
                continue

            return DailyFetchResult(
                trade_date=trade_date,
                status="failed",
                error=str(msg) or f"download status={status}",
                download_status="failed",
                attempts=attempt,
            )

        return DailyFetchResult(
            trade_date=trade_date,
            status="not_available" if last_http == "404" else "failed",
            error=last_err,
            download_status="not_available" if last_http == "404" else "failed",
            attempts=self.download_retries,
        )

    def process_daily(self, trade_date: date, *, reprocess: bool = True) -> DailyFetchResult:
        """Process previously downloaded daily raw into Brasa Parquet partitions."""
        self._activate_env()
        from brasa import process_marketdata  # noqa: PLC0415
        from brasa.engine.reporting import Verbosity  # noqa: PLC0415

        try:
            process_marketdata(
                self.template_daily,
                reprocess=reprocess,
                verbosity=Verbosity.QUIET,
            )
        except Exception as exc:  # noqa: BLE001
            return DailyFetchResult(
                trade_date=trade_date,
                status="failed",
                error=f"process failed: {exc}",
                process_status="failed",
            )

        table = self.read_daily_table(trade_date)
        if table.num_rows == 0:
            return DailyFetchResult(
                trade_date=trade_date,
                status="failed",
                error="process produced 0 rows",
                process_status="failed",
            )

        digest = self._hash_table(table)
        return DailyFetchResult(
            trade_date=trade_date,
            status="ok",
            table=table,
            source_file=f"COTAHIST_D{trade_date.strftime('%d%m%Y')}.ZIP",
            sha256=digest,
            download_status="passed",
            process_status="passed",
        )

    def fetch_daily(self, trade_date: date, *, force: bool = False) -> DailyFetchResult:
        """Download + process one trading day; return normalized Brasa table."""
        dl = self.download_daily(trade_date, force=force)
        if dl.status != "ok":
            return dl
        proc = self.process_daily(trade_date, reprocess=True)
        if proc.status != "ok":
            return DailyFetchResult(
                trade_date=trade_date,
                status=proc.status,
                error=proc.error,
                download_status=dl.download_status,
                process_status=proc.process_status or "failed",
                source_file=dl.source_file,
                attempts=dl.attempts,
            )
        return DailyFetchResult(
            trade_date=trade_date,
            status="ok",
            table=proc.table,
            source_file=proc.source_file or dl.source_file,
            sha256=proc.sha256,
            download_status="passed",
            process_status="passed",
            attempts=dl.attempts,
        )

    def try_cached_daily(self, trade_date: date) -> DailyFetchResult | None:
        """
        Rebuild a day from local Brasa parquet cache without HTTP.

        Returns None if the partition is missing/empty.
        """
        try:
            table = self.read_daily_table(trade_date)
        except Exception:  # noqa: BLE001
            return None
        if table.num_rows == 0:
            return None
        digest = self._hash_table(table)
        return DailyFetchResult(
            trade_date=trade_date,
            status="ok",
            table=table,
            source_file=f"COTAHIST_D{trade_date.strftime('%d%m%Y')}.ZIP",
            sha256=digest,
            download_status="cache_hit",
            process_status="cache",
            attempts=0,
        )

    def read_daily_table(self, trade_date: date) -> pa.Table:
        """Read Brasa daily parquet for a single refdate partition."""
        path = self.dataset_path_daily() / f"refdate={trade_date.isoformat()}"
        if not path.exists():
            return pa.table({})
        self._activate_env()
        t = ds.dataset(str(path), format="parquet").to_table()
        if "refdate" in t.column_names:
            t = t.drop_columns(["refdate"])
        ref = pa.array([trade_date.isoformat()] * t.num_rows, type=pa.string())
        t = t.append_column("refdate", ref)
        return self._ensure_refdate_date32(t)

    # ------------------------------------------------------------------ helpers
    def _ensure_refdate_date32(self, table: pa.Table) -> pa.Table:
        if table.num_rows == 0:
            return table
        if "refdate" not in table.column_names:
            raise ValueError("Brasa dataset missing refdate column")

        refdate = table.column("refdate")
        if pa.types.is_date(refdate.type):
            return table
        if pa.types.is_string(refdate.type) or pa.types.is_large_string(refdate.type):
            refdate = pc.cast(
                pc.strptime(refdate, format="%Y-%m-%d", unit="s"),
                pa.date32(),
            )
        elif pa.types.is_timestamp(refdate.type):
            refdate = pc.cast(refdate, pa.date32())
        else:
            raise TypeError(f"Unsupported refdate type: {refdate.type}")

        idx = table.schema.get_field_index("refdate")
        return table.set_column(idx, "refdate", refdate)

    @staticmethod
    def _is_not_available(*, http: str, message: str) -> bool:
        m = message.lower()
        if http == "404":
            return True
        if "404" in m:
            return True
        if "not found" in m:
            return True
        return "no_data" in m or "no data" in m

    @staticmethod
    def _is_transient_error(message: str, http: str | None = None) -> bool:
        if http in {"408", "425", "429", "500", "502", "503", "504"}:
            return True
        m = message.lower()
        for token in ("timeout", "timed out", "connection", "temporarily", "502", "503", "504"):
            if token in m:
                return True
        return False

    @staticmethod
    def _hash_table(table: pa.Table) -> str:
        """Stable-ish content fingerprint for metadata (not a RAW zip hash)."""
        # Hash row count + min/max close sample columns if present
        h = hashlib.sha256()
        h.update(str(table.num_rows).encode())
        h.update(str(table.schema).encode())
        if table.num_rows and "close" in table.column_names:
            closes = table.column("close").to_pylist()[:20]
            h.update(repr(closes).encode())
        return h.hexdigest().upper()

    def raw_cache_exists(self) -> bool:
        return self.dataset_path_yearly().exists()
