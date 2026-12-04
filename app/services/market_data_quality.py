"""Deterministic structural quality audit for provider market batches.

This checks input integrity and obvious contradictions; it does not verify that
provider claims are true or that a market is correctly settled.
"""
from __future__ import annotations

import math
from collections import Counter
from datetime import datetime
from typing import Any


def _nonempty_text(value: Any) -> bool:
    """Accept identifiers and labels only as non-empty strings."""
    return isinstance(value, str) and bool(value.strip())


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
    """Audit event/market/selection structure and return traceable findings.

    Market IDs are not globally unique across bookmaker books, so duplicate market
    IDs are intentionally not treated as errors at this flattened batch level.
    Selection IDs are checked only within each individual market observation.
    """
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

    for field, missing_code, invalid_code, severity, message in (
        ("source_event_id", "event_id_missing", "event_id_invalid", "error",
         "Provider-native event ID must be a non-empty string."),
        ("sport", "sport_missing", "sport_invalid", "error",
         "Sport must be a non-empty string; sport-specific interpretation is unsafe."),
        ("name", "event_name_missing", "event_name_invalid", "warning",
         "Event display name must be a non-empty string."),
    ):
        value = event.get(field)
        if value is None or value == "":
            add(missing_code, severity, f"event.{field}", message)
        elif not _nonempty_text(value):
            add(invalid_code, "error", f"event.{field}", message)
    if event.get("start_time") is None:
        add("event_start_missing", "warning", "event.start_time",
            "Event start time is missing.")
    elif not _aware_iso(event.get("start_time")):
        add("event_start_invalid", "error", "event.start_time",
            "Event start time must be a valid timezone-aware ISO-8601 timestamp.")

    if not markets:
        add("markets_empty", "warning", "markets",
            "No markets were supplied; this is not evidence of complete market coverage.")

    selection_ids_by_market: dict[str, list[str]] = {}
    for mi, market in enumerate(markets):
        path = f"markets[{mi}]"
        if not isinstance(market, dict):
            add("market_not_object", "error", path, "Market entry must be an object.")
            continue

        market_id = market.get("source_market_id")
        if market_id is None or market_id == "":
            add("market_id_missing", "warning", f"{path}.source_market_id",
                "Provider-native market ID is missing.")
        elif not _nonempty_text(market_id):
            add("market_id_invalid", "error", f"{path}.source_market_id",
                "Provider-native market ID must be a non-empty string.")

        market_name = market.get("name")
        if market_name is None or market_name == "":
            add("market_name_missing", "error", f"{path}.name",
                "Market name is missing.")
        elif not _nonempty_text(market_name):
            add("market_name_invalid", "error", f"{path}.name",
                "Market name must be a non-empty string.")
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
            selection_id = selection.get("source_selection_id")
            if selection_id is None or selection_id == "":
                add("selection_id_missing", "warning",
                    f"{spath}.source_selection_id",
                    "Provider-native selection ID is missing.")
            elif not _nonempty_text(selection_id):
                add("selection_id_invalid", "error",
                    f"{spath}.source_selection_id",
                    "Provider-native selection ID must be a non-empty string.")
            else:
                selection_ids.append(selection_id.strip())
            selection_name = selection.get("name")
            if selection_name is None or selection_name == "":
                add("selection_name_missing", "error", f"{spath}.name",
                    "Selection name is missing.")
            elif not _nonempty_text(selection_name):
                add("selection_name_invalid", "error", f"{spath}.name",
                    "Selection name must be a non-empty string.")
            odds = selection.get("odds_decimal")
            if odds is None:
                add("odds_missing", "warning", f"{spath}.odds_decimal",
                    "No decimal price was supplied for this selection.")
            elif isinstance(odds, bool) or not isinstance(odds, (int, float)) or not math.isfinite(float(odds)) or float(odds) <= 1.0:
                add("odds_invalid", "error", f"{spath}.odds_decimal",
                    "Decimal odds must be a finite number greater than 1.0.")
        selection_ids_by_market[f"{mi}"] = selection_ids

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


def stored_snapshot_quality(store: Any, snapshot: dict[str, Any], source_event_id: str) -> dict[str, Any]:
    """Resolve the immutable ingestion audit for a stored snapshot.

    Fail closed when the originating scan/audit is unavailable: a snapshot without
    a traceable quality-pass record must not enter selection or fixture workflows.
    """
    scan_id = snapshot.get("scan_id")
    if not isinstance(scan_id, str) or not scan_id.strip():
        return {"status": "missing_audit", "safe_for_downstream_processing": False}
    history_method = getattr(store, "scan_history", None)
    if not callable(history_method):
        return {"status": "audit_store_unavailable", "safe_for_downstream_processing": False}
    exact_lookup = getattr(store, "scan_by_id", None)
    if callable(exact_lookup):
        scan = exact_lookup(scan_id)
    else:
        # Compatibility for lightweight test stores and older store adapters.
        scans = history_method(limit=500)
        scan = next((item for item in scans if item.get("scan_id") == scan_id), None)
    if not scan:
        return {"status": "originating_scan_not_found", "safe_for_downstream_processing": False}
    report = scan.get("report") if isinstance(scan.get("report"), dict) else {}
    audits = report.get("data_quality_audits")
    if not isinstance(audits, list):
        return {"status": "audit_record_missing", "safe_for_downstream_processing": False}
    audit = next((
        item for item in audits
        if isinstance(item, dict) and item.get("source_event_id") == source_event_id
    ), None)
    if not audit:
        return {"status": "event_audit_not_found", "safe_for_downstream_processing": False}
    safe = audit.get("safe_for_downstream_processing") is True and audit.get("status") == "pass"
    return {
        "status": audit.get("status", "unknown") if safe else "quality_gate_blocked",
        "safe_for_downstream_processing": safe,
        "finding_counts": audit.get("finding_counts", {}),
        "findings": audit.get("findings", []),
        "scan_id": scan_id,
    }
