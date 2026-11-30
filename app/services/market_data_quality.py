"""Deterministic structural quality audit for provider market batches.

This checks input integrity and obvious contradictions; it does not verify that
provider claims are true or that a market is correctly settled.
"""
from __future__ import annotations

import math
from collections import Counter
from datetime import datetime
from typing import Any


def _aware_iso(value: Any) -> bool:
    if not isinstance(value, str) or not value.strip():
        return False
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return False
    return parsed.tzinfo is not None and parsed.utcoffset() is not None


def audit_market_batch(
    *,
    provider_id: str,
    event: dict[str, Any],
    markets: list[dict[str, Any]],
) -> dict[str, Any]:
    """Audit event/market/selection structure and return traceable findings."""
    if not isinstance(provider_id, str) or not provider_id.strip():
        raise ValueError("provider_id is required")
    if not isinstance(event, dict):
        raise ValueError("event must be an object")
    if not isinstance(markets, list):
        raise ValueError("markets must be a list")

    findings: list[dict[str, str]] = []

    def add(code: str, severity: str, path: str, message: str) -> None:
        findings.append({
            "code": code,
            "severity": severity,
            "path": path,
            "message": message,
        })

    if not str(event.get("source_event_id") or "").strip():
        add("event_id_missing", "error", "event.source_event_id",
            "Provider-native event ID is missing.")
    if not str(event.get("sport") or "").strip():
        add("sport_missing", "error", "event.sport",
            "Sport is missing; sport-specific interpretation is unsafe.")
    if not str(event.get("name") or "").strip():
        add("event_name_missing", "warning", "event.name",
            "Event display name is missing.")
    if event.get("start_time") is None:
        add("event_start_missing", "warning", "event.start_time",
            "Event start time is missing.")
    elif not _aware_iso(event.get("start_time")):
        add("event_start_invalid", "error", "event.start_time",
            "Event start time must be a valid timezone-aware ISO-8601 timestamp.")

    if not markets:
        add("markets_empty", "warning", "markets",
            "No markets were supplied; this is not evidence of complete market coverage.")

    market_ids: list[str] = []
    selection_ids_by_market: dict[str, list[str]] = {}
    for mi, market in enumerate(markets):
        path = f"markets[{mi}]"
        if not isinstance(market, dict):
            add("market_not_object", "error", path, "Market entry must be an object.")
            continue

        market_id = str(market.get("source_market_id") or "").strip()
        if not market_id:
            add("market_id_missing", "warning", f"{path}.source_market_id",
                "Provider-native market ID is missing.")
        else:
            market_ids.append(market_id)

        if not str(market.get("name") or "").strip():
            add("market_name_missing", "error", f"{path}.name",
                "Market name is missing.")
        selections = market.get("selections")
        if not isinstance(selections, list):
            add("selections_invalid", "error", f"{path}.selections",
                "Selections must be supplied as a list.")
            continue
        if not selections:
            add("selections_empty", "warning", f"{path}.selections",
                "Market has no selections in this observation.")
            continue

        selection_ids: list[str] = []
        for si, selection in enumerate(selections):
            spath = f"{path}.selections[{si}]"
            if not isinstance(selection, dict):
                add("selection_not_object", "error", spath,
                    "Selection entry must be an object.")
                continue
            selection_id = str(selection.get("source_selection_id") or "").strip()
            if not selection_id:
                add("selection_id_missing", "warning",
                    f"{spath}.source_selection_id",
                    "Provider-native selection ID is missing.")
            else:
                selection_ids.append(selection_id)
            if not str(selection.get("name") or "").strip():
                add("selection_name_missing", "error", f"{spath}.name",
                    "Selection name is missing.")
            odds = selection.get("odds_decimal")
            if odds is None:
                add("odds_missing", "warning", f"{spath}.odds_decimal",
                    "No decimal price was supplied for this selection.")
            elif isinstance(odds, bool) or not isinstance(odds, (int, float)) or not math.isfinite(float(odds)) or float(odds) <= 1.0:
                add("odds_invalid", "error", f"{spath}.odds_decimal",
                    "Decimal odds must be a finite number greater than 1.0.")
        selection_ids_by_market[f"{mi}"] = selection_ids

    for duplicate in sorted(k for k, count in Counter(market_ids).items() if count > 1):
        add("duplicate_market_id", "error", "markets",
            f"Provider-native market ID {duplicate!r} occurs more than once.")
    for market_index, ids in selection_ids_by_market.items():
        for duplicate in sorted(k for k, count in Counter(ids).items() if count > 1):
            add("duplicate_selection_id", "error",
                f"markets[{market_index}].selections",
                f"Provider-native selection ID {duplicate!r} occurs more than once in this market.")

    error_count = sum(item["severity"] == "error" for item in findings)
    warning_count = sum(item["severity"] == "warning" for item in findings)
    return {
        "provider_id": provider_id.strip(),
        "source_event_id": str(event.get("source_event_id") or "").strip() or None,
        "status": "fail" if error_count else ("review" if warning_count else "pass"),
        "safe_for_downstream_processing": error_count == 0 and warning_count == 0,
        "market_count": len(markets),
        "finding_counts": {"error": error_count, "warning": warning_count},
        "findings": findings,
        "limitations": [
            "Structural checks do not prove source authenticity or factual correctness.",
            "No finding of complete coverage can be made from a submitted batch alone.",
            "Market meaning, participant identity and settlement rules require separate verified mappings.",
            "A passing audit is not a prediction or a probability of success.",
        ],
    }
