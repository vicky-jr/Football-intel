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


def _region_records(payload: dict[str, Any]) -> list[dict[str, Any]]:
    rows = payload.get("regions")
    if not isinstance(rows, list):
        return []
    return [item for item in rows if isinstance(item, dict)]


def _raw_coverage_summary(coverage: dict[str, Any]) -> dict[str, Any]:
    products = coverage.get("products")
    if not isinstance(products, dict):
        return {
            "raw_product_present": False,
            "bookmakers_in_key_scope": 0,
            "sports_in_key_scope": [],
            "venue_sport_event_observations": 0,
            "latest_last_seen": None,
        }
    raw = products.get("raw")
    if not isinstance(raw, dict):
        return {
            "raw_product_present": False,
            "bookmakers_in_key_scope": 0,
            "sports_in_key_scope": [],
            "venue_sport_event_observations": 0,
            "latest_last_seen": None,
        }

    bookmakers = raw.get("bookmakers")
    rows = bookmakers if isinstance(bookmakers, list) else []
    sports: set[str] = set()
    event_observations = 0
    last_seen: list[str] = []
    for bookmaker in rows:
        if not isinstance(bookmaker, dict):
            continue
        per_sport = bookmaker.get("sports")
        if not isinstance(per_sport, dict):
            continue
        for sport, details in per_sport.items():
            sports.add(str(sport))
            if isinstance(details, dict):
                count = details.get("events")
                if isinstance(count, int) and not isinstance(count, bool):
                    event_observations += count
                timestamp = details.get("last_seen")
                if isinstance(timestamp, str):
                    last_seen.append(timestamp)
    valid_bookmakers = [
        item for item in rows
        if isinstance(item, dict) and item.get("key")
    ]

    def normalize_name(value: Any) -> str:
        return "".join(character for character in str(value).casefold() if character.isalnum())

    requested = {
        "sportybet": ("sportybet", "sporty bet"),
        "bet9ja": ("bet9ja", "bet 9ja"),
    }
    bookmaker_presence: dict[str, dict[str, Any]] = {}
    for operator_id, aliases in requested.items():
        matches = []
        for bookmaker in valid_bookmakers:
            source_name = bookmaker.get("title") or bookmaker.get("name") or bookmaker.get("key")
            source_key = bookmaker.get("key")
            candidates = {normalize_name(source_name), normalize_name(source_key)}
            if any(normalize_name(alias) in candidates for alias in aliases):
                matches.append({
                    "source_book_id": str(source_key),
                    "source_book_name": str(source_name),
                })
        bookmaker_presence[operator_id] = {
            "status": "observed_in_key_scope" if matches else "not_observed_in_key_scope",
            "matches": matches,
            "interpretation": (
                "A source bookmaker identity was returned in this API key's raw coverage."
                if matches else
                "No matching source identity was returned in this API key's raw coverage. "
                "This does not prove the bookmaker is unsupported by OddsRelay in every "
                "region, product, or plan."
            ),
        }

    return {
        "raw_product_present": True,
        "bookmakers_in_key_scope": len(valid_bookmakers),
        "sports_in_key_scope": sorted(sports),
        "venue_sport_event_observations": event_observations,
        "latest_last_seen": max(last_seen) if last_seen else None,
        "requested_bookmaker_presence": bookmaker_presence,
    }


