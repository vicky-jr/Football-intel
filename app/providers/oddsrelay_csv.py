"""Strict offline importer for OddsRelay raw-board CSV exports.

The CSV export is an audit/import format, not a substitute for the authenticated
raw API adapter. Missing provider identifiers or availability fields are kept
missing; this module never invents them.
"""
from __future__ import annotations

import csv
import math
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable, TextIO

REQUIRED_COLUMNS = {
    "last_update", "event_id", "sport_key", "commence_time", "event",
    "market", "outcome", "venue", "side", "price",
}
OPTIONAL_COLUMNS = {"available"}


def _aware_timestamp(value: str, field: str, row_number: int) -> str:
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except (TypeError, ValueError) as exc:
        raise ValueError(f"row {row_number}: {field} must be ISO-8601") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError(f"row {row_number}: {field} must include a timezone")
    return parsed.isoformat()


def _optional_bool(value: str | None) -> bool | None:
    if value is None or not value.strip():
        return None
    normalized = value.strip().lower()
    if normalized in {"true", "1", "yes", "available"}:
        return True
    if normalized in {"false", "0", "no", "unavailable"}:
        return False
    raise ValueError(f"unrecognized availability value: {value!r}")


def _read_rows(source: TextIO) -> list[dict[str, str]]:
    reader = csv.DictReader(source)
    columns = set(reader.fieldnames or [])
    missing = sorted(REQUIRED_COLUMNS - columns)
    if missing:
        raise ValueError("CSV is missing required columns: " + ", ".join(missing))
    return [
        {key: (value or "") for key, value in row.items() if key is not None}
        for row in reader
    ]


def import_oddsrelay_csv(source: TextIO | str | Path) -> dict[str, Any]:
    """Parse a CSV export into event/market/selection groups with audit findings.

    Accepts an open text stream or a filesystem path. Prices are decimal odds.
    Repeated exact price observations are rejected instead of silently deduped.
    """
    if hasattr(source, "read"):
        rows = _read_rows(source)  # type: ignore[arg-type]
    else:
        with Path(source).open("r", encoding="utf-8-sig", newline="") as handle:
            rows = _read_rows(handle)

    if not rows:
        return {
            "provider": "oddsrelay",
            "status": "review",
            "row_count": 0,
            "event_count": 0,
            "market_observation_count": 0,
            "findings": [{"code": "empty_export", "severity": "warning"}],
            "events": [],
        }

    events: dict[str, dict[str, Any]] = {}
    market_groups: dict[tuple[str, str, str, str], dict[str, Any]] = {}
    seen_prices: set[tuple[str, ...]] = set()
    findings: list[dict[str, Any]] = []

    for index, row in enumerate(rows, start=2):
        def required(name: str) -> str:
            value = row.get(name, "").strip()
            if not value:
                raise ValueError(f"row {index}: {name} is required")
            return value

        event_id = required("event_id")
        sport_key = required("sport_key")
        event_name = required("event")
        venue = required("venue")
        market_key = required("market")
        outcome_name = required("outcome")
        side = required("side").lower()
        if side not in {"back", "lay"}:
            raise ValueError(f"row {index}: side must be 'back' or 'lay'")

        last_update = _aware_timestamp(required("last_update"), "last_update", index)
        commence_time = _aware_timestamp(required("commence_time"), "commence_time", index)
        try:
            price = float(required("price"))
        except ValueError as exc:
            raise ValueError(f"row {index}: price must be numeric") from exc
        if not math.isfinite(price) or price <= 1.0:
            raise ValueError(f"row {index}: decimal price must be finite and greater than 1.0")
        available = _optional_bool(row.get("available"))

        event = events.get(event_id)
        event_fields = {
            "source_event_id": event_id,
            "sport_key": sport_key,
            "name": event_name,
            "start_time": commence_time,
        }
        if event is None:
            event = {**event_fields, "markets": []}
            events[event_id] = event
        elif any(event.get(key) != value for key, value in event_fields.items()):
            raise ValueError(f"row {index}: conflicting event metadata for {event_id}")

        group_key = (event_id, venue, market_key, side)
        market = market_groups.get(group_key)
        if market is None:
            market = {
                "source_market_id": market_key,
                "name": market_key,
                "source_book_id": venue,
                "source_book_name": venue,
                "side": side,
                "source_updated_at": last_update,
                "selections": [],
            }
            market_groups[group_key] = market
            event["markets"].append(market)
        elif last_update > market["source_updated_at"]:
            market["source_updated_at"] = last_update

        identity = (event_id, venue, market_key, side, outcome_name, last_update, str(price))
        if identity in seen_prices:
            raise ValueError(f"row {index}: duplicate price observation")
        seen_prices.add(identity)
        market["selections"].append({
            "source_selection_id": None,
            "name": outcome_name,
            "odds_decimal": price,
            "available": available,
        })
        if available is None:
            findings.append({
                "code": "availability_missing",
                "severity": "warning",
                "row": index,
                "message": "CSV does not provide availability; do not infer that the selection is available.",
            })

    status = "review" if findings else "pass"
    return {
        "provider": "oddsrelay",
        "status": status,
        "row_count": len(rows),
        "event_count": len(events),
        "market_observation_count": len(market_groups),
        "selection_count": sum(len(m["selections"]) for m in market_groups.values()),
        "findings": findings,
        "events": list(events.values()),
        "limitations": [
            "CSV export is a snapshot and does not establish current live availability.",
            "Missing native market/selection IDs are preserved as missing, not fabricated.",
            "Availability is unknown when the source cell is empty.",
            "A structurally valid export does not establish commercial redistribution rights.",
        ],
    }
