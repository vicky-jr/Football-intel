"""End-to-end, verification-gated bookmaker booking-code conversion.

The source code is never stored or echoed. Decoding and encoding occur only through
reviewed, authorised bookmaker-specific adapters. Every source leg must resolve through
verified mappings and pass destination offer/settlement/freshness checks. A generated
code remains pending bookmaker-side validation.
"""
from __future__ import annotations

import re
from typing import Any, Callable

from app.services.bet_slip_portability import plan_bookmaker_portability

_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


def _metadata(registry: Any, operator_id: str) -> dict[str, Any] | None:
    key = operator_id.strip().casefold()
    return next((item for item in registry.list_adapters()
                 if str(item.get("operator_id", "")).casefold() == key), None)


def _required_text(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > 300:
        raise ValueError(f"{field} must be non-empty text of at most 300 characters")
    return value.strip()


def convert_booking_code(
    *,
    source_operator_id: str,
    destination_operator_id: str,
    source_booking_code: str,
    adapter_registry: Any,
    mapping_registry: Any,
    destination_offer_loader: Callable[[list[dict[str, Any]]], dict[str, Any]],
    stake: float | int | str | None = None,
) -> dict[str, Any]:
    """Decode, resolve, re-price and encode only when every gate passes."""
    source = _required_text(source_operator_id, "source_operator_id").casefold()
    destination = _required_text(destination_operator_id, "destination_operator_id").casefold()
    if source == destination:
        raise ValueError("source and destination operators must be different")
    if not isinstance(source_booking_code, str) or not source_booking_code.strip():
        raise ValueError("source_booking_code is required")
    if len(source_booking_code) > 8192:
        raise ValueError("source_booking_code exceeds the 8192-character limit")
    clean_code = source_booking_code.strip()
    if _CONTROL.search(clean_code):
        raise ValueError("source_booking_code contains unsupported control characters")

    readiness = adapter_registry.conversion_readiness(
        source_operator_id=source, destination_operator_id=destination
    )
    if readiness["status"] != "adapter_ready_for_mapping":
        return {
            "status": "blocked_adapter_support",
            "source_operator_id": source,
            "destination_operator_id": destination,
            "blockers": readiness["blockers"],
            "booking_code_generation": {"status": "not_available", "destination_booking_code": None},
            "note": "No source code was decoded because reviewed source and destination adapters are unavailable.",
        }

    decoder = adapter_registry.get_decoder(source)
    encoder = adapter_registry.get_encoder(destination)
    source_meta = _metadata(adapter_registry, source) or {}
    destination_meta = _metadata(adapter_registry, destination) or {}
    source_sports = set(source_meta.get("sports") or [])
    destination_sports = set(destination_meta.get("sports") or [])
    source_markets = set(source_meta.get("canonical_market_ids") or [])
    destination_markets = set(destination_meta.get("canonical_market_ids") or [])
    if not source_sports or not destination_sports or not source_markets or not destination_markets:
        return {
            "status": "blocked_adapter_scope",
            "source_operator_id": source,
            "destination_operator_id": destination,
            "blockers": ["both_adapters_must_declare_sports_and_canonical_market_scope"],
            "booking_code_generation": {"status": "not_available", "destination_booking_code": None},
        }

    try:
        decoded = decoder.decode(clean_code)
    except Exception as exc:
        return {
            "status": "source_decode_failed",
            "source_operator_id": source,
            "destination_operator_id": destination,
            "failure_type": type(exc).__name__,
            "booking_code_generation": {"status": "not_available", "destination_booking_code": None},
            "note": "The source code is not retained in this response.",
        }
    if not isinstance(decoded, dict) or not isinstance(decoded.get("legs"), list):
        return {
            "status": "invalid_decoder_output",
            "source_operator_id": source,
            "destination_operator_id": destination,
            "booking_code_generation": {"status": "not_available", "destination_booking_code": None},
        }
    native_legs = decoded["legs"]
    if not 1 <= len(native_legs) <= 100:
        return {
            "status": "invalid_decoder_output",
            "source_operator_id": source,
            "destination_operator_id": destination,
            "blockers": ["decoded_leg_count_must_be_between_1_and_100"],
            "booking_code_generation": {"status": "not_available", "destination_booking_code": None},
        }

    canonical_legs: list[dict[str, Any]] = []
    mapping_evidence: list[dict[str, Any]] = []
    failures: list[dict[str, Any]] = []
    required_fields = (
        "provider_id", "source_event_id", "source_market_id",
        "source_selection_id", "sport", "source_period",
    )
    for number, native in enumerate(native_legs, 1):
        if not isinstance(native, dict):
            failures.append({"leg_number": number, "status": "invalid_decoder_leg"})
            continue
        try:
            fields = {
                name: _required_text(native.get(name), f"decoded_leg.{name}")
                for name in required_fields
            }
            sport = fields["sport"].casefold()
            if sport not in source_sports or sport not in destination_sports:
                failures.append({"leg_number": number, "status": "sport_outside_adapter_scope", "sport": sport})
                continue
            resolved = mapping_registry.resolve_native_leg(
                **fields, line=native.get("line"), selection_name=native.get("selection_name")
            )
        except (KeyError, TypeError, ValueError) as exc:
            failures.append({"leg_number": number, "status": "invalid_native_leg", "reason": str(exc)})
            continue
        canonical = resolved.get("canonical_leg")
        if resolved.get("status") != "resolved" or not isinstance(canonical, dict):
            failures.append({
                "leg_number": number,
                "status": resolved.get("status", "resolution_failed"),
                "mapping_status": resolved.get("mapping_status"),
            })
            continue
        market_id = str(canonical.get("canonical_market_id", "")).casefold()
        if market_id not in source_markets or market_id not in destination_markets:
            failures.append({
                "leg_number": number,
                "status": "market_outside_adapter_scope",
                "canonical_market_id": canonical.get("canonical_market_id"),
            })
            continue
        canonical_legs.append(canonical)
        mapping_evidence.append({
            "leg_number": number,
            "provider_id": fields["provider_id"].casefold(),
            "mapping_ids": resolved.get("mapping_ids"),
        })

    if failures or len(canonical_legs) != len(native_legs):
        return {
            "status": "blocked_source_leg_resolution",
            "source_operator_id": source,
            "destination_operator_id": destination,
            "decoded_leg_count": len(native_legs),
            "resolved_leg_count": len(canonical_legs),
            "leg_results": failures,
            "booking_code_generation": {"status": "not_available", "destination_booking_code": None},
            "note": "Every leg must resolve through verified event, market and selection mappings.",
        }

    try:
        collected = destination_offer_loader(canonical_legs)
    except Exception as exc:
        return {
            "status": "destination_offer_discovery_failed",
            "source_operator_id": source,
            "destination_operator_id": destination,
            "failure_type": type(exc).__name__,
            "booking_code_generation": {"status": "not_available", "destination_booking_code": None},
        }
    if not isinstance(collected, dict) or not isinstance(collected.get("offers"), list):
        return {
            "status": "invalid_destination_offer_result",
            "source_operator_id": source,
            "destination_operator_id": destination,
            "booking_code_generation": {"status": "not_available", "destination_booking_code": None},
        }

    plan = plan_bookmaker_portability(
        source_bookmaker_id=source,
        destination_bookmaker_id=destination,
        source_legs=canonical_legs,
        destination_offers=collected["offers"],
        stake=stake,
    )
    base = {
        "source_operator_id": source,
        "destination_operator_id": destination,
        "source_leg_count": len(native_legs),
        "canonical_legs": canonical_legs,
        "mapping_evidence": mapping_evidence,
        "portability_plan": plan,
        "stored_observation_counts": collected.get("counts"),
        "data_source": collected.get("data_source"),
    }
    if plan.get("status") != "mapped_pending_booking":
        return {
            **base,
            "status": "blocked_destination_mapping",
            "booking_code_generation": {"status": "not_available", "destination_booking_code": None},
            "note": "No destination code was generated because at least one leg failed destination event, market, settlement or freshness checks.",
        }

    try:
        generated = encoder.encode(canonical_legs)
    except Exception as exc:
        return {
            **base,
            "status": "destination_encoding_failed",
            "failure_type": type(exc).__name__,
            "booking_code_generation": {"status": "not_available", "destination_booking_code": None},
        }
    if not isinstance(generated, str) or not generated.strip() or len(generated) > 8192 or _CONTROL.search(generated):
        return {
            **base,
            "status": "invalid_encoder_output",
            "booking_code_generation": {"status": "not_available", "destination_booking_code": None},
        }
    return {
        **base,
        "status": "generated_pending_bookmaker_validation",
        "booking_code_generation": {
            "status": "generated_pending_validation",
            "destination_booking_code": generated.strip(),
            "validation": "not_performed",
            "note": "The destination bookmaker has not confirmed acceptance or selection equivalence.",
        },
        "note": "Generated only after verified source mapping and destination offer checks. Bookmaker-side validation is still required.",
    }
