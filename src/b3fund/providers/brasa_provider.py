"""Brasa adapter — sole module allowed to import `brasa`."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.dataset as ds


@dataclass(frozen=True)
class ProviderInfo:
    name: str
    package: str
    version: str
    template: str


class BrasaMarketDataProvider:
    """
    Thin adapter over brasa-marketdata for yearly COTAHIST ZIP files.

    Isolates BRASA_DATA_PATH and all `import brasa` usage from the rest of B3Fund.
    """

    def __init__(
        self,
        brasa_data_path: Path,
        *,
        template_yearly: str = "b3-cotahist-yearly",
        package_name: str = "brasa-marketdata",
        expected_version: str = "0.3.0",
    ) -> None:
        self.brasa_data_path = Path(brasa_data_path).resolve()
        self.template_yearly = template_yearly
        self.package_name = package_name
        self.expected_version = expected_version
        self.brasa_data_path.mkdir(parents=True, exist_ok=True)

    def info(self) -> ProviderInfo:
        version = self._installed_version()
        return ProviderInfo(
            name="brasa",
            package=self.package_name,
            version=version,
            template=self.template_yearly,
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

    def dataset_path(self) -> Path:
        return self.brasa_data_path / "db" / "input" / self.template_yearly

    def read_year_table(self, year: int) -> pa.Table:
        """
        Read Brasa output for a calendar year as a PyArrow Table.

        Brasa partitions by `refdate=YYYY-MM-DD`. Only those partitions are read.
        """
        path = self.dataset_path()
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
                # drop file-level column if present; rebuild typed from partition
                t = t.drop_columns(["refdate"])
            ref = pa.array([date_str] * t.num_rows, type=pa.string())
            t = t.append_column("refdate", ref)
            tables.append(t)

        table = pa.concat_tables(tables, promote_options="default")
        return self._ensure_refdate_date32(table)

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

    def raw_cache_exists(self) -> bool:
        return self.dataset_path().exists()
