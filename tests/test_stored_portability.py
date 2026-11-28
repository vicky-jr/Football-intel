from datetime import datetime, timedelta, timezone

import pytest

from app.providers.base import ProviderEvent, ProviderMarket, ProviderSelection
from app.services.bet_slip_portability import plan_bookmaker_portability
from app.services.market_inventory import EventMarketSnapshot
from app.services.settlement_rules import SettlementRuleProfile
from app.services.sqlite_store import SQLiteMarketStore
from app.services.stored_portability import build_verified_stored_destination_offers


NOW = datetime(2026, 11, 28, 14, 0, tzinfo=timezone.utc)
CANONICAL_MARKET = (
    "football.match_result_3way|period=regulation_90"
    "|settlement=regulation_time|line=none|rules=1.0"
)


def source_leg(**changes):
    value = {
        "canonical_event_id": "canonical-event-1",
        "sport": "football",
        "canonical_market_id": CANONICAL_MARKET,
        "selection_key": "home",
        "market_period": "regulation_90",
        "line": None,
        "selection_name": "Home win",
    }
    value.update(changes)
    return value


def verified_mappings():
    return [
        {
            "mapping_id": "map-event-1", "scope": "event", "provider_id": "feed-a",
            "source_id": "event-1", "parent_source_id": None,
            "canonical_id": "canonical-event-1", "sport": "football",
            "verification_status": "verified",
        },
        {
            "mapping_id": "map-market-1", "scope": "market", "provider_id": "feed-a",
            "source_id": "market-1", "parent_source_id": None,
            "canonical_id": CANONICAL_MARKET, "sport": "football",
            "source_period": "90min", "canonical_period": "regulation_90",
            "line": None, "verification_status": "verified",
        },
        {
            "mapping_id": "map-selection-1", "scope": "selection", "provider_id": "feed-a",
            "source_id": "selection-1", "parent_source_id": "market-1",
            "canonical_id": "home", "sport": "football",
            "verification_status": "verified",
        },
    ]


def verified_link():
    return {
        "operator_id": "bet365", "provider_id": "feed-a",
        "source_book_id": "book-365", "source_book_name": "Book 365",
        "verification_status": "verified",
    }


def settlement_profile(operator_id, *, push_policy="refund"):
    return {
        "profile_id": f"{operator_id}-football-match-result-v1",
        "provider_id": operator_id,
        "sport": "football",
        "canonical_market_type_id": "football.match_result_3way",
        "settlement_period": "regulation_time",
        "overtime_policy": "not_applicable",
        "abandoned_policy": "void",
        "postponed_policy": "void",
        "dead_heat_policy": "reduce_proportionally",
        "push_policy": push_policy,
        "retirement_policy": "void",
        "rules_version": "1",
        "verification_status": "verified",
        "evidence_url": "https://example.com/official-rules",
        "verified_at": "2026-11-28T12:00:00Z",
        "region": None,
    }


def snapshot(*, captured_at=None, source_book_id="book-365", line=None, status="open"):
    return {
        "id": 31,
        "scan_id": "scan-31",
        "provider": "feed-a",
        "source_event_id": "event-1",
        "captured_at": (captured_at or NOW).isoformat().replace("+00:00", "Z"),
        "sport": "football",
        "markets": [{
            "source_market_id": "market-1",
            "name": "Match Result",
            "period": "90min",
            "line": line,
            "status": status,
            "source_book_id": source_book_id,
            "source_book_name": "Book 365",
            "selections": [{
                "source_selection_id": "selection-1",
                "name": "Home",
                "odds_decimal": 1.95,
            }],
        }],
    }


def build(*, snapshots=None, mappings=None, links=None, profiles=None, max_age_seconds=900):
    return build_verified_stored_destination_offers(
        source_bookmaker_id="1xbet",
        destination_bookmaker_id="bet365",
        source_legs=[source_leg()],
        snapshots=[snapshot()] if snapshots is None else snapshots,
        verified_source_links=[verified_link()] if links is None else links,
        verified_mappings=verified_mappings() if mappings is None else mappings,
        settlement_profiles=[
            settlement_profile("1xbet"), settlement_profile("bet365")
        ] if profiles is None else profiles,
        max_age_seconds=max_age_seconds,
        now=NOW,
    )


