"""Read The Odds API v4 sports catalogue and current quota without fetching odds.

The /v4/sports endpoint is documented as zero-quota. This command does not
query any bookmaker prices and never puts the API key in a URL.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.providers.the_odds_api import TheOddsAPIClient


async def inspect_access(client: TheOddsAPIClient | None = None) -> dict:
    active_client = client or TheOddsAPIClient()
    try:
        sports = await active_client.list_sports(include_inactive=True)
        return {
            "authenticated": True,
            "provider": "the-odds-api-v4",
            "sports_discovered": len(sports),
            "sport_groups": sorted({
                str(item.get("group"))
                for item in sports if item.get("group")
            }),
            "quota_metadata": dict(active_client.last_response_metadata),
            "odds_requests_made": False,
            "quota_cost_of_this_check": 0,
            "api_key_printed": False,
            "known_regions": ["us", "us2", "uk", "au", "ca", "eu", "fr", "se", "fi"],
            "nigeria_region_available": False,
            "note": (
                "This is a free sports-catalogue check only. It does not confirm "
                "bookmaker-level coverage for a selected sport or fetch odds. The "
                "public region catalogue does not list Nigeria; regional/bookmaker "
                "coverage must be verified in returned event snapshots."
            ),
        }
    finally:
        await active_client.close()


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Check The Odds API credentials and sports catalogue without odds calls"
    )
    args = parser.parse_args()
    if not os.getenv("THE_ODDS_API_KEY", "").strip():
        parser.error("THE_ODDS_API_KEY must be configured as a server environment secret")
    result = asyncio.run(inspect_access())
    print(json.dumps(result, ensure_ascii=False, indent=2, default=str))


if __name__ == "__main__":
    main()
