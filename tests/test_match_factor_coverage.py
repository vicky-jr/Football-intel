import pytest

from app.services.match_factor_coverage import assess_factor_coverage, BASE_FACTOR_DOMAINS


AS_OF = "2026-12-01T10:00:00Z"
KICKOFF = "2026-12-01T18:00:00Z"


def record(domain, status="verified", **extra):
    row = {
        "factor_id": domain + "-1",
        "domain": domain,
        "status": status,
        "observed_at": "2026-12-01T09:00:00Z",
        "retrieved_at": "2026-12-01T09:30:00Z",
    }
    if status in {"verified", "provisional", "disputed"}:
        row["source_id"] = "source:" + domain
    else:
        row["reason"] = "Checked; no applicable evidence found"
    row.update(extra)
    return row


def test_factor_coverage_exposes_uninvestigated_domains_and_sport_specific_prompts():
    result = assess_factor_coverage(
        sport="football", as_of=AS_OF, event_start=KICKOFF,
        observations=[record("weather_and_environment")],
    )
    assert "coaching_and_staff" in result["missing_domains"]
    assert "set_pieces_and_aerial_matchups" in result["missing_domains"]
    assert result["coverage_status"] == "incomplete"


def test_explicit_unavailable_is_not_silently_treated_as_verified():
    result = assess_factor_coverage(
        sport="football", as_of=AS_OF, event_start=KICKOFF,
        observations=[record("morale_and_team_environment", "unavailable")],
    )
    row = next(x for x in result["domains"] if x["domain"] == "morale_and_team_environment")
    assert row["coverage_status"] == "investigated_unavailable"
    assert "morale_and_team_environment" in result["unresolved_domains"]


def test_additional_discovered_factor_domain_is_preserved():
    result = assess_factor_coverage(
        sport="football", as_of=AS_OF, event_start=KICKOFF,
        observations=[record("unexpected_transport_disruption")],
        additional_domains=["unexpected_transport_disruption"],
    )
    assert any(x["domain"] == "unexpected_transport_disruption" for x in result["domains"])


def test_future_information_is_rejected_to_prevent_lookahead_leakage():
    future = record("weather_and_environment", observed_at="2026-12-01T10:01:00Z")
    with pytest.raises(ValueError, match="after as_of"):
        assess_factor_coverage(
            sport="football", as_of=AS_OF, event_start=KICKOFF,
            observations=[future],
        )


def test_as_of_after_kickoff_is_rejected():
    with pytest.raises(ValueError, match="after event_start"):
        assess_factor_coverage(
            sport="football", as_of="2026-12-01T19:00:00Z",
            event_start=KICKOFF, observations=[],
        )


def test_duplicate_factor_ids_are_rejected():
    row = record("weather_and_environment")
    with pytest.raises(ValueError, match="duplicate factor_id"):
        assess_factor_coverage(
            sport="football", as_of=AS_OF, event_start=KICKOFF,
            observations=[row, row],
        )


def test_verified_factor_requires_provenance():
    row = record("weather_and_environment")
    row.pop("source_id")
    with pytest.raises(ValueError, match="require source_id"):
        assess_factor_coverage(
            sport="football", as_of=AS_OF, event_start=KICKOFF,
            observations=[row],
        )


def test_discovered_disputed_domain_is_unresolved_and_blocks_coverage():
    result = assess_factor_coverage(
        sport="football", as_of=AS_OF, event_start=KICKOFF,
        observations=[record("late_referee_appointment_change", "disputed")],
    )
    row = next(x for x in result["domains"] if x["domain"] == "late_referee_appointment_change")
    assert row["discovered_during_research"] is True
    assert row["coverage_status"] == "disputed"
    assert "late_referee_appointment_change" in result["unresolved_domains"]
    assert result["coverage_status"] == "incomplete"


def test_discovered_verified_domain_is_counted_as_evidence():
    result = assess_factor_coverage(
        sport="football", as_of=AS_OF, event_start=KICKOFF,
        observations=[record("unexpected_transport_disruption")],
    )
    row = next(x for x in result["domains"] if x["domain"] == "unexpected_transport_disruption")
    assert row["coverage_status"] == "evidence_found"
    assert result["discovered_additional_domain_count"] == 1
    assert result["coverage_counts"]["evidence_found"] == 1


def test_additional_domains_reject_string_instead_of_splitting_characters():
    with pytest.raises(ValueError, match="list or tuple"):
        assess_factor_coverage(
            sport="football", as_of=AS_OF, event_start=KICKOFF,
            observations=[], additional_domains="referee_changes",
        )
