import pytest

from app.services.booking_code_adapters import BookingCodeAdapterRegistry
from app.services.booking_code_conversion import convert_booking_code


class Decoder:
    def __init__(self, output=None, error=False):
        self.output = output if output is not None else {"legs": [{
            "provider_id": "feed-a", "source_event_id": "event-a",
            "source_market_id": "market-a", "source_selection_id": "selection-a",
            "sport": "football", "source_period": "90min",
        }]}
        self.error = error

    def decode(self, booking_code):
        if self.error:
            raise RuntimeError("decoder failed")
        return self.output


class Encoder:
    def __init__(self, result="DEST-CODE", error=False):
        self.result = result
        self.error = error
        self.calls = 0

    def encode(self, canonical_legs):
        self.calls += 1
        if self.error:
            raise RuntimeError("encoder failed")
        return self.result


class MappingRegistry:
    def __init__(self, status="resolved"):
        self.status = status

    def resolve_native_leg(self, **kwargs):
        return {
            "status": self.status,
            "canonical_leg": ({
                "canonical_event_id": "event-1", "sport": "football",
                "canonical_market_id": "match_result", "selection_key": "home",
                "market_period": "full_time", "line": None, "selection_name": "Home",
            } if self.status == "resolved" else None),
            "mapping_ids": {"event": "e1", "market": "m1", "selection": "s1"},
        }


def make_registry(decoder=None, encoder=None):
    registry = BookingCodeAdapterRegistry()
    evidence = {
        "verification_status": "verified", "authorisation_status": "verified",
        "evidence_url": "https://operator.example/booking-code-spec",
        "reviewed_at": "2026-11-28T12:00:00Z", "reviewer_id": "reviewer-1",
        "sports": ["football"], "canonical_market_ids": ["match_result"],
    }
    registry.register(
        operator_id="source", display_name="Source operator",
        code_format_id="source-slip", format_version="v1",
        decoder=decoder or Decoder(), **evidence,
    )
    registry.register(
        operator_id="destination", display_name="Destination operator",
        code_format_id="destination-slip", format_version="v1",
        encoder=encoder or Encoder(), **evidence,
    )
    return registry


def good_loader(legs):
    assert len(legs) == 1
    return {"offers": [{
        "bookmaker_id": "destination", "canonical_event_id": "event-1",
        "sport": "football", "canonical_market_id": "match_result",
        "selection_key": "home", "market_period": "full_time", "line": None,
        "odds_decimal": 1.95, "market_status": "open",
        "event_identity_status": "verified", "market_mapping_status": "verified",
        "settlement_status": "comparable", "freshness_status": "fresh",
        "captured_at": "2026-11-28T12:00:00Z",
    }], "counts": {"offers_built": 1}, "data_source": "stored_provider_snapshots"}


def run(registry=None, mapping=None, loader=good_loader, code="PRIVATE-SOURCE-CODE"):
    return convert_booking_code(
        source_operator_id="source", destination_operator_id="destination",
        source_booking_code=code, adapter_registry=registry or make_registry(),
        mapping_registry=mapping or MappingRegistry(),
        destination_offer_loader=loader,
    )


def test_generates_only_after_verified_mapping_and_destination_offer_pass():
    encoder = Encoder("NEW-BOOK-CODE")
    result = run(registry=make_registry(encoder=encoder))
    assert result["status"] == "generated_pending_bookmaker_validation"
    assert result["booking_code_generation"]["destination_booking_code"] == "NEW-BOOK-CODE"
    assert result["booking_code_generation"]["validation"] == "not_performed"
    assert result["portability_plan"]["status"] == "mapped_pending_booking"
    assert encoder.calls == 1
    assert "PRIVATE-SOURCE-CODE" not in str(result)


def test_no_registered_adapters_blocks_before_decoder_is_called():
    result = convert_booking_code(
        source_operator_id="source", destination_operator_id="destination",
        source_booking_code="X", adapter_registry=BookingCodeAdapterRegistry(),
        mapping_registry=MappingRegistry(), destination_offer_loader=good_loader,
    )
    assert result["status"] == "blocked_adapter_support"


def test_unresolved_source_leg_never_reaches_encoder():
    encoder = Encoder()
    result = run(registry=make_registry(encoder=encoder), mapping=MappingRegistry("requires_review"))
    assert result["status"] == "blocked_source_leg_resolution"
    assert encoder.calls == 0


def test_bad_settlement_or_stale_destination_never_reaches_encoder():
    encoder = Encoder()
    def bad_loader(legs):
        offers = good_loader(legs)["offers"]
        offers[0]["settlement_status"] = "mismatch"
        return {"offers": offers}
    result = run(registry=make_registry(encoder=encoder), loader=bad_loader)
    assert result["status"] == "blocked_destination_mapping"
    assert encoder.calls == 0
    assert result["booking_code_generation"]["destination_booking_code"] is None


def test_decode_and_encode_exceptions_are_safe():
    result = run(registry=make_registry(decoder=Decoder(error=True)))
    assert result["status"] == "source_decode_failed"
    encoder = Encoder(error=True)
    result = run(registry=make_registry(encoder=encoder))
    assert result["status"] == "destination_encoding_failed"
    assert result["booking_code_generation"]["destination_booking_code"] is None


@pytest.mark.parametrize("code", ["", "  ", "bad" + chr(10) + "code", "x" * 8193])
def test_source_code_validation(code):
    with pytest.raises(ValueError):
        run(code=code)


def test_invalid_decoder_result_and_adapter_scope_are_blocked():
    result = run(registry=make_registry(decoder=Decoder(output={"items": []})))
    assert result["status"] == "invalid_decoder_output"
    registry = make_registry()
    metadata = registry.list_adapters()
    assert len(metadata) == 2
