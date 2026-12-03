"""Explicit review and confirmation of a market/selection from stored evidence.

Preview is read-only. Confirmation rechecks the newest stored snapshot and resolves
native IDs only through the verified mapping registry. No bookmaker code is generated.
"""
from __future__ import annotations

from datetime import datetime, timezone
import math
from typing import Any

from app.services.selection_drafts import resolve_confirmed_native_selections
from app.services.market_data_quality import stored_snapshot_quality


def _freshness(
    captured_value: Any, *, now: datetime, max_snapshot_age_seconds: int
) -> tuple[int | None, str, str | None]:
    if not isinstance(captured_value, str) or not captured_value.strip():
        return None, "unknown", None
    try:
        captured = datetime.fromisoformat(captured_value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None, "unknown", None
    if captured.tzinfo is None or captured.utcoffset() is None:
        return None, "unknown", None
    age = (now - captured.astimezone(timezone.utc)).total_seconds()
    if age < -30:
        return round(age), "future_timestamp", captured.astimezone(timezone.utc).isoformat()
    # Small negative ages can occur when the capture and API host clocks differ slightly.
    age_seconds = max(0, round(age))
    freshness = "fresh" if age <= max_snapshot_age_seconds else "stale"
    return age_seconds, freshness, captured.astimezone(timezone.utc).isoformat()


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
    """Return a read-only preview of one exact native selection from the latest snapshot."""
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
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None or current.utcoffset() is None:
        raise ValueError("now must include a timezone")
    current = current.astimezone(timezone.utc)

    provider = provider_id.strip()
    event_id = source_event_id.strip()
    market_id = source_market_id.strip()
    selection_id = source_selection_id.strip()
    book_id = source_book_id.strip() if source_book_id is not None else None
    snapshots = store.snapshots_for_event(provider, event_id, limit=1)
    if not snapshots:
        return {
            "status": "no_stored_market_snapshot",
            "selection": None,
            "next_step": "Run an authorised provider scan for this event before reviewing a selection.",
        }

    snapshot = snapshots[0]
    quality = stored_snapshot_quality(store, snapshot, event_id)
    if not quality.get("safe_for_downstream_processing"):
        return {
            "status": "blocked_market_data_quality",
            "selection": None,
            "quality_audit": quality,
            "canonical_resolution": "not_attempted",
            "booking_code_generation": {"status": "not_available", "destination_booking_code": None},
            "bet_placement": "not_supported",
            "next_step": "Do not use this snapshot. Run a new provider scan and require a recorded structural quality pass before reviewing selections.",
        }
    age_seconds, freshness, normalized_capture = _freshness(
        snapshot.get("captured_at"),
        now=current,
        max_snapshot_age_seconds=max_snapshot_age_seconds,
    )
    market_matches = [
        market for market in snapshot.get("markets", [])
        if isinstance(market, dict)
        and market.get("source_market_id") == market_id
        and (book_id is None or market.get("source_book_id") == book_id)
    ]
    if len(market_matches) != 1:
        return {
            "status": "market_not_found" if not market_matches else "ambiguous_market_identity",
            "selection": None,
            "matching_market_count": len(market_matches),
            "snapshot_freshness": freshness,
            "snapshot_age_seconds": age_seconds,
            "next_step": "Choose an exact provider market and bookmaker identity from the latest stored fixture evidence.",
        }

    market = market_matches[0]
    selection_matches = [
        selection for selection in market.get("selections", [])
        if isinstance(selection, dict)
        and selection.get("source_selection_id") == selection_id
    ]
    if len(selection_matches) != 1:
        return {
            "status": "selection_not_found" if not selection_matches else "ambiguous_selection_identity",
            "selection": None,
            "matching_selection_count": len(selection_matches),
            "snapshot_freshness": freshness,
            "snapshot_age_seconds": age_seconds,
            "next_step": "Choose an exact provider-native selection ID from this market's latest snapshot.",
        }

    selected = selection_matches[0]
    odds = selected.get("odds_decimal")
    try:
        normalized_odds = float(odds)
    except (TypeError, ValueError, OverflowError):
        normalized_odds = None
    if (
        isinstance(odds, bool)
        or normalized_odds is None
        or not math.isfinite(normalized_odds)
        or normalized_odds <= 1
    ):
        normalized_odds = None
    market_status = str(market.get("status") or "unknown").casefold()
    selectable = (
        market_status in {"active", "open"}
        and freshness == "fresh"
        and normalized_odds is not None
    )
    return {
        "status": "selection_review_ready" if selectable else "selection_found_with_restrictions",
        "review_status": "awaiting_user_confirmation",
        "selection": {
            "provider_id": provider,
            "source_event_id": event_id,
            "source_market_id": market_id,
            "source_selection_id": selection_id,
            "source_book_id": market.get("source_book_id"),
            "source_book_name": market.get("source_book_name"),
            "market_name": market.get("name"),
            "market_period": market.get("period"),
            "market_line": market.get("line"),
            "market_status": market.get("status"),
            "selection_name": selected.get("name"),
            "odds_decimal": normalized_odds,
            "snapshot_scan_id": snapshot.get("scan_id"),
            "snapshot_captured_at": normalized_capture or snapshot.get("captured_at"),
            "snapshot_age_seconds": age_seconds,
            "snapshot_freshness": freshness,
            "classified_market": bool(market.get("classified", False)),
            "selectable_for_next_step": selectable,
        },
        "canonical_resolution": "not_attempted",
        "mapping_verification": "still_required",
        "quality_audit": quality,
        "next_step": (
            "Ask the user to confirm this exact event, bookmaker, market and selection; then resolve the provider-native IDs through verified mappings."
            if selectable else
            "Do not confirm or price this selection yet. Refresh the snapshot or review the market status, timestamp and quote."
        ),
        "safety_note": "This is a stored observation, not a live quote, canonical mapping, bookmaker booking code or bet placement.",
    }


def confirm_stored_market_selection(
    *,
    store: Any,
    mapping_registry: Any,
    provider_id: str,
    source_event_id: str,
    source_market_id: str,
    source_selection_id: str,
    source_book_id: str,
    user_confirmed: bool,
    max_snapshot_age_seconds: int = 900,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Recheck one exact fresh selection, then resolve it after explicit confirmation."""
    if not isinstance(user_confirmed, bool):
        raise ValueError("user_confirmed must be a boolean")
    if not isinstance(source_book_id, str) or not source_book_id.strip():
        raise ValueError("source_book_id is required for confirmation")
    preview = preview_stored_market_selection(
        store=store,
        provider_id=provider_id,
        source_event_id=source_event_id,
        source_market_id=source_market_id,
        source_selection_id=source_selection_id,
        source_book_id=source_book_id,
        max_snapshot_age_seconds=max_snapshot_age_seconds,
        now=now,
    )
    if preview.get("status") != "selection_review_ready":
        return {
            "status": "blocked_latest_snapshot_recheck",
            "preview": preview,
            "canonical_leg": None,
            "booking_code_generation": {
                "status": "not_available",
                "destination_booking_code": None,
            },
            "bet_placement": "not_supported",
        }
    if not user_confirmed:
        return {
            "status": "awaiting_user_confirmation",
            "preview": preview,
            "canonical_leg": None,
            "booking_code_generation": {
                "status": "not_available",
                "destination_booking_code": None,
            },
            "bet_placement": "not_supported",
        }

    selected = preview["selection"]
    sport = store.event_sport(selected["provider_id"], selected["source_event_id"])
    if not isinstance(sport, str) or not sport.strip():
        return {
            "status": "blocked_event_sport_unavailable",
            "preview": preview,
            "canonical_leg": None,
            "booking_code_generation": {
                "status": "not_available",
                "destination_booking_code": None,
            },
            "bet_placement": "not_supported",
        }
    period = selected.get("market_period")
    if not isinstance(period, str) or not period.strip():
        return {
            "status": "blocked_source_period_unavailable",
            "preview": preview,
            "canonical_leg": None,
            "booking_code_generation": {
                "status": "not_available",
                "destination_booking_code": None,
            },
            "bet_placement": "not_supported",
        }

    resolution = resolve_confirmed_native_selections(
        [{
            "user_confirmed": True,
            "provider_id": selected["provider_id"],
            "source_event_id": selected["source_event_id"],
            "source_market_id": selected["source_market_id"],
            "source_selection_id": selected["source_selection_id"],
            "sport": sport.strip(),
            "source_period": period.strip(),
            "line": selected.get("market_line"),
            "selection_name": selected.get("selection_name"),
        }],
        mapping_registry=mapping_registry,
    )
    resolved = resolution.get("status") == "ready_for_destination_offer_check"
    return {
        "status": "ready_for_destination_offer_check" if resolved else "blocked_mapping_review",
        "preview": preview,
        "resolution": resolution,
        "canonical_leg": resolution["canonical_legs"][0] if resolved else None,
        "booking_code_generation": {
            "status": "not_available",
            "destination_booking_code": None,
        },
        "bet_placement": "not_supported",
        "next_step": (
            "Check verified destination offers, settlement comparability and current prices."
            if resolved else
            "Have the provider event, market and selection mappings reviewed before proceeding."
        ),
    }



def confirm_stored_market_selections(
    *,
    store: Any,
    mapping_registry: Any,
    selections: list[dict[str, Any]],
    max_snapshot_age_seconds: int = 900,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Recheck and resolve a complete slip atomically; never return partial canonical legs."""
    if not isinstance(selections, list) or not 1 <= len(selections) <= 100:
        raise ValueError("selections must contain between 1 and 100 items")
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None or current.utcoffset() is None:
        raise ValueError("now must include a timezone")
    current = current.astimezone(timezone.utc)

    reviewed: list[dict[str, Any]] = []
    resolution_inputs: list[dict[str, Any]] = []
    identities: set[tuple[str, str, str, str, str]] = set()
    blocked = False
    awaiting_confirmation = False

    for index, item in enumerate(selections, 1):
        if not isinstance(item, dict):
            raise ValueError(f"selections[{index - 1}] must be an object")
        confirmed = item.get("user_confirmed", False)
        if not isinstance(confirmed, bool):
            raise ValueError(f"selections[{index - 1}].user_confirmed must be a boolean")
        identity_values = (
            item.get("provider_id"),
            item.get("source_event_id"),
            item.get("source_book_id"),
            item.get("source_market_id"),
            item.get("source_selection_id"),
        )
        identity = tuple(
            value.strip() if isinstance(value, str) else ""
            for value in identity_values
        )
        if any(not value for value in identity):
            raise ValueError(
                f"selections[{index - 1}] requires provider_id, source_event_id, "
                "source_book_id, source_market_id and source_selection_id"
            )
        if any(len(value) > 300 for value in identity):
            raise ValueError(f"selections[{index - 1}] contains an ID longer than 300 characters")
        if identity in identities:
            raise ValueError(f"selections[{index - 1}] duplicates an earlier selection")
        identities.add(identity)

        preview = preview_stored_market_selection(
            store=store,
            provider_id=identity[0],
            source_event_id=identity[1],
            source_book_id=identity[2],
            source_market_id=identity[3],
            source_selection_id=identity[4],
            max_snapshot_age_seconds=max_snapshot_age_seconds,
            now=current,
        )
        leg_status = preview.get("status")
        if leg_status != "selection_review_ready":
            blocked = True
        elif not confirmed:
            awaiting_confirmation = True

        sport = store.event_sport(identity[0], identity[1]) if leg_status == "selection_review_ready" else None
        period = (
            preview.get("selection", {}).get("market_period")
            if leg_status == "selection_review_ready" else None
        )
        if leg_status == "selection_review_ready" and confirmed:
            if not isinstance(sport, str) or not sport.strip():
                leg_status = "blocked_event_sport_unavailable"
                blocked = True
            elif not isinstance(period, str) or not period.strip():
                leg_status = "blocked_source_period_unavailable"
                blocked = True
            else:
                resolution_inputs.append({
                    "user_confirmed": True,
                    "provider_id": identity[0],
                    "source_event_id": identity[1],
                    "source_market_id": identity[3],
                    "source_selection_id": identity[4],
                    "sport": sport.strip(),
                    "source_period": period.strip(),
                    "line": preview["selection"].get("market_line"),
                    "selection_name": preview["selection"].get("selection_name"),
                })
        reviewed.append({
            "leg_number": index,
            "status": (
                "awaiting_user_confirmation"
                if leg_status == "selection_review_ready" and not confirmed
                else leg_status
            ),
            "preview": preview,
            "canonical_leg": None,
        })

    common = {
        "selection_count": len(selections),
        "legs": reviewed,
        "canonical_legs": None,
        "booking_code_generation": {
            "status": "not_available",
            "destination_booking_code": None,
        },
        "bet_placement": "not_supported",
    }
    if blocked:
        return {
            **common,
            "status": "blocked_selection_review",
            "next_step": "Correct every blocked leg, refresh its source snapshot if needed, then review the complete slip again.",
        }
    if awaiting_confirmation or len(resolution_inputs) != len(selections):
        return {
            **common,
            "status": "awaiting_user_confirmation",
            "next_step": "Confirm every displayed event, bookmaker, market, period, line and selection before resolving the complete slip.",
        }

    resolution = resolve_confirmed_native_selections(
        resolution_inputs,
        mapping_registry=mapping_registry,
    )
    mapping_legs = resolution.get("legs", [])
    for index, mapped in enumerate(mapping_legs):
        reviewed[index]["mapping_status"] = mapped.get("mapping_status")
        reviewed[index]["status"] = mapped.get("status", "resolution_failed")
        reviewed[index]["canonical_leg"] = mapped.get("canonical_leg")
    resolved = (
        resolution.get("status") == "ready_for_destination_offer_check"
        and isinstance(resolution.get("canonical_legs"), list)
        and len(resolution["canonical_legs"]) == len(selections)
    )
    return {
        **common,
        "status": "ready_for_destination_offer_check" if resolved else "blocked_mapping_review",
        "resolution": resolution,
        "canonical_legs": resolution["canonical_legs"] if resolved else None,
        "next_step": (
            "Run the complete canonical slip through destination-offer, settlement and freshness checks."
            if resolved else
            "Review all provider-native event, market and selection mappings; no partial slip was returned."
        ),
    }
