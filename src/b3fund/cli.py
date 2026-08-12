"""B3Fund command-line interface."""

from __future__ import annotations

import argparse
import sys
from datetime import date, datetime
from pathlib import Path

from rich.console import Console
from rich.table import Table

from b3fund import __version__
from b3fund.config import load_settings
from b3fund.cvm.ingest import ingest_cvm
from b3fund.market.discovery import discover_yearly_cotahist
from b3fund.market.ingest import ingest_market
from b3fund.market.update import update_market
from b3fund.storage.connection import connect
from b3fund.storage.cvm_writer import list_cvm_ingestion_metadata, refresh_cvm_views
from b3fund.storage.writer import canonical_glob, list_daily_metadata, list_metadata

console = Console()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="b3fund", description="B3Fund market data CLI")
    parser.add_argument("--version", action="version", version=f"b3fund {__version__}")
    sub = parser.add_subparsers(dest="domain", required=True)

    market = sub.add_parser("market", help="B3 market (COTAHIST) commands")
    market_sub = market.add_subparsers(dest="action", required=True)

    p_ingest = market_sub.add_parser("ingest", help="Ingest local yearly COTAHIST into canonical store")
    p_ingest.add_argument("--force", action="store_true", help="Reprocess even if SHA256 unchanged")
    p_ingest.add_argument(
        "--year",
        type=int,
        action="append",
        dest="years",
        help="Limit to year(s); may be repeated",
    )
    p_ingest.set_defaults(func=cmd_market_ingest)

    p_update = market_sub.add_parser(
        "update",
        help="Incrementally extend canonical with B3 COTAHIST daily files",
    )
    p_update.add_argument(
        "--from",
        dest="from_date",
        type=_parse_date,
        default=None,
        help="Start date YYYY-MM-DD (default: day after last canonical date)",
    )
    p_update.add_argument(
        "--to",
        dest="to_date",
        type=_parse_date,
        default=None,
        help="End date YYYY-MM-DD (default: today)",
    )
    p_update.add_argument(
        "--force",
        action="store_true",
        help="Re-download/reprocess even if daily metadata says processed",
    )
    p_update.set_defaults(func=cmd_market_update)

    p_status = market_sub.add_parser("status", help="Show canonical market dataset status")
    p_status.set_defaults(func=cmd_market_status)

    cvm = sub.add_parser("cvm", help="CVM financial statements (DFP/ITR/companies)")
    cvm_sub = cvm.add_subparsers(dest="action", required=True)

    p_cvm_ingest = cvm_sub.add_parser("ingest", help="Download and ingest CVM open-data packages")
    p_cvm_ingest.add_argument("--force", action="store_true", help="Re-download/reprocess even if SHA256 unchanged")
    p_cvm_ingest.add_argument(
        "--year",
        type=int,
        action="append",
        dest="years",
        help="Limit DFP/ITR year package(s); may be repeated",
    )
    p_cvm_ingest.add_argument(
        "--kind",
        action="append",
        dest="kinds",
        choices=["companies", "dfp", "itr"],
        help="Limit artifact kinds (default: all)",
    )
    p_cvm_ingest.set_defaults(func=cmd_cvm_ingest)

    p_cvm_status = cvm_sub.add_parser("status", help="Show CVM canonical coverage")
    p_cvm_status.set_defaults(func=cmd_cvm_status)

    ident = sub.add_parser("identity", help="Issuer identity (FCA listings + capital)")
    ident_sub = ident.add_subparsers(dest="action", required=True)
    p_id_ingest = ident_sub.add_parser("ingest", help="Ingest CVM FCA + share capital")
    p_id_ingest.add_argument("--force", action="store_true")
    p_id_ingest.add_argument("--year", type=int, action="append", dest="years")
    p_id_ingest.set_defaults(func=cmd_identity_ingest)

    p_update = sub.add_parser("update", help="Update market + CVM + identity")
    p_update.add_argument("--force", action="store_true")
    p_update.add_argument(
        "--skip-market",
        action="store_true",
        help="Skip B3 daily market update",
    )
    p_update.set_defaults(func=cmd_update)

    p_status = sub.add_parser("status", help="Unified backend status")
    p_status.set_defaults(func=cmd_status)

    p_serve = sub.add_parser("serve", help="Serve FastAPI /v1")
    p_serve.add_argument("--host", default=None)
    p_serve.add_argument("--port", type=int, default=None)
    p_serve.set_defaults(func=cmd_serve)

    args = parser.parse_args(argv)
    return int(args.func(args))


