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
    raw_cvm: Path
    canonical_cvm: Path
    canonical_identity: Path
    provider_name: str = "brasa"
    api_host: str = "127.0.0.1"
    api_port: int = 8000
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
    raw_cvm = Path(os.environ.get("B3FUND_RAW_CVM", base / "data" / "raw" / "cvm"))
    canonical_cvm = Path(
        os.environ.get("B3FUND_CANONICAL_CVM", base / "data" / "canonical" / "cvm")
    )
    canonical_identity = Path(
        os.environ.get("B3FUND_CANONICAL_IDENTITY", base / "data" / "canonical" / "identity")
    )

    def abspath(p: Path) -> Path:
        return p if p.is_absolute() else (base / p).resolve()

    return Settings(
        root=base,
        raw_cotahist=abspath(raw),
        brasa_data=abspath(brasa),
        canonical_market=abspath(canonical),
        duckdb_path=abspath(duckdb),
        raw_cvm=abspath(raw_cvm),
        canonical_cvm=abspath(canonical_cvm),
        canonical_identity=abspath(canonical_identity),
        api_host=os.environ.get("B3FUND_API_HOST", "127.0.0.1"),
        api_port=int(os.environ.get("B3FUND_API_PORT", "8000")),
    )


def ensure_runtime_dirs(settings: Settings) -> None:
    """Create writable data directories (never mutates RAW content)."""
    settings.brasa_data.mkdir(parents=True, exist_ok=True)
    settings.canonical_market.mkdir(parents=True, exist_ok=True)
    settings.duckdb_path.parent.mkdir(parents=True, exist_ok=True)
    settings.raw_cvm.mkdir(parents=True, exist_ok=True)
    for sub in ("dfp", "itr", "companies", "fca"):
        (settings.raw_cvm / sub).mkdir(parents=True, exist_ok=True)
        (settings.raw_cvm / sub / "archive").mkdir(parents=True, exist_ok=True)
    settings.canonical_cvm.mkdir(parents=True, exist_ok=True)
    settings.canonical_identity.mkdir(parents=True, exist_ok=True)
