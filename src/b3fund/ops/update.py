"""Single update command: market → CVM → identity → fundamentals latest."""

from __future__ import annotations

import traceback
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from rich.console import Console

from b3fund.config import Settings, ensure_runtime_dirs
from b3fund.cvm.ingest import ingest_cvm
from b3fund.fundamentals.materialize import refresh_fundamentals_latest
from b3fund.identity.ingest import ingest_identity
from b3fund.market.calendar_info import last_trade_date
from b3fund.market.update import update_market
from b3fund.ops.snapshot import write_update_snapshot

console = Console()


@dataclass
class UpdateReport:
    ok: bool
    status: str = "ok"
    messages: list[str] = field(default_factory=list)


def run_update(
    settings: Settings,
    *,
    force: bool = False,
    skip_market: bool = False,
) -> UpdateReport:
    ensure_runtime_dirs(settings)
    messages: list[str] = []
    parts_ok = 0
    parts_fail = 0
    log_path = settings.duckdb_path.parent / "update.log"
    console.print("[bold]B3Fund update[/bold]")

    def note(msg: str) -> None:
        messages.append(msg)
        console.print(msg)
        _append_log(log_path, msg)

    if not skip_market:
        try:
            m = update_market(settings, force=force)
            note(f"market: failed={m.failed} lock_busy={m.lock_busy}")
            if m.failed or m.lock_busy:
                parts_fail += 1
            else:
                parts_ok += 1
        except Exception as exc:  # noqa: BLE001
            parts_fail += 1
            note(f"market: ERROR {exc}")

    try:
        c = ingest_cvm(settings, force=force)
        note(f"cvm: processed={c.processed} skipped={c.skipped} failed={c.failed}")
        if c.failed:
            parts_fail += 1
        else:
            parts_ok += 1
    except Exception as exc:  # noqa: BLE001
        parts_fail += 1
        note(f"cvm: ERROR {exc}")

    try:
        i = ingest_identity(settings, force=force)
        note(
            f"identity: mapped={i.listings_mapped} fca_failed={i.fca_failed} capital={i.capital_rows}"
        )
        if i.listings_mapped == 0:
            parts_fail += 1
        else:
            parts_ok += 1
    except Exception as exc:  # noqa: BLE001
        parts_fail += 1
        note(f"identity: ERROR {exc}")

    try:
        n = refresh_fundamentals_latest(settings, log=note)
        note(f"fundamentals_latest: {n} rows")
        if n > 0:
            parts_ok += 1
    except Exception as exc:  # noqa: BLE001
        parts_fail += 1
        note(f"fundamentals_latest: ERROR {exc}\n{traceback.format_exc()}")

    if parts_fail == 0:
        status = "ok"
    elif parts_ok == 0:
        status = "failed"
    else:
        status = "partial"

    last_px = last_trade_date(settings)
    write_update_snapshot(
        settings,
        {
            "status": status,
            "finished_at": datetime.now(UTC).replace(tzinfo=None).isoformat(timespec="seconds"),
            "last_trade_date": last_px.isoformat() if last_px else None,
            "messages": messages[-20:],
        },
    )
    note(f"update status={status}")
    return UpdateReport(ok=status != "failed", status=status, messages=messages)


def _append_log(path: Path, msg: str) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        ts = datetime.now(UTC).replace(tzinfo=None).isoformat(timespec="seconds")
        with path.open("a", encoding="utf-8") as fh:
            fh.write(f"{ts} {msg}\n")
    except OSError:
        pass
