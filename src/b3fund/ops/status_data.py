"""Machine-readable backend status (API + CLI)."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any

from b3fund.config import Settings
from b3fund.market.calendar_info import last_trade_date
from b3fund.ops.snapshot import read_update_snapshot
from b3fund.storage.connection import connect


def collect_status(settings: Settings) -> dict[str, Any]:
    snap = read_update_snapshot(settings) or {}
    last_px = last_trade_date(settings)
    counts: dict[str, int] = {}
    scale: dict[str, int] = {}
    try:
        con = connect(settings.duckdb_path, read_only=True)
        try:

            def n(view: str) -> int:
                try:
                    row = con.execute(f"SELECT COUNT(*) FROM {view}").fetchone()
                    return int(row[0] or 0) if row else 0
                except Exception:  # noqa: BLE001
                    return 0

            counts = {
                "market_rows": n("market_daily"),
                "cvm_filings": n("financial_filings"),
                "cvm_statement_lines": n("financial_statement_lines"),
                "identity_companies": n("identity_companies"),
                "identity_listings": n("identity_listings"),
                "identity_listings_mapped": 0,
                "share_capital_rows": n("share_capital"),
                "proventos": n("proventos"),
                "share_scale": n("share_scale"),
            }
            try:
                row = con.execute(
                    "SELECT COUNT(*) FROM identity_listings WHERE mapping_status = 'mapped'"
                ).fetchone()
                counts["identity_listings_mapped"] = int(row[0] or 0) if row else 0
            except Exception:  # noqa: BLE001
                pass
            try:
                df = con.execute(
                    "SELECT scale_status, COUNT(*) n FROM share_scale GROUP BY 1"
                ).df()
                scale = {str(r.scale_status): int(str(r.n)) for r in df.itertuples(index=False)}
            except Exception:  # noqa: BLE001
                scale = {}
        finally:
            con.close()
    except Exception as exc:  # noqa: BLE001
        counts = {"error": 0}
        scale = {"connect_error": 1}
        snap = {**snap, "connect_error": str(exc)}

    health = _health(last_px, snap, counts)
    return {
        "status": health,
        "last_trade_date": last_px.isoformat() if last_px else None,
        "last_successful_update": snap.get("finished_at"),
        "update": snap,
        "counts": counts,
        "scale": scale,
    }


def _health(last_px: date | None, snap: dict[str, Any], counts: dict[str, int]) -> str:
    if counts.get("market_rows", 0) <= 0:
        return "empty"
    upd = str(snap.get("status") or "")
    if upd == "failed":
        return "failed"
    if last_px is not None and (date.today() - last_px) > timedelta(days=10):
        return "stale"
    if upd == "partial":
        return "partial"
    finished = snap.get("finished_at")
    if finished:
        try:
            dt = datetime.fromisoformat(str(finished))
            if (datetime.now() - dt).days > 10:
                return "stale"
        except ValueError:
            pass
    return "ok"
