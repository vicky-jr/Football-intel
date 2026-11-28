"""Verification-gated registry for bookmaker-specific booking-code adapters.

No universal booking-code format is assumed. Adapter implementations are registered
internally only after the bookmaker-specific format and authorised integration have
been reviewed. The registry contains no built-in or speculative decoders.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol
from urllib.parse import urlparse


class BookingCodeDecoder(Protocol):
    def decode(self, booking_code: str) -> dict[str, Any]:
        """Decode a bookmaker-specific code into provider-native leg identifiers."""


class BookingCodeEncoder(Protocol):
    def encode(self, canonical_legs: list[dict[str, Any]]) -> str:
        """Encode verified canonical legs into a bookmaker-specific booking code."""


@dataclass(frozen=True)
class _AdapterRegistration:
    metadata: dict[str, Any]
    decoder: BookingCodeDecoder | None
    encoder: BookingCodeEncoder | None


class BookingCodeAdapterRegistry:
    """In-memory internal registry; public callers can inspect, never register adapters."""

    VERIFICATION_STATES = {"candidate", "verified", "rejected"}
    AUTHORISATION_STATES = {"not_verified", "verified", "revoked"}

    def __init__(self) -> None:
        self._registrations: dict[str, _AdapterRegistration] = {}

    @staticmethod
    def _identifier(value: Any, field: str) -> str:
        if not isinstance(value, str) or not value.strip() or len(value.strip()) > 128:
            raise ValueError(f"{field} must be non-empty text of at most 128 characters")
        return value.strip().casefold()

    @staticmethod
    def _labels(values: Any, field: str, *, upper: bool = False) -> list[str]:
        if values is None:
            return []
        if not isinstance(values, (list, tuple, set)):
            raise ValueError(f"{field} must be a list of strings")
        result = []
        for value in values:
            if not isinstance(value, str) or not value.strip() or len(value.strip()) > 100:
                raise ValueError(f"{field} entries must be non-empty strings of at most 100 characters")
            result.append(value.strip().upper() if upper else value.strip().casefold())
        return sorted(set(result))

    @staticmethod
    def _review_evidence(
        evidence_url: Any, reviewed_at: Any, reviewer_id: Any
    ) -> tuple[str, str, str]:
        if not isinstance(evidence_url, str) or not evidence_url.strip():
            raise ValueError("verified adapter registration requires an HTTPS evidence_url")
        parsed_url = urlparse(evidence_url.strip())
        if parsed_url.scheme != "https" or not parsed_url.netloc:
            raise ValueError("evidence_url must be HTTPS")
        if not isinstance(reviewed_at, str) or not reviewed_at.strip():
            raise ValueError("verified adapter registration requires reviewed_at")
        try:
            reviewed = datetime.fromisoformat(reviewed_at.strip().replace("Z", "+00:00"))
        except ValueError as exc:
            raise ValueError("reviewed_at must be an ISO-8601 timestamp") from exc
        if reviewed.tzinfo is None or reviewed.utcoffset() is None:
            raise ValueError("reviewed_at must include a timezone")
        reviewer = BookingCodeAdapterRegistry._identifier(reviewer_id, "reviewer_id")
        return evidence_url.strip(), reviewed.isoformat(), reviewer

    def register(
        self,
        *,
        operator_id: str,
        display_name: str,
        code_format_id: str,
        format_version: str,
        decoder: BookingCodeDecoder | None = None,
        encoder: BookingCodeEncoder | None = None,
        sports: Any = None,
        regions: Any = None,
        canonical_market_ids: Any = None,
        verification_status: str = "candidate",
        authorisation_status: str = "not_verified",
        evidence_url: str | None = None,
        reviewed_at: str | None = None,
        reviewer_id: str | None = None,
    ) -> dict[str, Any]:
        """Register an internal adapter. Candidate implementations remain disabled."""
        operator = self._identifier(operator_id, "operator_id")
        if operator in self._registrations:
            raise ValueError(f"an adapter registration already exists for {operator}")
        if not isinstance(display_name, str) or not display_name.strip() or len(display_name.strip()) > 128:
            raise ValueError("display_name must be non-empty text of at most 128 characters")
        name = display_name.strip()
        format_id = self._identifier(code_format_id, "code_format_id")
        version = self._identifier(format_version, "format_version")
        verification = str(verification_status).strip().casefold()
        authorisation = str(authorisation_status).strip().casefold()
        if verification not in self.VERIFICATION_STATES:
            raise ValueError("unsupported verification_status")
        if authorisation not in self.AUTHORISATION_STATES:
            raise ValueError("unsupported authorisation_status")
        if decoder is not None and not callable(getattr(decoder, "decode", None)):
            raise ValueError("decoder must implement decode(booking_code)")
        if encoder is not None and not callable(getattr(encoder, "encode", None)):
            raise ValueError("encoder must implement encode(canonical_legs)")
        if decoder is None and encoder is None:
            raise ValueError("at least one bookmaker-specific decoder or encoder is required")

        evidence = None
        if verification == "verified" or authorisation == "verified":
            evidence = self._review_evidence(evidence_url, reviewed_at, reviewer_id)

        approved = verification == "verified" and authorisation == "verified"
        can_decode = bool(decoder is not None and approved)
        can_encode = bool(encoder is not None and approved)
        if can_decode and can_encode:
            adapter_status = "ready"
        elif can_decode:
            adapter_status = "decode_only"
        elif can_encode:
            adapter_status = "encode_only"
        else:
            adapter_status = "blocked_pending_review"

        metadata = {
            "operator_id": operator,
            "display_name": name,
            "code_format_id": format_id,
            "format_version": version,
            "verification_status": verification,
            "authorisation_status": authorisation,
            "adapter_status": adapter_status,
            "can_decode": can_decode,
            "can_encode": can_encode,
            "sports": self._labels(sports, "sports"),
            "regions": self._labels(regions, "regions", upper=True),
            "canonical_market_ids": self._labels(canonical_market_ids, "canonical_market_ids"),
            "evidence_url": evidence[0] if evidence else None,
            "reviewed_at": evidence[1] if evidence else None,
            "reviewer_id": evidence[2] if evidence else None,
        }
        self._registrations[operator] = _AdapterRegistration(metadata, decoder, encoder)
        return dict(metadata)

    def get_decoder(self, operator_id: str) -> BookingCodeDecoder | None:
        registration = self._registrations.get(str(operator_id).strip().casefold())
        if not registration or not registration.metadata["can_decode"]:
            return None
        return registration.decoder

    def get_encoder(self, operator_id: str) -> BookingCodeEncoder | None:
        registration = self._registrations.get(str(operator_id).strip().casefold())
        if not registration or not registration.metadata["can_encode"]:
            return None
        return registration.encoder

    def list_adapters(self) -> list[dict[str, Any]]:
        return [dict(item.metadata) for _, item in sorted(self._registrations.items())]

    def conversion_readiness(
        self, *, source_operator_id: str, destination_operator_id: str
    ) -> dict[str, Any]:
        source = self._identifier(source_operator_id, "source_operator_id")
        destination = self._identifier(destination_operator_id, "destination_operator_id")
        if source == destination:
            raise ValueError("source and destination operators must be different")
        source_record = self._registrations.get(source)
        destination_record = self._registrations.get(destination)
        blockers = []
        if not source_record or not source_record.metadata["can_decode"]:
            blockers.append("verified_source_decoder_unavailable")
        if not destination_record or not destination_record.metadata["can_encode"]:
            blockers.append("verified_destination_encoder_unavailable")
        return {
            "source_operator_id": source,
            "destination_operator_id": destination,
            "status": "adapter_ready_for_mapping" if not blockers else "blocked",
            "blockers": blockers,
            "source_adapter": dict(source_record.metadata) if source_record else None,
            "destination_adapter": dict(destination_record.metadata) if destination_record else None,
            "note": (
                "Adapter availability is only the first gate. Source legs must still resolve "
                "through verified canonical mappings, destination offers and settlement rules "
                "must pass portability checks, and generated codes need authorised validation."
            ),
        }

    def summary(self) -> dict[str, Any]:
        items = self.list_adapters()
        return {
            "registered_operator_count": len(items),
            "decode_ready_operator_count": sum(bool(x["can_decode"]) for x in items),
            "encode_ready_operator_count": sum(bool(x["can_encode"]) for x in items),
            "fully_ready_operator_count": sum(x["adapter_status"] == "ready" for x in items),
            "adapters": items,
            "public_registration_enabled": False,
            "note": "Directory presence is not adapter support. No generic or speculative booking-code format is enabled.",
        }
