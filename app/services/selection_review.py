"""Explicit review of a market/selection from a stored fixture snapshot.

This is a read-only preview. It never confirms the user's choice, creates mappings,
or treats a historical quote as a live offer.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any


def preview_stored_market_selection(
    *,
    store: Any,
    provider_id: str,
    source_event_id: str,
    source_market_id: str,
    source_selection_id: str,
    source_book_id: str | None = None,
    max_snapshot_age_seconds: int = 900,
    now: datetime | None = None,
) -> dict[str, Any]:
    required = {
        "provider_id": provider_id,
        "source_event_id": source_event_id,
        "source_market_id": source_market_id,
        "source_selection_id": source_selection_id,
    }
    for field, value in required.items():
        if not isinstance(value, str) or not value.strip() or len(value.strip()) > 300:
            raise ValueError(f"{field} is required and must be at most 300 characters")
    if source_book_id is not None and (
        not isinstance(source_book_id, str) or not source_book_id.strip()
        or len(source_book_id.strip()) > 300
    ):
        raise ValueError("source_book_id must be non-empty text when supplied")
    if isinstance(max_snapshot_age_seconds, bool) or not isinstance(max_snapshot_age_seconds, int):
        raise ValueError("max_snapshot_age_seconds must be an integer")
    if not 30 <= max_snapshot_age_seconds <= 86400:
        raise ValueError("max_snapshot_age_seconds must be between 30 and 86400")

    snapshots = store.snapshots_for_event(provider_id.strip(), source_event_id.strip(), limit=1)
    if not snapshots:
        return {
            "status": "no_stored_market_snapshot",
            "selection": None,
            "next_step": "Run an authorised provider scan for this event before reviewing a selection.",
        }

    snapshot = snapshots[0]
    captured_at = datetime.fromisoformat(str(snapshot["captured_at"]).replace("Z", "+00:00"))
    if captured_at.tzinfo is None or captured_at.utcoffset() is None:
        age_seconds = None
        freshness = "unknown"
    else:
        current = now or datetime.now(timezone.utc)
        if current.tzinfo is None or current.utcoffset() is None:
            raise ValueError("now must include a timezone")
        age_seconds = max(0, int((current.astimezone(timezone.utc) - captured_at.astimezone(timezone.utc)).total_seconds()))
        freshness = "fresh" if age_seconds <= max_snapshot_age_seconds else "stale"

    market_matches = [
        market for market in snapshot.get("markets", [])
        if isinstance(market, dict)
        and market.get("source_market_id") == source_market_id.strip()
        and (source_book_id is None or market.get("source_book_id") == source_book_id.strip())
    ]
    if len(market_matches) != 1:
        return {
            "status": "market_not_found" if not market_matches else "ambiguous_market_identity",
            "selection": None,
            "matching_market_count": len(market_matches),
            "next_step": "Choose an exact provider market and bookmaker identity from the stored fixture evidence.",
        }

    market = market_matches[0]
    selection_matches = [
        selection for selection in market.get("selections", [])
        if isinstance(selection, dict)
        and selection.get("source_selection_id") == source_selection_id.strip()
    ]
    if len(selection_matches) != 1:
        return {
            "status": "selection_not_found" if not selection_matches else "ambiguous_selection_identity",
            "selection": None,
            "matching_selection_count": len(selection_matches),
            "next_step": "Choose an exact provider-native selection ID from this market.",
        }

    selected = selection_matches[0]
    odds = selected.get("odds_decimal")
    if isinstance(odds, bool) or not isinstance(odds, (int, float)) or odds <= 1:
        odds = None
    market_status = str(market.get("status") or "unknown").casefold()
    selectable = market_status in {"active", "open"} and freshness == "fresh" and odds is not None
    return {
        "status": "selection_review_ready" if selectable else "selection_found_with_restrictions",
        "review_status": "awaiting_user_confirmation",
        "selection": {
            "provider_id": provider_id.strip(),
            "source_event_id": source_event_id.strip(),
            "source_market_id": source_market_id.strip(),
            "source_selection_id": source_selection_id.strip(),
            "source_book_id": market.get("source_book_id"),
            "source_book_name": market.get("source_book_name"),
            "market_name": market.get("name"),
            "market_period": market.get("period"),
            "market_line": market.get("line"),
            "market_status": market.get("status"),
            "selection_name": selected.get("name"),
            "odds_decimal": odds,
            "snapshot_scan_id": snapshot.get("scan_id"),
            "snapshot_captured_at": snapshot.get("captured_at"),
            "snapshot_age_seconds": age_seconds,
            "snapshot_freshness": freshness,
            "classified_market": bool(market.get("classified", False)),
            "selectable_for_next_step": selectable,
        },
        "canonical_resolution": "not_attempted",
        "mapping_verification": "still_required",
        "next_step": (
            "Ask the user to confirm this exact event, bookmaker, market and selection; then resolve the provider-native IDs through verified mappings."
            if selectable else
            "Do not confirm or price this selection yet. Refresh the snapshot or review the market status and quote."
        ),
        "safety_note": "This is a read-only preview of a stored observation, not a live quote, canonical mapping, bookmaker booking code or bet placement.",
    }
