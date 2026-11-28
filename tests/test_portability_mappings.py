import sqlite3
import pytest

from app.services.portability_mappings import PortabilityMappingRegistry


def test_event_market_and_selection_mappings_start_as_candidates(tmp_path):
    registry = PortabilityMappingRegistry(tmp_path / "portability-mappings.sqlite3")
    event = registry.add_candidate(
        scope="event", provider_id="Feed-A", source_id="event-123",
        canonical_id="canonical-event-9", sport="Football",
        created_by="reviewer-1",
    )
    market = registry.add_candidate(
        scope="market", provider_id="feed-a", source_id="market-77",
        canonical_id="football.match_result_3way", sport="football",
        source_period="90min", canonical_period="regulation_90",
    )
    selection = registry.add_candidate(
        scope="selection", provider_id="feed-a", parent_source_id="market-77",
        source_id="selection-home", canonical_id="home",
        sport="football", source_label="Home",
    )
    assert event["verification_status"] == "candidate"
    assert market["verification_status"] == "candidate"
    assert selection["verification_status"] == "candidate"
    assert registry.summary()["verified_mapping_total"] == 0


def test_mapping_can_be_verified_only_with_reviewer_timestamp_and_https_evidence(tmp_path):
    registry = PortabilityMappingRegistry(tmp_path / "mapping-review.sqlite3")
    item = registry.add_candidate(
        scope="event", provider_id="feed-a", source_id="event-1",
        canonical_id="canonical-1", sport="football",
    )
    with pytest.raises(ValueError, match="HTTPS"):
        registry.review(
            item["mapping_id"], verification_status="verified",
            reviewed_by="reviewer-2", reviewed_at="2026-11-28T13:00:00Z",
            evidence_url="http://example.org/proof", reason="reviewed",
        )
    with pytest.raises(ValueError, match="timezone"):
        registry.review(
            item["mapping_id"], verification_status="verified",
            reviewed_by="reviewer-2", reviewed_at="2026-11-28T13:00:00",
            evidence_url="https://example.org/proof", reason="reviewed",
        )
    verified = registry.review(
        item["mapping_id"], verification_status="verified",
        reviewed_by="reviewer-2", reviewed_at="2026-11-28T13:00:00Z",
        evidence_url="https://example.org/proof?token=private",
        reason="Official fixture evidence confirms the event identity",
    )
    assert verified["verification_status"] == "verified"
    assert verified["reviewed_by"] == "reviewer-2"
    assert verified["evidence_url"] == "https://example.org/proof"
    assert registry.summary()["verified_mapping_total"] == 1


def test_mapping_review_history_is_append_only_and_tracks_state_transitions(tmp_path):
    registry = PortabilityMappingRegistry(tmp_path / "mapping-history.sqlite3")
    item = registry.add_candidate(
        scope="selection", provider_id="feed-a", parent_source_id="market-2",
        source_id="outcome-1", canonical_id="home", sport="football",
    )
    registry.review(
        item["mapping_id"], verification_status="rejected",
        reviewed_by="reviewer-2", reviewed_at="2026-11-28T13:05:00Z",
        reason="Selection is not the home outcome",
    )
    history = registry.history(item["mapping_id"])
    assert len(history) == 2
    assert history[0]["before_status"] == "candidate"
    assert history[0]["after_status"] == "rejected"
    assert history[1]["action"] == "candidate_created"

    connection = sqlite3.connect(registry.database_path)
    try:
        with pytest.raises(sqlite3.DatabaseError, match="append-only"):
            connection.execute(
                "DELETE FROM portability_mapping_history WHERE mapping_id = ?",
                (item["mapping_id"],),
            )
    finally:
        connection.close()


def test_mapping_uniqueness_scope_validation_and_persistent_reopen(tmp_path):
    path = tmp_path / "mapping-unique.sqlite3"
    first = PortabilityMappingRegistry(path)
    item = first.add_candidate(
        scope="market", provider_id="feed-a", source_id="market-1",
        canonical_id="football.total_goals", sport="football",
        source_period="full time", canonical_period="regulation_90", line=2.50,
    )
    reopened = PortabilityMappingRegistry(path)
    assert reopened.get(item["mapping_id"])["line"] == "2.5"
    with pytest.raises(ValueError, match="already exists"):
        reopened.add_candidate(
            scope="market", provider_id="feed-a", source_id="market-1",
            canonical_id="football.total_goals", sport="football",
            source_period="full time", canonical_period="regulation_90",
        )
    with pytest.raises(ValueError, match="parent_source_id"):
        reopened.add_candidate(
            scope="selection", provider_id="feed-a", source_id="selection-1",
            canonical_id="home", sport="football",
        )


