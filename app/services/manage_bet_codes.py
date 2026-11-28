"""Optional, consent-gated Manage Bet Codes API client.

This is a third-party conversion service integration, not an official bookmaker API.
The caller must explicitly consent to transmitting the source booking code. The source
code and provider API key are never written to storage or included in returned metadata.
"""
from __future__ import annotations

import re
import uuid
from typing import Any

import httpx

API_BASE_URL = "https://api.managebetcodes.app/v1"
_BOOKMAKER_KEY = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


class ManageBetCodesError(RuntimeError):
    """Sanitised third-party API error without request secrets or response bodies."""

    def __init__(self, code: str, http_status: int | None = None) -> None:
        self.code = code
        self.http_status = http_status
        super().__init__(code)


class ManageBetCodesClient:
    """Minimal fixed-origin client for the documented POST /v1/convert API."""

    def __init__(
        self,
        api_key: str,
        *,
        transport: httpx.BaseTransport | None = None,
        timeout_seconds: float = 85.0,
    ) -> None:
        if not isinstance(api_key, str) or not api_key.strip():
            raise ValueError("Manage Bet Codes API key is required")
        if timeout_seconds <= 0 or timeout_seconds > 120:
            raise ValueError("timeout_seconds must be between 0 and 120")
        self._api_key = api_key.strip()
        self._transport = transport
        self._timeout_seconds = timeout_seconds

    @staticmethod
    def _validate_bookmaker(value: Any, field: str) -> str:
        if not isinstance(value, str) or not _BOOKMAKER_KEY.fullmatch(value.strip().casefold()):
            raise ValueError(f"{field} must be a valid bookmaker key")
        return value.strip().casefold()

    @staticmethod
    def _provider_error_code(payload: Any) -> str:
        if isinstance(payload, dict):
            error = payload.get("error")
            if isinstance(error, dict):
                value = error.get("code")
                if isinstance(value, str) and re.fullmatch(r"[a-zA-Z0-9_.-]{1,80}", value):
                    return value
            value = payload.get("code")
            if isinstance(value, str) and re.fullmatch(r"[a-zA-Z0-9_.-]{1,80}", value):
                return value
        return "provider_request_failed"

    def convert(
        self,
        *,
        source_code: str,
        source_bookmaker: str,
        destination_bookmaker: str,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        source = self._validate_bookmaker(source_bookmaker, "source_bookmaker")
        destination = self._validate_bookmaker(destination_bookmaker, "destination_bookmaker")
        if source == destination:
            raise ValueError("source and destination bookmakers must be different")
        if not isinstance(source_code, str) or not source_code.strip():
            raise ValueError("source_code is required")
        code = source_code.strip()
        if len(code) > 8192 or _CONTROL.search(code):
            raise ValueError("source_code is invalid or exceeds the 8192-character limit")
        request_id = idempotency_key or str(uuid.uuid4())
        if not isinstance(request_id, str) or not re.fullmatch(r"[A-Za-z0-9._:-]{8,128}", request_id):
            raise ValueError("idempotency_key must contain 8 to 128 safe characters")

        headers = {
            "X-API-Key": self._api_key,
            "Content-Type": "application/json",
            "Accept": "application/json",
            "Idempotency-Key": request_id,
        }
        body = {"code": code, "from": source, "to": destination}
        try:
            with httpx.Client(
                base_url=API_BASE_URL,
                headers=headers,
                timeout=httpx.Timeout(self._timeout_seconds, connect=5.0),
                transport=self._transport,
                follow_redirects=False,
            ) as client:
                response = client.post("/convert", json=body)
        except httpx.RequestError as exc:
            raise ManageBetCodesError("provider_unavailable") from exc

        try:
            payload = response.json()
        except ValueError:
            raise ManageBetCodesError("invalid_provider_response", response.status_code) from None
        if response.status_code < 200 or response.status_code >= 300:
            raise ManageBetCodesError(
                self._provider_error_code(payload), response.status_code
            )
        if not isinstance(payload, dict):
            raise ManageBetCodesError("invalid_provider_response", response.status_code)

        success = payload.get("success") is True
        partial = payload.get("partial") is True
        loadback_verified = payload.get("verified") is True
        counts = payload.get("counts") if isinstance(payload.get("counts"), dict) else {}
        original = counts.get("original")
        converted = counts.get("converted")
        unmappable = counts.get("unmappable")
        counts_valid = (
            isinstance(original, int) and not isinstance(original, bool) and original > 0
            and isinstance(converted, int) and not isinstance(converted, bool)
            and converted == original
            and isinstance(unmappable, int) and not isinstance(unmappable, bool)
            and unmappable == 0
        )
        target = payload.get("target") if isinstance(payload.get("target"), dict) else {}
        target_code = target.get("code")
        code_valid = (
            isinstance(target_code, str) and bool(target_code.strip())
            and len(target_code.strip()) <= 8192 and not _CONTROL.search(target_code)
        )
        complete = success and not partial and loadback_verified and counts_valid and code_valid

        billing = payload.get("billing") if isinstance(payload.get("billing"), dict) else {}
        odds = payload.get("odds") if isinstance(payload.get("odds"), dict) else {}
        safe_billing = {
            key: billing[key] for key in ("action", "price", "credits_used", "credits_limit", "credits_reset")
            if key in billing and isinstance(billing[key], (str, int, float, type(None)))
        }
        safe_odds = {
            key: odds[key] for key in ("source", "target")
            if key in odds and isinstance(odds[key], (str, int, float))
        }
        if complete:
            return {
                "status": "external_conversion_complete",
                "source_bookmaker": source,
                "destination_bookmaker": destination,
                "destination_provider_key": target.get("key") if isinstance(target.get("key"), str) else destination,
                "destination_booking_code": target_code.strip(),
                "counts": {"original": original, "converted": converted, "unmappable": unmappable},
                "odds": safe_odds,
                "provider_loadback_verified": True,
                "verification_scope": "third_party_provider_loadback_only",
                "billing": safe_billing,
                "source_code_retained_by_football_intel": False,
                "note": "The third-party provider reports a complete conversion and successful load-back. Check the destination slip directly before staking; this is not independent event or settlement verification.",
            }

        if not success:
            status = "external_conversion_failed"
        elif partial or not counts_valid:
            status = "external_conversion_partial"
        elif not loadback_verified:
            status = "external_conversion_unverified"
        else:
            status = "invalid_provider_response"
        return {
            "status": status,
            "source_bookmaker": source,
            "destination_bookmaker": destination,
            "counts": {
                "original": original if isinstance(original, int) else None,
                "converted": converted if isinstance(converted, int) else None,
                "unmappable": unmappable if isinstance(unmappable, int) else None,
            },
            "provider_loadback_verified": loadback_verified,
            "verification_scope": "third_party_provider_loadback_only",
            "billing": safe_billing,
            "destination_booking_code": None,
            "source_code_retained_by_football_intel": False,
            "note": "Football Intel suppresses destination codes unless the provider reports a complete, load-back-verified conversion.",
        }