async def inspect_access(
    region: str = "ng",
    provider: OddsRelayRawProvider | None = None,
) -> dict[str, Any]:
    active_provider = provider or OddsRelayRawProvider(region=region)
    try:
        regions_payload = await active_provider.get_regions()
        usage = await active_provider.get_usage()
        coverage = await active_provider.get_coverage()
        books = await active_provider.list_books()
        catalogue_groups = await active_provider.list_sports()
        region_records = _region_records(regions_payload)
        region_record = next(
            (item for item in region_records if item.get("code") == active_provider.region),
            None,
        )
        coverage_summary = _raw_coverage_summary(coverage)
        regional_bookmaker_directory = [
            {
                "source_book_id": str(item.get("key")),
                "source_book_name": str(item.get("title") or item.get("name") or item.get("key")),
            }
            for item in books
            if isinstance(item, dict) and item.get("key")
        ]
        def normalized(value: Any) -> str:
            return "".join(character for character in str(value).casefold() if character.isalnum())

        target_bookmakers = {"sportybet": ("sportybet", "sporty bet"), "bet9ja": ("bet9ja", "bet 9ja")}
        keyed_rows = (
            coverage.get("products", {}).get("raw", {}).get("bookmakers", [])
            if isinstance(coverage.get("products"), dict)
            and isinstance(coverage.get("products", {}).get("raw"), dict)
            else []
        )
        target_presence = {}
        for target, aliases in target_bookmakers.items():
            regional_matches = [
                row for row in regional_bookmaker_directory
                if normalized(row["source_book_name"]) in {normalized(alias) for alias in aliases}
                or normalized(row["source_book_id"]) in {normalized(alias) for alias in aliases}
            ]
            keyed_matches = []
            for row in keyed_rows if isinstance(keyed_rows, list) else []:
                if not isinstance(row, dict):
                    continue
                source_name = row.get("title") or row.get("name") or row.get("key")
                source_key = row.get("key")
                candidates = {normalized(source_name), normalized(source_key)}
                if any(normalized(alias) in candidates for alias in aliases):
                    keyed_matches.append({
                        "source_book_id": str(source_key),
                        "source_book_name": str(source_name),
                    })
            target_presence[target] = {
                "regional_directory": "listed" if regional_matches else "not_listed",
                "keyed_raw_coverage": "observed" if keyed_matches else "not_observed",
                "regional_matches": regional_matches,
                "keyed_matches": keyed_matches,
                "interpretation": (
                    "Observed in the authenticated key's raw coverage."
                    if keyed_matches else
                    "Not observed in this key's Nigeria raw coverage. This does not prove "
                    "the operator is unavailable in every OddsRelay product or region."
                ),
            }
        return {
            "authenticated": True,
            "provider": active_provider.provider_id,
            "region_requested": active_provider.region,
            "region_in_key_scope": region_record is not None,
            "region_profile": (
                {
                    "code": region_record.get("code"),
                    "name": region_record.get("name"),
                    "requestable": region_record.get("requestable"),
                    "coverage_model": region_record.get("coverage_model"),
                    "matched_coverage": region_record.get("matched_coverage"),
                    "bookmakers_advertised_for_region": region_record.get("bookmakers"),
                    "exchange_available": region_record.get("exchange_available"),
                }
                if region_record else None
            ),
            "regional_bookmakers_discovered": len(books),
            "regional_bookmaker_directory": regional_bookmaker_directory,
            "priority_bookmaker_presence": target_presence,
            "catalogue_sport_groups_discovered": len(catalogue_groups),
            "competition_keys_discovered": len(active_provider._catalogue_by_key),
            "key_scope_raw_coverage": coverage_summary,
            "usage": {
                key: usage.get(key)
                for key in (
                    "plan", "tokens_used", "tokens_remaining",
                    "tokens_limit", "resets_at"
                )
                if key in usage
            },
            "paid_odds_requests_made": False,
            "api_key_printed": False,
            "interpretation": (
                "This check uses free account metadata, provider coverage and discovery "
                "endpoints only. A regional catalogue shows venues the service currently "
                "lists; the keyed raw coverage section is the narrower product/sport "
                "scope returned for this API key. It does not prove every event or market "
                "is covered, or grant commercial display/data rights. A raw-only region "
                "does not provide the matched bookmaker/exchange products."
            ),
        }
    finally:
        await active_provider.close()


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Check OddsRelay key scope without fetching paid odds"
    )
    parser.add_argument(
        "--region", default="ng",
        help="lowercase OddsRelay region code (default: ng)",
    )
    args = parser.parse_args()
    if not os.getenv("ODDSRELAY_API_KEY", "").strip():
        parser.error("ODDSRELAY_API_KEY must be configured as a server environment secret")
    result = asyncio.run(inspect_access(args.region))
    print(json.dumps(result, ensure_ascii=False, indent=2, default=str))


if __name__ == "__main__":
    main()
