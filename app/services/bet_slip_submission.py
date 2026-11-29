"""Mode-aware intake for user-supplied bet selections and fixture material.

This module fingerprints source material and returns a conservative, auditable
interpretation envelope. It does not resolve real events, predict outcomes,
place bets, or generate bookmaker-specific booking codes.
"""
from __future__ import annotations

import hashlib
import re
from typing import Any
from uuid import uuid4

from app.services.bet_slip import reconstruct_bet_slip

WORKFLOW_MODES = {
    "my_selections": {
        "purpose": "Reconstruct selections supplied by the user for a chosen bookmaker.",
        "next_stage": "verify_fixtures_markets_lines_and_settlement_then_match_destination_offers",
    },
    "ai_predictions": {
        "purpose": "Identify fixtures and visible markets before evidence-backed analysis.",
        "next_stage": "resolve_visible_fixtures_and_market_context_then_run_validated_specialist_analysis",
    },
    "improve_selections": {
        "purpose": "Review the user's original selections and compare supported alternatives.",
        "next_stage": "verify_original_selections_then_assess_evidence_and_available_alternatives",
    },
}

_ALLOWED_IMAGE_TYPES = {"image/png", "image/jpeg", "image/webp"}
_SHA256 = re.compile(r"^[a-fA-F0-9]{64}$")


def _optional_identifier(value: Any, field: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > 128:
        raise ValueError(f"{field} must be a non-empty string of at most 128 characters")
    return value.strip()


def create_text_submission(
    text: str,
    *,
    mode: str,
    source_bookmaker_id: str | None = None,
    destination_bookmaker_id: str | None = None,
    stake: float | None = None,
) -> dict[str, Any]:
    if not isinstance(text, str) or not text.strip():
        raise ValueError("text is required")
    if len(text) > 100_000:
        raise ValueError("text exceeds the 100000-character limit")
    parsed = reconstruct_bet_slip(text, stake=stake)
    parsed["extraction_method"] = "user_supplied_text"
    return create_submission_envelope(
        mode=mode,
        source_type="text",
        source_sha256=hashlib.sha256(text.encode("utf-8")).hexdigest(),
        extracted_text=text,
        parsed_result=parsed,
        source_bookmaker_id=source_bookmaker_id,
        destination_bookmaker_id=destination_bookmaker_id,
    )


def create_submission_envelope(
    *,
    mode: str,
    source_type: str,
    source_sha256: str,
    extracted_text: str,
    parsed_result: dict[str, Any],
    media_type: str | None = None,
    source_bookmaker_id: str | None = None,
    destination_bookmaker_id: str | None = None,
) -> dict[str, Any]:
    if mode not in WORKFLOW_MODES:
        raise ValueError(f"mode must be one of: {', '.join(WORKFLOW_MODES)}")
    if source_type not in {"text", "image"}:
        raise ValueError("source_type must be text or image")
    if not isinstance(source_sha256, str) or not _SHA256.fullmatch(source_sha256):
        raise ValueError("source_sha256 must be a 64-character SHA-256 hex digest")
    if not isinstance(extracted_text, str):
        raise ValueError("extracted_text must be a string")
    if not isinstance(parsed_result, dict):
        raise ValueError("parsed_result must be an object")
    if source_type == "image" and media_type not in _ALLOWED_IMAGE_TYPES:
        raise ValueError("image media_type must be PNG, JPEG or WebP")
    if source_type == "text" and media_type is not None:
        raise ValueError("media_type is only valid for image submissions")

    source_bookmaker_id = _optional_identifier(source_bookmaker_id, "source_bookmaker_id")
    destination_bookmaker_id = _optional_identifier(
        destination_bookmaker_id, "destination_bookmaker_id"
    )
    selections = parsed_result.get("selections", [])
    unparsed = parsed_result.get("unparsed_lines", [])
    if not isinstance(selections, list) or not isinstance(unparsed, list):
        raise ValueError("parsed_result selections and unparsed_lines must be lists")

    if selections and unparsed:
        interpretation_status = "partially_parsed_requires_review"
    elif selections:
        interpretation_status = "parsed_requires_event_market_verification"
    else:
        interpretation_status = "needs_interpretation_or_clarification"

    mode_info = WORKFLOW_MODES[mode]
    return {
        "submission_id": str(uuid4()),
        "status": "intake_complete",
        "workflow_mode": mode,
        "workflow_purpose": mode_info["purpose"],
        "next_stage": mode_info["next_stage"],
        "source_evidence": {
            "source_type": source_type,
            "sha256": source_sha256.lower(),
            "media_type": media_type,
            "extracted_text": extracted_text,
            "original_image_bytes_retained": False if source_type == "image" else None,
            "server_persistence": "not_enabled",
        },
        "bookmaker_context": {
            "source_bookmaker_id": source_bookmaker_id,
            "destination_bookmaker_id": destination_bookmaker_id,
        },
        "interpretation": {
            "status": interpretation_status,
            "selections": selections,
            "unparsed_lines": unparsed,
            "selection_count": len(selections),
            "verification_required": True,
            "parser_method": parsed_result.get("extraction_method"),
            "ocr_token_confidence": parsed_result.get("mean_ocr_token_confidence"),
        },
        "reconstruction": parsed_result,
        "downstream_actions": {
            "fixture_and_market_resolution": "not_run",
            "prediction_or_selection_review": "not_run",
            "destination_offer_matching": "not_run",
            "booking_code_generation": "not_available",
            "bet_placement": "not_supported",
        },
        "important_limits": [
            "Text parsing and OCR identify candidate content; they do not prove the intended event, market, line or selection.",
            "Image intake currently uses OCR only; visual fixture understanding and image-based prediction analysis are not implemented by this endpoint.",
            "Prediction and selection-improvement analysis are not executed by this intake endpoint.",
            "Original image bytes are never retained. Authenticated accounts can retain extracted text and structured results in private history until the stated expiry; users can delete submissions earlier.",
            "A bookmaker-specific booking code is returned only after an authorised, verified bookmaker encoder exists; no code is generated here.",
            "No bookmaker account is accessed and no bet is placed.",
        ],
    }
