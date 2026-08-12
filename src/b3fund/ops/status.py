"""Unified status for CLI."""

from __future__ import annotations

from rich.console import Console

from b3fund.config import Settings
from b3fund.ops.status_data import collect_status
from b3fund.storage.cvm_writer import refresh_cvm_views
from b3fund.storage.identity_writer import refresh_identity_views

console = Console()


def print_status(settings: Settings) -> None:
    try:
        refresh_cvm_views(settings.duckdb_path, settings.canonical_cvm)
        refresh_identity_views(
            settings.duckdb_path, settings.canonical_identity, settings.canonical_cvm
        )
    except Exception:  # noqa: BLE001
        pass
    info = collect_status(settings)
    counts = info.get("counts") or {}
    console.print()
    console.print("[bold]B3Fund[/bold]")
    console.print()
    console.print(f"Status:               [bold]{info.get('status')}[/bold]")
    console.print(f"Last trade date:      {info.get('last_trade_date') or '—'}")
    console.print(f"Last successful update: {info.get('last_successful_update') or '—'}")
    console.print()
    console.print(f"market_daily rows:    {counts.get('market_rows', 0):,}")
    console.print(f"cvm filings:          {counts.get('cvm_filings', 0):,}")
    console.print(f"cvm statement lines:  {counts.get('cvm_statement_lines', 0):,}")
    console.print(f"identity companies:   {counts.get('identity_companies', 0):,}")
    console.print(f"listings mapped:      {counts.get('identity_listings_mapped', 0):,}")
    console.print(f"share_capital:        {counts.get('share_capital_rows', 0):,}")
    console.print(f"proventos:            {counts.get('proventos', 0):,}")
    console.print(f"scale:                {info.get('scale')}")
    console.print()