def _parse_date(s: str) -> date:
    return datetime.strptime(s, "%Y-%m-%d").date()


def cmd_market_ingest(args: argparse.Namespace) -> int:
    settings = load_settings()
    report = ingest_market(settings, force=args.force, years=args.years, progress=True)
    return 1 if report.failed else 0


def cmd_market_update(args: argparse.Namespace) -> int:
    settings = load_settings()
    report = update_market(
        settings,
        from_date=args.from_date,
        to_date=args.to_date,
        force=args.force,
    )
    return 1 if report.failed or report.lock_busy else 0


def cmd_market_status(args: argparse.Namespace) -> int:
    settings = load_settings()
    raw_files = discover_yearly_cotahist(settings.raw_cotahist)
    meta = list_metadata(settings.duckdb_path)
    ok_meta = [m for m in meta if m.get("status") == "ok"]
    daily_meta = list_daily_metadata(settings.duckdb_path)

    years_available = [f.year for f in raw_files]
    years_processed = [int(m["year"]) for m in ok_meta]

    first_date: date | None = None
    last_date: date | None = None
    rows = 0
    symbols = 0
    last_ingestion = None
    provider_line = "n/a"
    status = "EMPTY"
    daily_rows = 0
    daily_processed = 0
    daily_failed = 0
    daily_not_available = 0
    last_daily_ok = None
    last_successful_update = None

    if settings.duckdb_path.exists() and any(settings.canonical_market.glob("year=*")):
        con = connect(settings.duckdb_path, read_only=False)
        try:
            from b3fund.storage.connection import refresh_market_view

            refresh_market_view(con, canonical_glob(settings.canonical_market))
            stats = con.execute(
                """
                SELECT
                  COUNT(*) AS n,
                  COUNT(DISTINCT symbol) AS symbols,
                  MIN(trade_date) AS d0,
                  MAX(trade_date) AS d1
                FROM market_daily
                """
            ).fetchone()
            if stats:
                rows = int(stats[0] or 0)
                symbols = int(stats[1] or 0)
                first_date = stats[2]
                last_date = stats[3]
            try:
                dr = con.execute(
                    """
                    SELECT COUNT(*) FROM market_daily
                    WHERE source = 'brasa-cotahist-daily'
                    """
                ).fetchone()
                daily_rows = int(dr[0] or 0) if dr else 0
            except Exception:  # noqa: BLE001
                daily_rows = 0
            if ok_meta:
                last_ingestion = max(m["processed_at"] for m in ok_meta)
                last_m = max(ok_meta, key=lambda m: m["processed_at"])
                provider_line = f"{last_m['provider']} {last_m['provider_version']}"
            if not years_processed and rows == 0:
                status = "EMPTY"
            elif raw_files and set(years_available) - set(years_processed):
                status = "PARTIAL"
            else:
                status = "OK"
        except Exception as exc:  # noqa: BLE001
            status = f"ERROR: {exc}"
        finally:
            con.close()

    if daily_meta:
        daily_processed = sum(1 for m in daily_meta if m.get("status") == "processed")
        daily_failed = sum(1 for m in daily_meta if m.get("status") == "failed")
        daily_not_available = sum(1 for m in daily_meta if m.get("status") == "not_available")
        ok_days = [m for m in daily_meta if m.get("status") == "processed"]
        if ok_days:
            last_daily_ok = max(m["trade_date"] for m in ok_days)
            last_successful_update = max(m["updated_at"] for m in ok_days)
        if not provider_line or provider_line == "n/a":
            last_any = max(daily_meta, key=lambda m: m["updated_at"])
            provider_line = f"{last_any['provider']} {last_any['provider_version']}"

    pending = [m for m in daily_meta if m.get("status") in {"failed", "not_available"}]
    pending = sorted(pending, key=lambda m: m["trade_date"], reverse=True)[:10]

    warnings_n = sum(
        1
        for m in daily_meta
        if m.get("status") == "processed" and m.get("error")
    )

    def dir_size(p: Path) -> int:
        if not p.exists():
            return 0
        total = 0
        for f in p.rglob("*"):
            if f.is_file():
                total += f.stat().st_size
        return total

    canon_size = dir_size(settings.canonical_market)
    db_size = settings.duckdb_path.stat().st_size if settings.duckdb_path.exists() else 0

    console.print()
    console.print("[bold]B3Fund Market Data[/bold]")
    console.print()
    if years_available:
        console.print(
            f"Historical yearly coverage: {years_available[0]}–{years_available[-1]} "
            f"({len(years_processed)}/{len(years_available)} years processed)"
        )
    else:
        console.print("Historical yearly coverage: (no RAW ZIPs found)")
    console.print(
        f"Daily extension coverage: {daily_processed} day(s) processed, "
        f"{daily_rows:,} canonical row(s) from daily"
    )
    console.print()
    console.print(f"First date:           {first_date or '—'}")
    console.print(f"Last canonical date:  {last_date or '—'}")
    console.print(f"Last successful update: {last_successful_update or last_ingestion or '—'}")
    if last_daily_ok:
        console.print(f"Last daily processed: {last_daily_ok}")
    console.print()
    console.print(f"Rows:    {rows:,}")
    console.print(f"Symbols: {symbols:,}")
    console.print()
    console.print(f"Provider: {provider_line}")
    console.print(f"Pending/failed dates: failed={daily_failed} not_available={daily_not_available}")
    console.print(f"Warnings (daily notes): {warnings_n}")
    console.print()
    console.print(f"Canonical size: {_fmt_bytes(canon_size)}")
    console.print(f"DuckDB size:    {_fmt_bytes(db_size)}")
    console.print()
    console.print(f"Status: [bold]{status}[/bold]")
    console.print()

    if meta:
        table = Table(title="Yearly ingestion metadata", show_header=True, header_style="bold")
        table.add_column("Year", justify="right")
        table.add_column("Status")
        table.add_column("Rows", justify="right")
        table.add_column("SHA256 (8)")
        table.add_column("File")
        for m in meta:
            table.add_row(
                str(m["year"]),
                str(m["status"]),
                f"{int(m['row_count']):,}",
                str(m["sha256"])[:8],
                str(m["source_file"]),
            )
        console.print(table)

    if pending:
        pt = Table(title="Recent pending/failed daily dates", show_header=True, header_style="bold")
        pt.add_column("Date")
        pt.add_column("Status")
        pt.add_column("Error")
        for m in pending:
            pt.add_row(str(m["trade_date"]), str(m["status"]), str(m.get("error") or "")[:60])
        console.print(pt)

    return 0 if status in {"OK", "PARTIAL", "EMPTY"} else 1


