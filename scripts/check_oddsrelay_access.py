"""Verify OddsRelay account scope using free discovery/metadata endpoints only.

Usage:
  ODDSRELAY_API_KEY=... python scripts/check_oddsrelay_access.py --region ng

This script never calls an odds board and therefore never spends feed tokens.
The API key is read only from the process environment and is never printed.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.providers.oddsrelay import OddsRelayRawProvider


def _region_codes(payload: dict[str, Any]) -> list[str]:
    rows = payload.get("regions")
    if isinstance(rows, list):
        return sorted({
            str(item.get("code") or item.get("key") or item.get("region"))
            for item in rows if isinstance(item, dict)
            and (item.get("code") or item.get("key") or item.get("region"))
        })
    if isinstance(rows, dict):
        return sorted(str(key) for key in rows)
    data = payload.get("data")
    if isinstance(data, list):
        return sorted({
            str(item.get("code") or item.get("key") or item.get("region"))
            for item in data if isinstance(item, dict)
            and (item.get("code") or item.get("key") or item.get("region"))
        })
    return []


async def inspect_access(region: str = "ng") -> dict[str, Any]:
    provider = OddsRelayRawProvider(region=region)
    try:
        regions = await provider.get_regions()
        usage = await provider.get_usage()
        coverage = await provider.get_coverage()
        books = await provider.list_books()
        sports = await provider.list_sports()
        available_regions = _region_codes(regions)
        return {
            "authenticated": True,
            "provider": provider.provider_id,
            "region_requested": provider.region,
            "region_in_key_scope": provider.region in available_regions,
            "regions_in_key_scope": available_regions,
            "bookmakers_discovered": len(books),
            "sports_and_competitions_discovered": len(sports),
            "coverage_response_received": isinstance(coverage, dict),
            "usage": {
                key: usage.get(key)
                for key in ("plan", "tokens_used", "tokens_remaining", "tokens_limit", "resets_at")
                if key in usage
            },
            "paid_odds_requests_made": False,
            "api_key_printed": False,
            "interpretation": (
                "This check uses free account metadata and discovery endpoints only. "
                "It does not prove event-level price coverage, commercial display rights, "
                "or permission to use trial data in a public/business product. "
                "Run a separately quoted raw-board pilot only after confirming the provider terms."
            ),
        }
    finally:
        await provider.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Check OddsRelay key scope without fetching paid odds")
    parser.add_argument("--region", default="ng", help="lowercase OddsRelay region code (default: ng)")
    args = parser.parse_args()
    if not os.getenv("ODDSRELAY_API_KEY", "").strip():
        parser.error("ODDSRELAY_API_KEY must be configured as a server environment secret")
    result = asyncio.run(inspect_access(args.region))
    print(json.dumps(result, ensure_ascii=False, indent=2, default=str))


if __name__ == "__main__":
    main()