def test_mapping_listing_filters_candidates_and_verified_separately(tmp_path):
    registry = PortabilityMappingRegistry(tmp_path / "mapping-filter.sqlite3")
    item = registry.add_candidate(
        scope="event", provider_id="feed-a", source_id="e-1",
        canonical_id="ce-1", sport="football",
    )
    registry.add_candidate(
        scope="event", provider_id="feed-b", source_id="e-2",
        canonical_id="ce-2", sport="basketball",
    )
    registry.review(
        item["mapping_id"], verification_status="verified",
        reviewed_by="reviewer", reviewed_at="2026-11-28T14:00:00Z",
        evidence_url="https://example.org/evidence", reason="confirmed",
    )
    assert len(registry.list_mappings(provider_id="feed-a", verification_status="verified")) == 1
    assert len(registry.list_mappings(verification_status="candidate")) == 1


def test_native_leg_resolver_requires_all_three_verified_mappings(tmp_path):
    registry = PortabilityMappingRegistry(tmp_path / "native-leg.sqlite3")
    event = registry.add_candidate(
        scope="event", provider_id="feed-a", source_id="ev-1",
        canonical_id="canonical-ev-1", sport="football",
    )
    market = registry.add_candidate(
        scope="market", provider_id="feed-a", source_id="mk-1",
        canonical_id="football.match_result_3way", sport="football",
        source_period="90min", canonical_period="regulation_90",
    )
    selection = registry.add_candidate(
        scope="selection", provider_id="feed-a", parent_source_id="mk-1",
        source_id="sel-home", canonical_id="home", sport="football",
    )
    payload = {
        "provider_id": "feed-a", "source_event_id": "ev-1",
        "source_market_id": "mk-1", "source_selection_id": "sel-home",
        "sport": "football", "source_period": "90min", "line": None,
        "selection_name": "Home",
    }
    pending = registry.resolve_native_leg(**payload)
    assert pending["status"] == "requires_review"
    assert pending["canonical_leg"] is None

    for item in (event, market, selection):
        registry.review(
            item["mapping_id"], verification_status="verified",
            reviewed_by="reviewer", reviewed_at="2026-11-28T14:20:00Z",
            evidence_url="https://example.org/identity-proof",
            reason="Exact provider identity was reviewed",
        )
    resolved = registry.resolve_native_leg(**payload)
    assert resolved["status"] == "resolved"
    assert resolved["canonical_leg"]["canonical_event_id"] == "canonical-ev-1"
    assert resolved["canonical_leg"]["canonical_market_id"] == "football.match_result_3way"
    assert resolved["canonical_leg"]["selection_key"] == "home"
    assert resolved["canonical_leg"]["market_period"] == "regulation_90"

    mismatch = registry.resolve_native_leg(**{**payload, "sport": "basketball"})
    assert mismatch["status"] == "sport_mismatch"
    assert mismatch["canonical_leg"] is None


def test_native_leg_resolver_reports_unmapped_and_rejected_components(tmp_path):
    registry = PortabilityMappingRegistry(tmp_path / "native-leg-blocks.sqlite3")
    item = registry.add_candidate(
        scope="event", provider_id="feed-a", source_id="ev-2",
        canonical_id="ce-2", sport="football",
    )
    result = registry.resolve_native_leg(
        provider_id="feed-a", source_event_id="ev-2", source_market_id="unknown-market",
        source_selection_id="unknown-selection", sport="football", source_period="90min",
    )
    assert result["status"] == "unmapped"
    registry.review(
        item["mapping_id"], verification_status="rejected",
        reviewed_by="reviewer", reviewed_at="2026-11-28T14:20:00Z",
        reason="The candidate event identity was incorrect",
    )
    rejected = registry.resolve_native_leg(
        provider_id="feed-a", source_event_id="ev-2", source_market_id="unknown-market",
        source_selection_id="unknown-selection", sport="football", source_period="90min",
    )
    assert rejected["status"] == "rejected"

