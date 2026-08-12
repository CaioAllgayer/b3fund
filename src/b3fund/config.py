"""Project paths and settings. Explicit, no silent LOCALAPPDATA dependency."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

# package: src/b3fund/config.py → parents[2] = project root
_PROJECT_ROOT = Path(__file__).resolve().parents[2]


def project_root() -> Path:
    """Return repository root (directory containing pyproject.toml)."""
    env = os.environ.get("B3FUND_ROOT")
    if env:
        return Path(env).resolve()
    return _PROJECT_ROOT


@dataclass(frozen=True)
class Settings:
    """Resolved filesystem layout for B3Fund."""

    root: Path
    raw_cotahist: Path
    brasa_data: Path
    canonical_market: Path
    duckdb_path: Path
    provider_name: str = "brasa"
    provider_package: str = "brasa-marketdata"
    provider_version: str = "0.3.0"
    template_yearly: str = "b3-cotahist-yearly"
    template_daily: str = "b3-cotahist-daily"

    @property
    def metadata_table(self) -> str:
        return "ingestion_metadata"


def load_settings(root: Path | None = None) -> Settings:
    """Load settings with optional env overrides."""
    base = (root or project_root()).resolve()
    raw = Path(os.environ.get("B3FUND_RAW_COTAHIST", base / "data" / "raw" / "b3" / "cotahist"))
    brasa = Path(os.environ.get("B3FUND_BRASA_DATA", base / "data" / "brasa"))
    canonical = Path(
        os.environ.get("B3FUND_CANONICAL_MARKET", base / "data" / "canonical" / "market_daily")
    )
    duckdb = Path(os.environ.get("B3FUND_DUCKDB", base / "data" / "b3fund.duckdb"))

    if not raw.is_absolute():
        raw = (base / raw).resolve()
    if not brasa.is_absolute():
        brasa = (base / brasa).resolve()
    if not canonical.is_absolute():
        canonical = (base / canonical).resolve()
    if not duckdb.is_absolute():
        duckdb = (base / duckdb).resolve()

    return Settings(
        root=base,
        raw_cotahist=raw,
        brasa_data=brasa,
        canonical_market=canonical,
        duckdb_path=duckdb,
    )


def ensure_runtime_dirs(settings: Settings) -> None:
    """Create writable data directories (never touches RAW)."""
    settings.brasa_data.mkdir(parents=True, exist_ok=True)
    settings.canonical_market.mkdir(parents=True, exist_ok=True)
    settings.duckdb_path.parent.mkdir(parents=True, exist_ok=True)