def cmd_cvm_ingest(args: argparse.Namespace) -> int:
    settings = load_settings()
    report = ingest_cvm(
        settings,
        years=args.years,
        kinds=args.kinds,
        force=args.force,
    )
    return 1 if report.failed else 0


def cmd_cvm_status(args: argparse.Namespace) -> int:
    settings = load_settings()
    refresh_cvm_views(settings.duckdb_path, settings.canonical_cvm)
    meta = list_cvm_ingestion_metadata(settings.duckdb_path)
    con = connect(settings.duckdb_path, read_only=True)
    try:

        def count(view: str) -> int:
            try:
                row = con.execute(f"SELECT COUNT(*) FROM {view}").fetchone()
                return int(row[0]) if row else 0
            except Exception:  # noqa: BLE001
                return 0

        n_co = count("companies")
        n_fil = count("financial_filings")
        n_lines = count("financial_statement_lines")
        with_avail = 0
        total_lines = n_lines
        multi_ver = 0
        earliest_avail = None
        latest_avail = None
        try:
            pit = con.execute(
                """
                SELECT
                  COUNT(*) FILTER (WHERE available_at IS NOT NULL),
                  COUNT(*),
                  MIN(available_at),
                  MAX(available_at)
                FROM financial_statement_lines
                """
            ).fetchone()
            if pit is not None:
                with_avail = int(pit[0] or 0)
                total_lines = int(pit[1] or 0)
                earliest_avail = pit[2]
                latest_avail = pit[3]
            mv = con.execute(
                """
                SELECT COUNT(*) FROM (
                  SELECT company_id, filing_type, reference_date
                  FROM financial_filings
                  GROUP BY 1,2,3
                  HAVING COUNT(DISTINCT version) > 1
                )
                """
            ).fetchone()
            multi_ver = int(mv[0] or 0) if mv else 0
        except Exception:  # noqa: BLE001
            with_avail, total_lines = 0, n_lines
    finally:
        con.close()

    dfp_years = sorted(int(m["year"]) for m in meta if m.get("kind") == "dfp" and m.get("year"))
    itr_years = sorted(int(m["year"]) for m in meta if m.get("kind") == "itr" and m.get("year"))

    console.print()
    console.print("[bold]B3Fund CVM[/bold]")
    console.print()
    if dfp_years:
        console.print(f"DFP coverage: {dfp_years[0]}–{dfp_years[-1]} ({len(dfp_years)} years)")
    else:
        console.print("DFP coverage: —")
    if itr_years:
        console.print(f"ITR coverage: {itr_years[0]}–{itr_years[-1]} ({len(itr_years)} years)")
    else:
        console.print("ITR coverage: —")
    console.print()
    console.print(f"Companies:              {n_co:,}")
    console.print(f"Filings:                {n_fil:,}")
    console.print(f"Statement lines:        {n_lines:,}")
    console.print(f"Filings with versions>1: {multi_ver:,}")
    console.print(
        f"Lines with available_at: {with_avail:,} / {total_lines:,} "
        f"({(100.0 * with_avail / total_lines) if total_lines else 0:.1f}%)"
    )
    console.print(f"Earliest available_at:  {earliest_avail or '—'}")
    console.print(f"Latest available_at:    {latest_avail or '—'}")
    console.print()
    if meta:
        table = Table(title="CVM source metadata", show_header=True, header_style="bold")
        table.add_column("Kind")
        table.add_column("Year", justify="right")
        table.add_column("Status")
        table.add_column("Filings", justify="right")
        table.add_column("Lines", justify="right")
        table.add_column("SHA256 (8)")
        for m in meta:
            table.add_row(
                str(m["kind"]),
                str(m["year"] or "—"),
                str(m["status"]),
                f"{int(m['row_count_filings'] or 0):,}",
                f"{int(m['row_count_lines'] or 0):,}",
                str(m["sha256"])[:8],
            )
        console.print(table)
    else:
        console.print("No CVM ingestion metadata yet. Run: b3fund cvm ingest")
    console.print()
    console.print("Status: [bold]OK[/bold]" if n_lines > 0 else "Status: [bold]EMPTY[/bold]")
    console.print()
    return 0


