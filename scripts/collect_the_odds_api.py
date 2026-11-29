"""Quote then optionally collect one The Odds API v4 sport/date request.

The /v4/sports catalogue is free. A current odds call costs:
    len(regions) * len(featured_markets) credits

No odds are requested unless both --execute-odds-scan and
--confirm-quota-use are supplied. A per-run credit ceiling is required for
execution, and execution fails closed if the current remaining quota is unknown.
Historical odds are not available on the provider's free plan.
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

from app.providers.the_odds_api import (
    FEATURED_MARKETS,
    SUPPORTED_REGIONS,
    TheOddsAPIProvider,
)
from app.providers.registry import ProviderRegistry
from app.services.ingestion import IngestionOrchestrator
from app.services.market_inventory import MarketInventory
from app.services.sqlite_store import SQLiteMarketStore


async def run(
    sport_key: str,
    scan_date: str,
    *,
    regions: str = "eu",
    markets: str = "h2h",
    execute_odds_scan: bool = False,
    confirm_quota_use: bool = False,
    max_estimated_credits: int = 1,
    provider: TheOddsAPIProvider | None = None,
) -> dict[str, Any]:
    if execute_odds_scan and not confirm_quota_use:
        raise ValueError(
            "odds collection requires --confirm-quota-use after reviewing the credit estimate"
        )
    try:
        requested_day = datetime.strptime(scan_date, "%Y-%m-%d").date()
    except ValueError as exc:
        raise ValueError("scan_date must be YYYY-MM-DD") from exc
    today_utc = datetime.now(timezone.utc).date()
    if requested_day < today_utc:
        raise ValueError(
            "This collector only retrieves current/upcoming odds. Completed historical "
            "odds require a paid historical endpoint and are not requested here."
        )
    if max_estimated_credits < 1:
        raise ValueError("max_estimated_credits must be at least 1")

    active_provider = provider or TheOddsAPIProvider(regions=regions, markets=markets)
    try:
        # This call is documented as zero-quota and gives us both the sport
        # catalogue and the current x-requests-remaining header.
        sports = await active_provider.list_sports()
        sport = next(
            (item for item in sports if item.get("id") == sport_key),
            None,
        )
        if sport is None:
            raise ValueError(
                f"sport key {sport_key!r} was not present in the current provider catalogue"
            )

        estimated = active_provider.estimated_credits_per_sport_scan
        quota_before = dict(active_active_provider.client.last_response_metadata)
        preview: dict[str, Any] = {
            "provider": active_active_provider.provider_id,
            "sport_key": sport_key,
            "sport_title": sport.get("name"),
            "scan_date_utc": scan_date,
            "regions": list(active_active_provider.regions),
            "featured_markets": list(active_active_provider.markets),
            "estimated_credits": estimated,
            "quota_before": quota_before,
            "free_sports_catalogue_request": True,
            "odds_request_executed": False,
            "api_key_printed": False,
            "nigeria_supported": False,
            "limitations": [
                "This provider's public regions do not include Nigeria.",
                "One request is made for this sport, selected region set and featured-market set.",
                "Returned bookmaker identities are those observed in this event response only.",
                "Only current/live/upcoming odds are collected; historical odds are paid-only.",
                "The requested markets are only the selected featured market keys, not every market each bookmaker may offer.",
            ],
        }
        if not execute_odds_scan:
            preview["next_step"] = (
                "Review the estimate. To fetch this one sport/date window, supply "
                "--execute-odds-scan --confirm-quota-use and a suitable "
                "--max-estimated-credits ceiling."
            )
            return preview

        if estimated > max_estimated_credits:
            raise ValueError(
                f"estimated cost {estimated} exceeds the explicit per-run ceiling "
                f"{max_estimated_credits}"
            )
        remaining = quota_before.get("requests_remaining")
        if not isinstance(remaining, int):
            raise ValueError(
                "provider did not return x-requests-remaining on the free catalogue "
                "check; odds collection is blocked rather than risking unknown quota"
            )
        if estimated > remaining:
            raise ValueError(
                f"estimated cost {estimated} exceeds remaining quota {remaining}"
            )

        database_path = os.getenv(
            "FOOTBALL_INTEL_DB_PATH", "data/football_intel.sqlite3"
        )
        store = SQLiteMarketStore(database_path)
        orchestrator = IngestionOrchestrator(
            ProviderRegistry([active_provider]),
            MarketInventory(),
            store=store,
            max_concurrency=2,
            max_retries=1,
            retry_delay_seconds=1.0,
        )
        report = await orchestrator.scan(
            active_provider.provider_id,
            scan_date,
            package=(
                "featured:"
                + ",".join(active_provider.markets)
                + ";regions:"
                + ",".join(active_provider.regions)
            ),
            sport_ids={sport_key},
            competition_ids={sport_key},
        )
        quota_after = dict(active_provider.client.last_response_metadata)
        preview.update({
            "odds_request_executed": True,
            "quota_after": quota_after,
            "observed_bookmakers": list(active_provider.observed_books.values()),
            "scan_report": {
                **asdict(report),
                "started_at": report.started_at.isoformat(),
                "completed_at": (
                    report.completed_at.isoformat() if report.completed_at else None
                ),
                "complete": report.complete,
            },
            "database_path": database_path,
        })
        return preview
    finally:
        await active_provider.close()


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Quote or explicitly collect one The Odds API sport/date request"
    )
    parser.add_argument("--sport-key", required=True)
    parser.add_argument(
        "--scan-date",
        default=datetime.now(timezone.utc).date().isoformat(),
        help="UTC date YYYY-MM-DD; must be today or future",
    )
    parser.add_argument(
        "--regions", default="eu",
        help="Comma-separated official bookmaker region keys (default: eu)",
    )
    parser.add_argument(
        "--markets", default="h2h",
        help="Comma-separated featured keys: h2h,spreads,totals,outrights (default: h2h)",
    )
    parser.add_argument(
        "--max-estimated-credits",
        type=int,
        default=1,
        help="Hard per-run credit ceiling; increase deliberately for more regions/markets",
    )
    parser.add_argument(
        "--execute-odds-scan",
        action="store_true",
        help="Actually fetch one token-priced sport odds response",
    )
    parser.add_argument(
        "--confirm-quota-use",
        action="store_true",
        help="Confirm use of the calculated monthly API quota",
    )
    args = parser.parse_args()
    if not os.getenv("THE_ODDS_API_KEY", "").strip():
        parser.error("THE_ODDS_API_KEY must be configured as a server environment secret")
    try:
        result = asyncio.run(run(
            args.sport_key,
            args.scan_date,
            regions=args.regions,
            markets=args.markets,
            execute_odds_scan=args.execute_odds_scan,
            confirm_quota_use=args.confirm_quota_use,
            max_estimated_credits=args.max_estimated_credits,
        ))
    except (ValueError, RuntimeError) as exc:
        parser.error(str(exc))
    print(json.dumps(result, ensure_ascii=False, indent=2, default=str))


if __name__ == "__main__":
    main()
