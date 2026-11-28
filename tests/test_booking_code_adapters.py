import pytest

from app.services.booking_code_adapters import BookingCodeAdapterRegistry


class FakeDecoder:
    def decode(self, booking_code):
        return {"legs": []}


class FakeEncoder:
    def encode(self, canonical_legs):
        return "TEST-CODE"


def test_registry_starts_empty_and_never_claims_global_support():
    summary = BookingCodeAdapterRegistry().summary()
    assert summary["registered_operator_count"] == 0
    assert summary["fully_ready_operator_count"] == 0
    assert summary["public_registration_enabled"] is False


def test_candidate_adapter_is_visible_but_disabled():
    registry = BookingCodeAdapterRegistry()
    item = registry.register(
        operator_id="operator-a", display_name="Operator A",
        code_format_id="operator-a-slip", format_version="v1",
        decoder=FakeDecoder(), encoder=FakeEncoder(), sports=["football"], regions=["ng"],
    )
    assert item["adapter_status"] == "blocked_pending_review"
    assert item["can_decode"] is False and item["can_encode"] is False
    assert registry.get_decoder("operator-a") is None
    assert registry.get_encoder("operator-a") is None


def test_verified_authorised_adapter_exposes_only_registered_capabilities():
    registry = BookingCodeAdapterRegistry()
    item = registry.register(
        operator_id="operator-a", display_name="Operator A",
        code_format_id="operator-a-slip", format_version="v1",
        decoder=FakeDecoder(), encoder=FakeEncoder(),
        verification_status="verified", authorisation_status="verified",
        evidence_url="https://operator.example/help/booking-codes",
        reviewed_at="2026-11-28T12:00:00Z", reviewer_id="reviewer-1",
        sports=["football", "basketball"], regions=["ng", "gh"],
        canonical_market_ids=["match_result", "total_points"],
    )
    assert item["adapter_status"] == "ready"
    assert registry.get_decoder("operator-a") is not None
    assert registry.get_encoder("operator-a") is not None
    assert item["display_name"] == "Operator A"
    assert item["regions"] == ["GH", "NG"]


def test_verified_registration_requires_https_review_evidence_and_timezone():
    registry = BookingCodeAdapterRegistry()
    with pytest.raises(ValueError):
        registry.register(
            operator_id="operator-a", display_name="Operator A",
            code_format_id="format-a", format_version="v1", decoder=FakeDecoder(),
            verification_status="verified", authorisation_status="verified",
            evidence_url="http://operator.example/terms",
            reviewed_at="2026-11-28T12:00:00", reviewer_id="reviewer-1",
        )


def test_conversion_readiness_blocks_missing_adapters():
    readiness = BookingCodeAdapterRegistry().conversion_readiness(
        source_operator_id="operator-a", destination_operator_id="operator-b",
    )
    assert readiness["status"] == "blocked"
    assert readiness["blockers"] == [
        "verified_source_decoder_unavailable",
        "verified_destination_encoder_unavailable",
    ]


def test_conversion_readiness_requires_distinct_operators_and_unique_registration():
    registry = BookingCodeAdapterRegistry()
    with pytest.raises(ValueError):
        registry.conversion_readiness(source_operator_id="operator-a", destination_operator_id="operator-a")
    registry.register(
        operator_id="operator-a", display_name="Operator A",
        code_format_id="format-a", format_version="v1", decoder=FakeDecoder(),
    )
    with pytest.raises(ValueError):
        registry.register(
            operator_id="operator-a", display_name="Operator A",
            code_format_id="format-a", format_version="v1", decoder=FakeDecoder(),
        )
