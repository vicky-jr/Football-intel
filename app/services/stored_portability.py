"""Build destination offers from stored observations and independently verified evidence.

This module never guesses event/market/selection identities. Every join is keyed by
provider-native IDs and requires a verified bookmaker source link plus verified
event, market and selection mappings.
"""
from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any

from app.services.settlement_rules import (
    SettlementRuleProfile,
    compare_settlement_profiles,
)


def _normalise_line(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, bool):
        raise ValueError("line must be numeric or null")
    try:
        number = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        if isinstance(value, str) and value.strip():
            return "text:" + " ".join(value.casefold().split())
        raise ValueError("line must be numeric, text or null")
    if not number.is_finite():
        raise ValueError("line must be finite")
    return "0" if number == 0 else format(number.normalize(), "f")


def _timestamp(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        return None
    return parsed.astimezone(timezone.utc)


def _profile_index(
    profiles: list[dict[str, Any]],
) -> dict[tuple[str, str], list[SettlementRuleProfile]]:
    indexed: dict[tuple[str, str], list[SettlementRuleProfile]] = {}
    for raw in profiles:
        try:
            profile = SettlementRuleProfile(**raw)
        except (TypeError, ValueError):
            continue
        key = (
            profile.provider_id.strip().casefold(),
            profile.canonical_market_type_id.strip(),
        )
        indexed.setdefault(key, []).append(profile)
    return indexed


def build_verified_stored_destination_offers(
    *,
    source_bookmaker_id: str,
    destination_bookmaker_id: str,
    source_legs: list[dict[str, Any]],
    snapshots: list[dict[str, Any]],
    verified_source_links: list[dict[str, Any]],
    verified_mappings: list[dict[str, Any]],
    settlement_profiles: list[dict[str, Any]],
    max_age_seconds: int = 900,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Return destination offers supported by stored observations and verified joins."""
    if not isinstance(source_bookmaker_id, str) or not source_bookmaker_id.strip():
        raise ValueError("source_bookmaker_id is required")
    if not isinstance(destination_bookmaker_id, str) or not destination_bookmaker_id.strip():
        raise ValueError("destination_bookmaker_id is required")
    source = source_bookmaker_id.strip().casefold()
    destination = destination_bookmaker_id.strip().casefold()
    if not source or not destination:
        raise ValueError("source and destination bookmaker IDs are required")
    if source == destination:
        raise ValueError("source and destination bookmakers must be different")
    if not 30 <= max_age_seconds <= 86400:
        raise ValueError("max_age_seconds must be between 30 and 86400")
    if not isinstance(source_legs, list) or not 1 <= len(source_legs) <= 100:
        raise ValueError("source_legs must contain between 1 and 100 legs")

    current_value = now or datetime.now(timezone.utc)
    if current_value.tzinfo is None or current_value.utcoffset() is None:
        raise ValueError("now must include a timezone")
    current = current_value.astimezone(timezone.utc)
    links: set[tuple[str, str]] = set()
    for link in verified_source_links:
        if (
            str(link.get("operator_id", "")).strip().casefold() == destination
            and str(link.get("verification_status", "")).casefold() == "verified"
            and link.get("provider_id")
            and link.get("source_book_id")
        ):
            links.add((
                str(link["provider_id"]).strip().casefold(),
                str(link["source_book_id"]).strip(),
            ))

    events: dict[tuple[str, str], dict[str, Any]] = {}
    markets: dict[tuple[str, str, str], dict[str, Any]] = {}
    selections: dict[tuple[str, str, str], dict[str, Any]] = {}
    for item in verified_mappings:
        if str(item.get("verification_status", "")).casefold() != "verified":
            continue
        provider = str(item.get("provider_id", "")).strip().casefold()
        source_id = str(item.get("source_id", "")).strip()
        scope = item.get("scope")
        if not provider or not source_id:
            continue
        if scope == "event" and item.get("parent_source_id") is None:
            events[(provider, source_id)] = item
        elif scope == "market" and item.get("parent_source_id") is None:
            period = str(item.get("source_period") or "").strip().casefold()
            markets[(provider, source_id, period)] = item
        elif scope == "selection" and item.get("parent_source_id"):
            parent = str(item["parent_source_id"]).strip()
            selections[(provider, parent, source_id)] = item

    profile_lookup = _profile_index(settlement_profiles)
    output: list[dict[str, Any]] = []
    counts = {
        "snapshots_considered": len(snapshots),
        "verified_provider_book_links": len(links),
        "markets_considered": 0,
        "selections_considered": 0,
        "offers_built": 0,
        "skipped_unattributed_or_unverified_book": 0,
        "skipped_unverified_identity_mapping": 0,
    }

    for snapshot in snapshots:
        provider = str(snapshot.get("provider", "")).strip().casefold()
        event_id = str(snapshot.get("source_event_id", "")).strip()
        captured_text = snapshot.get("captured_at")
        captured = _timestamp(captured_text)
        event_mapping = events.get((provider, event_id))
        if event_mapping is None:
            counts["skipped_unverified_identity_mapping"] += 1
            continue

        for market in snapshot.get("markets", []):
            counts["markets_considered"] += 1
            source_book_id = str(market.get("source_book_id") or "").strip()
            if not source_book_id or (provider, source_book_id) not in links:
                counts["skipped_unattributed_or_unverified_book"] += 1
                continue

            source_market_id = str(market.get("source_market_id") or "").strip()
            source_period = str(market.get("period") or "").strip().casefold()
            market_mapping = markets.get((provider, source_market_id, source_period))
            if market_mapping is None:
                counts["skipped_unverified_identity_mapping"] += 1
                continue
            if (
                str(event_mapping.get("sport", "")).casefold()
                != str(market_mapping.get("sport", "")).casefold()
            ):
                continue

            observed_line = _normalise_line(market.get("line"))
            mapping_line = _normalise_line(market_mapping.get("line"))
            market_status = str(market.get("status") or "unknown").casefold()

            for selection in market.get("selections", []):
                counts["selections_considered"] += 1
                source_selection_id = str(selection.get("source_selection_id") or "").strip()
                selection_mapping = selections.get((
                    provider, source_market_id, source_selection_id
                ))
                if selection_mapping is None:
                    counts["skipped_unverified_identity_mapping"] += 1
                    continue
                if str(selection_mapping.get("sport", "")).casefold() != str(
                    event_mapping.get("sport", "")
                ).casefold():
                    continue

                canonical_event_id = str(event_mapping.get("canonical_id", ""))
                canonical_market_id = str(market_mapping.get("canonical_id", ""))
                canonical_selection = str(selection_mapping.get("canonical_id", ""))
                canonical_period = str(market_mapping.get("canonical_period") or "").casefold()
                canonical_market_type = canonical_market_id.split("|", 1)[0]

                matching_legs = []
                for leg in source_legs:
                    if not isinstance(leg, dict):
                        continue
                    try:
                        if (
                            str(leg.get("canonical_event_id", "")) != canonical_event_id
                            or str(leg.get("canonical_market_id", "")) != canonical_market_id
                            or str(leg.get("selection_key", "")) != canonical_selection
                            or str(leg.get("market_period", "")).casefold() != canonical_period
                            or _normalise_line(leg.get("line")) != observed_line
                            or (mapping_line is not None and mapping_line != observed_line)
                            or str(leg.get("sport", "")).casefold()
                                != str(event_mapping.get("sport", "")).casefold()
                        ):
                            continue
                    except ValueError:
                        continue
                    matching_legs.append(leg)
                if not matching_legs:
                    continue

                source_profiles = profile_lookup.get((source, canonical_market_type), [])
                destination_profiles = profile_lookup.get((destination, canonical_market_type), [])
                settlement_status = "unknown"
                destination_profile_id = None
                settlement_comparison: dict[str, Any] = {
                    "reason": "missing_or_ambiguous_verified_profiles"
                }
                if (
                    len(source_profiles) == 1
                    and len(destination_profiles) == 1
                    and source_profiles[0].verification_status == "verified"
                    and destination_profiles[0].verification_status == "verified"
                ):
                    settlement_comparison = compare_settlement_profiles(
                        source_profiles[0], destination_profiles[0]
                    )
                    settlement_status = (
                        "comparable" if settlement_comparison["comparable"] else "mismatch"
                    )
                    destination_profile_id = destination_profiles[0].profile_id

                age_seconds = (
                    (current - captured).total_seconds() if captured is not None else None
                )
                if age_seconds is None:
                    freshness_status = "unknown"
                elif age_seconds < 0:
                    freshness_status = "unknown"
                elif age_seconds <= max_age_seconds:
                    freshness_status = "fresh"
                else:
                    freshness_status = "stale"

                odds = selection.get("odds_decimal")
                if isinstance(odds, bool):
                    odds = None
                try:
                    odds_value = float(Decimal(str(odds))) if odds is not None else None
                except (InvalidOperation, TypeError, ValueError):
                    odds_value = None

                for leg in matching_legs:
                    output.append({
                        **leg,
                        "bookmaker_id": destination,
                        "destination_market_id": source_market_id,
                        "destination_selection_id": source_selection_id,
                        "odds_decimal": odds_value,
                        "market_status": market_status,
                        "event_identity_status": "verified",
                        "market_mapping_status": "verified",
                        "settlement_status": settlement_status,
                        "freshness_status": freshness_status,
                        "captured_at": captured_text,
                        "settlement_profile_id": destination_profile_id,
                        "evidence": {
                            "provider_id": provider,
                            "source_event_id": event_id,
                            "source_market_id": source_market_id,
                            "source_selection_id": source_selection_id,
                            "source_book_id": source_book_id,
                            "snapshot_id": snapshot.get("id"),
                            "scan_id": snapshot.get("scan_id"),
                            "source_book_name": market.get("source_book_name"),
                            "market_name": market.get("name"),
                            "selection_name": selection.get("name"),
                            "age_seconds": age_seconds,
                            "settlement_comparison": settlement_comparison,
                            "mapping_ids": {
                                "event": event_mapping.get("mapping_id"),
                                "market": market_mapping.get("mapping_id"),
                                "selection": selection_mapping.get("mapping_id"),
                            },
                        },
                    })
                if len(output) > 5000:
                    break
            if len(output) > 5000:
                break
        if len(output) > 5000:
            break

    truncated = len(output) > 5000
    if truncated:
        output = output[:5000]
    counts["offers_built"] = len(output)
    return {
        "offers": output,
        "counts": counts,
        "data_source": "persisted_provider_market_snapshots",
        "freshness_threshold_seconds": max_age_seconds,
        "offers_truncated": truncated,
        "note": (
            "Only stored observations attributed through verified bookmaker source links "
            "and verified event, market and selection mappings are returned. Settlement "
            "comparability is checked using uniquely matched verified profiles. Snapshot "
            "prices are historical observations, not guaranteed live bookmaker quotes."
        ),
    }
