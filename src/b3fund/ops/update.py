"""Single update command: market → CVM → identity."""

from __future__ import annotations

from dataclasses import dataclass, field

from rich.console import Console

from b3fund.config import Settings
from b3fund.cvm.ingest import ingest_cvm
from b3fund.identity.ingest import ingest_identity
from b3fund.market.update import update_market

console = Console()


@dataclass
class UpdateReport:
    ok: bool
    messages: list[str] = field(default_factory=list)


def run_update(
    settings: Settings,
    *,
    force: bool = False,
    skip_market: bool = False,
) -> UpdateReport:
    messages: list[str] = []
    ok = True
    console.print("[bold]B3Fund update[/bold]")

    if not skip_market:
        try:
            m = update_market(settings, force=force)
            messages.append(
                f"market: failed={m.failed} lock_busy={m.lock_busy}"
            )
            if m.failed or m.lock_busy:
                ok = False
        except Exception as exc:  # noqa: BLE001
            ok = False
            messages.append(f"market: {exc}")
            console.print(f"[red]market failed: {exc}[/red]")

    try:
        c = ingest_cvm(settings, force=force)
        messages.append(f"cvm: processed={c.processed} skipped={c.skipped} failed={c.failed}")
        if c.failed:
            ok = False
    except Exception as exc:  # noqa: BLE001
        ok = False
        messages.append(f"cvm: {exc}")
        console.print(f"[red]cvm failed: {exc}[/red]")

    try:
        i = ingest_identity(settings, force=force)
        messages.append(
            f"identity: mapped={i.listings_mapped} failed={i.fca_failed} capital={i.capital_rows}"
        )
        if i.fca_failed:
            ok = False
    except Exception as exc:  # noqa: BLE001
        ok = False
        messages.append(f"identity: {exc}")
        console.print(f"[red]identity failed: {exc}[/red]")

    console.print("[bold green]update done[/bold green]" if ok else "[bold red]update finished with errors[/bold red]")
    return UpdateReport(ok=ok, messages=messages)