def test_builds_offer_only_from_verified_links_and_all_three_verified_mappings():
    collected = build()
    assert len(collected["offers"]) == 1
    offer = collected["offers"][0]
    assert offer["bookmaker_id"] == "bet365"
    assert offer["odds_decimal"] == 1.95
    assert offer["event_identity_status"] == "verified"
    assert offer["market_mapping_status"] == "verified"
    assert offer["settlement_status"] == "comparable"
    assert offer["freshness_status"] == "fresh"
    assert offer["evidence"]["snapshot_id"] == 31
    assert offer["evidence"]["mapping_ids"] == {
        "event": "map-event-1", "market": "map-market-1",
        "selection": "map-selection-1",
    }

    plan = plan_bookmaker_portability(
        source_bookmaker_id="1xbet", destination_bookmaker_id="bet365",
        source_legs=[source_leg()], destination_offers=collected["offers"],
    )
    assert plan["status"] == "mapped_pending_booking"
    assert plan["legs"][0]["destination_offer"]["evidence"]["source_book_id"] == "book-365"
    assert plan["booking_code_generation"]["status"] == "not_available"


def test_candidate_mapping_and_unverified_book_link_never_create_quotes():
    mappings = verified_mappings()
    mappings[-1] = {**mappings[-1], "verification_status": "candidate"}
    collected = build(mappings=mappings)
    assert collected["offers"] == []
    assert collected["counts"]["skipped_unverified_identity_mapping"] >= 1

    link = {**verified_link(), "verification_status": "candidate"}
    collected = build(links=[link])
    assert collected["offers"] == []
    assert collected["counts"]["skipped_unattributed_or_unverified_book"] == 1


def test_stale_observation_and_incompatible_settlement_are_blocked():
    stale = snapshot(captured_at=NOW - timedelta(hours=2))
    collected = build(snapshots=[stale])
    assert collected["offers"][0]["freshness_status"] == "stale"

    mismatched_profiles = [
        settlement_profile("1xbet"),
        settlement_profile("bet365", push_policy="loss"),
    ]
    collected = build(profiles=mismatched_profiles)
    assert collected["offers"][0]["settlement_status"] == "mismatch"

    plan = plan_bookmaker_portability(
        source_bookmaker_id="1xbet", destination_bookmaker_id="bet365",
        source_legs=[source_leg()], destination_offers=collected["offers"],
    )
    assert plan["status"] == "no_verified_mapping"
    assert "settlement_status" in plan["legs"][0]["blockers"]


def test_exact_line_is_required_for_destination_market_match():
    collected = build(snapshots=[snapshot(line=2.5)])
    assert collected["offers"] == []


def test_invalid_age_and_same_bookmaker_are_rejected():
    with pytest.raises(ValueError, match="max_age_seconds"):
        build(max_age_seconds=5)
    with pytest.raises(ValueError, match="different"):
        build_verified_stored_destination_offers(
            source_bookmaker_id="bet365", destination_bookmaker_id="bet365",
            source_legs=[source_leg()], snapshots=[], verified_source_links=[],
            verified_mappings=[], settlement_profiles=[],
        )


def test_sqlite_market_store_returns_provider_native_snapshots(tmp_path):
    store = SQLiteMarketStore(tmp_path / "markets.sqlite3")
    store.start_scan(
        "scan-1", "feed-a", "2026-11-28", "prematch",
        "2026-11-28T13:59:00+00:00",
    )
    event = ProviderEvent(
        provider="feed-a", source_event_id="event-1", sport="football",
        competition="League", name="Home v Away", start_time=None, status="scheduled",
    )
    store.record_event(event, "2026-11-28T13:59:00+00:00")
    market = ProviderMarket(
        provider="feed-a", source_event_id="event-1", source_market_id="market-1",
        name="Match Result", period="90min", line=None, status="open",
        selections=(ProviderSelection("selection-1", "Home", 1.95),),
        source_book_id="book-365", source_book_name="Book 365",
    )
    store.record_snapshot(
        EventMarketSnapshot(
            provider="feed-a", source_event_id="event-1",
            captured_at=NOW, markets=(market,),
        ),
        "scan-1",
    )
    rows = store.recent_snapshots(["feed-a"], limit=10)
    assert len(rows) == 1
    assert rows[0]["sport"] == "football"
    assert rows[0]["markets"][0]["source_book_id"] == "book-365"
    assert rows[0]["markets"][0]["selections"][0]["odds_decimal"] == 1.95
