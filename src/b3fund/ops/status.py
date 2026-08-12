"""Unified status for CLI."""

from __future__ import annotations

from rich.console import Console

from b3fund.config import Settings
from b3fund.storage.connection import connect
from b3fund.storage.cvm_writer import refresh_cvm_views
from b3fund.storage.identity_writer import refresh_identity_views

console = Console()


def print_status(settings: Settings) -> None:
    refresh_cvm_views(settings.duckdb_path, settings.canonical_cvm)
    refresh_identity_views(settings.duckdb_path, settings.canonical_identity, settings.canonical_cvm)
    con = connect(settings.duckdb_path, read_only=True)
    try:

        def n(view: str) -> int:
            try:
                row = con.execute(f"SELECT COUNT(*) FROM {view}").fetchone()
                return int(row[0] or 0) if row else 0
            except Exception:  # noqa: BLE001
                return 0

        console.print()
        console.print("[bold]B3Fund[/bold]")
        console.print()
        console.print(f"market_daily rows:     {n('market_daily'):,}")
        console.print(f"cvm companies:         {n('companies'):,}")
        console.print(f"cvm filings:           {n('financial_filings'):,}")
        console.print(f"cvm statement lines:   {n('financial_statement_lines'):,}")
        console.print(f"identity companies:    {n('identity_companies'):,}")
        console.print(f"identity listings:     {n('identity_listings'):,}")
        console.print(f"identity issues:       {n('identity_issues'):,}")
        console.print(f"share_capital rows:    {n('share_capital'):,}")
        mapped = 0
        try:
            row = con.execute(
                "SELECT COUNT(*) FROM identity_listings WHERE mapping_status = 'mapped'"
            ).fetchone()
            mapped = int(row[0] or 0) if row else 0
        except Exception:  # noqa: BLE001
            mapped = 0
        console.print(f"listings mapped:       {mapped:,}")
        console.print()
    finally:
        con.close()
