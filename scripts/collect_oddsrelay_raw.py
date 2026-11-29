"""Quote, then explicitly collect one OddsRelay raw-board competition window.

Discovery and the quote are free. A confirmed raw-board scan consumes the
supplier's token balance. Nothing runs unless --execute-paid-scan is supplied,
and that flag also requires an explicit confirmation of permitted data use.

Example quote:
  ODDSRELAY_API_KEY=... python scripts/collect_oddsrelay_raw.py \
    --competition-key soccer_nigeria_premier --scan-date 2026-11-29

Example execution after quote and terms review:
  ODDSRELAY_API_KEY=... python scripts/collect_oddsrelay_raw.py \
    --competition-key soccer_nigeria_premier --scan-date 2026-11-29 \
    --execute-paid-scan --confirm-authorised-use
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.providers.oddsrelay import OddsRelayRawProvider
from app.providers.registry import ProviderRegistry
from app.services.ingestion import IngestionOrchestrator
from app.services.market_inventory import MarketInventory
from app.services.sqlite_store import SQLiteMarketStore


def _remaining_at_least_cost(quote: dict[str, Any]) -> bool:
    cost = quote.get("cost")
    remaining = quote.get("remaining")
    if isinstance(cost, bool) or not isinstance(cost, (int, float)):
        raise ValueError("OddsRelay quote did not contain a numeric token cost")
    if remaining == "unlimited":
        return True
    if isinstance(remaining, bool) or not isinstance(remaining, (int, float)):
        raise ValueError("OddsRelay quote did not contain a numeric remaining balance")
    return remaining >= cost


async def run(
    competition_key: str,
    scan_date: str,
    *,
    region: str = "ng",
    execute_paid_scan: bool = False,
    confirm_authorised_use: bool = False,
    cursor: str | None = None,
) -> dict[str, Any]:
    if execute_paid_scan and not confirm_authorised_use:
        raise ValueError(
            "paid scan requires --confirm-authorised-use after verifying supplier terms"
        )

    # Quote and execute exactly one page per run. The next cursor is returned
    # for a separately quoted, separately confirmed continuation because every
    # raw page consumes its own token share and cursors expire after five minutes.
    provider = OddsRelayRawProvider(
        region=region, max_pages=1, page_cursor=cursor
    )
    try:
        quote = await provider.quote_raw(competition_key, scan_date, cursor=cursor)
        result: dict[str, Any] = {
            "provider": provider.provider_id,
            "region": region,
            "competition_key": competition_key,
            "scan_date_utc": scan_date,
            "page_cursor_supplied": bool(cursor),
            "quoted_page_limit": provider.page_size,
            "quote": {
                key: quote.get(key)
                for key in ("cost", "remaining", "rate_card")
                if key in quote
            },
            "paid_scan_executed": False,
            "api_key_printed": False,
        }
        if not execute_paid_scan:
            result["next_step"] = (
                "Review the quote and data-use permission. Re-run with "
                "--execute-paid-scan --confirm-authorised-use to collect this one competition."
            )
            return result
        if not _remaining_at_least_cost(quote):
            raise ValueError("quoted cost exceeds the remaining OddsRelay token balance")

        database_path = os.getenv(
            "FOOTBALL_INTEL_DB_PATH", "data/football_intel.sqlite3"
        )
        store = SQLiteMarketStore(database_path)
        orchestrator = IngestionOrchestrator(
            ProviderRegistry([provider]),
            MarketInventory(),
            store=store,
            max_concurrency=2,
            max_retries=2,
            retry_delay_seconds=1.0,
        )
        report = await orchestrator.scan(
            provider.provider_id,
            scan_date,
            package="raw",
            competition_ids={competition_key},
        )
        if not provider.last_raw_pagination_complete:
            report.coverage_warnings.append(
                "Only one quoted raw-board page was collected. Resume promptly with "
                "the returned cursor; OddsRelay cursors expire after 300 seconds."
            )
        result.update({
            "paid_scan_executed": True,
            "pagination_complete": provider.last_raw_pagination_complete,
            "resume_cursor": provider.last_raw_next_cursor,
            "scan_report": {
                **asdict(report),
                "started_at": report.started_at.isoformat(),
                "completed_at": (
                    report.completed_at.isoformat() if report.completed_at else None
                ),
                "complete": report.complete,
            },
            "database_path": database_path,
            "limitations": [
                "Only the selected competition key and UTC date window were scanned.",
                "A raw-board response includes only events with returned bookmaker prices.",
                "A successful scan does not establish complete coverage of all bookmaker markets or regions.",
                "Regional raw odds do not imply access to matched exchange products or proprietary bookmaker games.",
                "Supplier data-use and commercial display rights must be verified separately.",
            ],
        })
        return result
    finally:
        await provider.close()


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Quote and optionally collect one OddsRelay raw-board competition"
    )
    parser.add_argument("--competition-key", required=True)
    parser.add_argument(
        "--scan-date",
        default=datetime.now(timezone.utc).date().isoformat(),
        help="UTC date, YYYY-MM-DD",
    )
    parser.add_argument("--region", default="ng")
    parser.add_argument(
        "--cursor",
        help="Resume the next raw-board page using a cursor returned less than five minutes ago",
    )
    parser.add_argument(
        "--execute-paid-scan",
        action="store_true",
        help="Actually fetch token-priced raw odds after quoting the request",
    )
    parser.add_argument(
        "--confirm-authorised-use",
        action="store_true",
        help="Confirm that supplier terms permit this collection/use",
    )
    args = parser.parse_args()
    if not os.getenv("ODDSRELAY_API_KEY", "").strip():
        parser.error("ODDSRELAY_API_KEY must be configured as a server environment secret")
    try:
        datetime.strptime(args.scan_date, "%Y-%m-%d")
        result = asyncio.run(run(
            args.competition_key,
            args.scan_date,
            region=args.region,
            execute_paid_scan=args.execute_paid_scan,
            confirm_authorised_use=args.confirm_authorised_use,
            cursor=args.cursor,
        ))
    except (ValueError, RuntimeError) as exc:
        parser.error(str(exc))
    print(json.dumps(result, ensure_ascii=False, indent=2, default=str))


if __name__ == "__main__":
    main()
