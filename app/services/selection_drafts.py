"""Conservative structured drafts and confirmed native-leg resolution.

The note parser accepts an explicit pipe-delimited grammar. It never infers teams,
markets, selections or lines from an unstructured sentence. Native IDs are resolved
only when the user explicitly confirms the candidate and the mapping registry reports
verified event, market and selection mappings.
"""
from __future__ import annotations

import hashlib
import re
from decimal import Decimal, InvalidOperation
from typing import Any
from uuid import uuid4


def _decimal_odds(value: str) -> float:
    try:
        number = Decimal(value.strip())
    except (InvalidOperation, ValueError) as exc:
        raise ValueError("odds must be a decimal number greater than 1") from exc
    if not number.is_finite() or number <= 1:
        raise ValueError("odds must be a finite decimal number greater than 1")
    return float(number)


def parse_selection_drafts(extracted_text: str) -> dict[str, Any]:
    """Parse rows: event | market | selection | odds [| period]."""
    if not isinstance(extracted_text, str) or not extracted_text.strip():
        raise ValueError("extracted_text is required")
    if len(extracted_text) > 100_000:
        raise ValueError("extracted_text exceeds the 100000-character limit")

    drafts: list[dict[str, Any]] = []
    unresolved: list[dict[str, Any]] = []
    for line_number, raw in enumerate(extracted_text.splitlines(), 1):
        line = raw.strip()
        if not line:
            continue
        columns = [part.strip() for part in line.split("|")]
        if len(columns) in {4, 5} and all(columns[:3]):
            try:
                odds = _decimal_odds(columns[3])
            except ValueError as exc:
                unresolved.append({
                    "source_line_number": line_number,
                    "raw_text": line,
                    "reason": str(exc),
                })
                continue
            period = columns[4] if len(columns) == 5 and columns[4] else None
            drafts.append({
                "draft_id": str(uuid4()),
                "source_line_number": line_number,
                "raw_text": line,
                "event_description": columns[0],
                "market_description": columns[1],
                "selection_description": columns[2],
                "odds_decimal": odds,
                "period_description": period,
                "status": "awaiting_user_confirmation",
                "unresolved_fields": [],
                "canonical_event_id": None,
                "canonical_market_id": None,
                "selection_key": None,
            })
            continue

        # Do not promote a simple selection/odds line into a fixture or market guess.
        unresolved.append({
            "source_line_number": line_number,
            "raw_text": line,
            "reason": "expected_event_pipe_market_pipe_selection_pipe_odds_optional_period",
            "needs_user_clarification": True,
        })

    status = (
        "drafts_and_unresolved_lines"
        if drafts and unresolved
        else "drafts_awaiting_confirmation"
        if drafts
        else "no_structured_drafts"
    )
    return {
        "status": status,
        "source_sha256": hashlib.sha256(extracted_text.encode("utf-8")).hexdigest(),
        "grammar": "event | market | selection | decimal_odds [| period]",
        "draft_count": len(drafts),
        "drafts": drafts,
        "unresolved_lines": unresolved,
        "safety_note": (
            "Draft fields are extracted from explicit columns only. No fixture or market "
            "is verified, no selection is automatically confirmed, and odds may be stale "
            "or user-supplied. Confirm each row against the intended event and bookmaker."
        ),
    }


def resolve_confirmed_native_selections(
    selections: list[dict[str, Any]],
    *,
    mapping_registry: Any,
) -> dict[str, Any]:
    """Resolve user-confirmed provider-native IDs; expose canonical legs only if all pass."""
    if not isinstance(selections, list) or not 1 <= len(selections) <= 100:
        raise ValueError("selections must contain between 1 and 100 items")

    required = (
        "provider_id", "source_event_id", "source_market_id",
        "source_selection_id", "sport", "source_period",
    )
    results: list[dict[str, Any]] = []
    canonical_legs: list[dict[str, Any]] = []
    all_resolved = True

    for index, item in enumerate(selections, 1):
        if not isinstance(item, dict):
            raise ValueError(f"selections[{index - 1}] must be an object")
        if item.get("user_confirmed") is not True:
            all_resolved = False
            results.append({
                "leg_number": index,
                "status": "awaiting_user_confirmation",
                "canonical_leg": None,
            })
            continue

        values: dict[str, str] = {}
        for field in required:
            value = item.get(field)
            if not isinstance(value, str) or not value.strip() or len(value.strip()) > 300:
                raise ValueError(f"selections[{index - 1}].{field} is required")
            values[field] = value.strip()

        resolution = mapping_registry.resolve_native_leg(
            **values,
            line=item.get("line"),
            selection_name=item.get("selection_name"),
        )
        canonical = resolution.get("canonical_leg")
        if resolution.get("status") != "resolved" or not isinstance(canonical, dict):
            all_resolved = False
            results.append({
                "leg_number": index,
                "status": resolution.get("status", "resolution_failed"),
                "mapping_status": resolution.get("mapping_status"),
                "mapping_ids": resolution.get("mapping_ids"),
                "canonical_leg": None,
            })
            continue

        canonical_legs.append(canonical)
        results.append({
            "leg_number": index,
            "status": "resolved",
            "mapping_status": resolution.get("mapping_status"),
            "mapping_ids": resolution.get("mapping_ids"),
            "canonical_leg": canonical,
        })

    return {
        "status": "ready_for_destination_offer_check" if all_resolved and len(canonical_legs) == len(selections)
                  else "blocked_requires_confirmation_or_mapping_review",
        "selection_count": len(selections),
        "resolved_count": len(canonical_legs),
        "legs": results,
        # All-or-nothing: never return a partial consolidated slip.
        "canonical_legs": canonical_legs if all_resolved and len(canonical_legs) == len(selections) else None,
        "next_step": (
            "Use the canonical legs with the stored destination portability check."
            if all_resolved and len(canonical_legs) == len(selections)
            else "Correct or confirm every row and resolve all provider IDs through reviewed mappings before destination matching."
        ),
        "booking_code_generation": {
            "status": "not_available",
            "destination_booking_code": None,
        },
        "bet_placement": "not_supported",
    }
