import pytest

from app.services.selection_drafts import (
    parse_selection_drafts,
    resolve_confirmed_native_selections,
)


def test_parses_only_explicit_pipe_delimited_selection_rows():
    source = (
        "Arsenal vs Chelsea | Match Result | Arsenal | 1.80 | Full Time\n"
        "Over 2.5 | 2.00"
    )
    result = parse_selection_drafts(source)
    assert result["status"] == "drafts_and_unresolved_lines"
    assert result["draft_count"] == 1
    draft = result["drafts"][0]
    assert draft["event_description"] == "Arsenal vs Chelsea"
    assert draft["market_description"] == "Match Result"
    assert draft["selection_description"] == "Arsenal"
    assert draft["odds_decimal"] == 1.8
    assert draft["period_description"] == "Full Time"
    assert draft["status"] == "awaiting_user_confirmation"
    assert len(result["unresolved_lines"]) == 1
    assert result["drafts"][0]["canonical_event_id"] is None


@pytest.mark.parametrize("odds", ["1", "0", "nan", "inf", "not-odds"])
def test_rejects_invalid_odds_into_unresolved_queue(odds):
    result = parse_selection_drafts(f"Event A | Market A | Selection A | {odds}")
    assert result["draft_count"] == 0
    assert result["unresolved_lines"][0]["source_line_number"] == 1


def test_unstructured_selection_is_not_guessed_into_an_event_or_market():
    result = parse_selection_drafts("Arsenal win @ 1.80")
    assert result["draft_count"] == 0
    assert result["unresolved_lines"][0]["needs_user_clarification"] is True


def test_confirmed_native_selections_resolve_all_or_nothing():
    class Registry:
        def resolve_native_leg(self, **kwargs):
            return {
                "status": "resolved",
                "canonical_leg": {
                    "canonical_event_id": "event-1",
                    "sport": "football",
                    "canonical_market_id": "match_result",
                    "selection_key": "home",
                    "market_period": "full_time",
                    "line": None,
                    "selection_name": "Home",
                },
                "mapping_ids": {"event": "e1", "market": "m1", "selection": "s1"},
                "mapping_status": {"event": "verified", "market": "verified", "selection": "verified"},
            }
    item = {
        "user_confirmed": True,
        "provider_id": "feed-a", "source_event_id": "event-a",
        "source_market_id": "market-a", "source_selection_id": "selection-a",
        "sport": "football", "source_period": "90min",
    }
    result = resolve_confirmed_native_selections([item, item], mapping_registry=Registry())
    assert result["status"] == "ready_for_destination_offer_check"
    assert len(result["canonical_legs"]) == 2


def test_unconfirmed_or_unmapped_leg_blocks_consolidated_canonical_slip():
    class Registry:
        def resolve_native_leg(self, **kwargs):
            return {"status": "requires_review", "canonical_leg": None, "mapping_status": {}}
    item = {
        "user_confirmed": True,
        "provider_id": "feed-a", "source_event_id": "event-a",
        "source_market_id": "market-a", "source_selection_id": "selection-a",
        "sport": "football", "source_period": "90min",
    }
    result = resolve_confirmed_native_selections(
        [{**item, "user_confirmed": False}, item], mapping_registry=Registry()
    )
    assert result["status"] == "blocked_requires_confirmation_or_mapping_review"
    assert result["canonical_legs"] is None
    assert result["booking_code_generation"]["destination_booking_code"] is None


def test_invalid_selection_input_is_rejected():
    with pytest.raises(ValueError):
        resolve_confirmed_native_selections([], mapping_registry=object())