def cmd_identity_ingest(args: argparse.Namespace) -> int:
    from b3fund.identity.ingest import ingest_identity

    settings = load_settings()
    report = ingest_identity(settings, force=args.force, years=args.years)
    return 1 if report.listings_mapped == 0 else 0


def cmd_update(args: argparse.Namespace) -> int:
    from b3fund.ops.update import run_update

    settings = load_settings()
    report = run_update(settings, force=args.force, skip_market=args.skip_market)
    return 0 if report.status != "failed" else 1


def cmd_status(args: argparse.Namespace) -> int:
    from b3fund.ops.status import print_status

    print_status(load_settings())
    return 0


def cmd_serve(args: argparse.Namespace) -> int:
    import uvicorn

    from b3fund.api.app import create_app

    settings = load_settings()
    host = args.host or settings.api_host
    port = args.port or settings.api_port
    console.print(f"B3Fund API http://{host}:{port}/v1/docs")
    uvicorn.run(create_app(settings), host=host, port=port, log_level="info")
    return 0


def _fmt_bytes(n: int) -> str:
    x = float(n)
    for unit in ("B", "KB", "MB", "GB"):
        if x < 1024 or unit == "GB":
            return f"{x:,.1f} {unit}" if unit != "B" else f"{int(x)} B"
        x /= 1024
    return f"{n} B"


if __name__ == "__main__":
    sys.exit(main())
