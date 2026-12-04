from fastapi.testclient import TestClient

from app.main import app
from app.services.event_analysis import build_event_analysis_report
from app.services.match_factor_coverage import BASE_FACTOR_DOMAINS, SPORT_FACTOR_DOMAINS


client = TestClient(app)
AS_OF = "2026-12-02T10:00:00Z"
START = "2026-12-02T18:00:00Z"


def complete_observations():
    domains = BASE_FACTOR_DOMAINS + SPORT_FACTOR_DOMAINS["football"]
    return [{
        "factor_id": domain + "-checked",
        "domain": domain,
        "status": "unavailable",
        "reason": "No reliable source available during this review",
        "observed_at": "2026-12-02T09:00:00Z",
        "retrieved_at": "2026-12-02T09:30:00Z",
    } for domain in domains]


def valid_market():
    return {
        "model_probability": 0.62,
        "probability_lower": 0.59,
        "probability_upper": 0.65,
        "decimal_odds": 2.0,
        "model_calibrated": True,
        "market_mapping_verified": True,
        "settlement_verified": True,
        "bookmaker_availability_verified": True,
        "quote_freshness": "fresh",
        "minimum_expected_value": 0.05,
    }


def test_event_report_only_eligible_when_context_and_market_gates_pass():
    result = build_event_analysis_report(
        sport="football", as_of=AS_OF, event_start=START,
        observations=complete_observations(), market_assessment=valid_market(),
    )
    assert result["status"] == "eligible_for_independent_review"
    assert result["market_assessment"]["status"] == "value_candidate"
    assert result["factor_coverage"]["missing_domains"] == []
    assert result["decision_scope"] == "research_readiness_not_a_bet_instruction"


def test_event_report_abstains_when_context_has_not_been_investigated():
    result = build_event_analysis_report(
        sport="football", as_of=AS_OF, event_start=START,
        observations=[], market_assessment=valid_market(),
    )
    assert result["status"] == "abstain"
    assert "event_context_coverage_incomplete" in result["blocking_reasons"]


def test_event_report_abstains_when_market_assessment_is_absent():
    result = build_event_analysis_report(
        sport="football", as_of=AS_OF, event_start=START,
        observations=complete_observations(),
    )
    assert result["status"] == "abstain"
    assert "market_assessment_not_supplied" in result["blocking_reasons"]


def test_event_report_rejects_missing_market_fields():
    try:
        build_event_analysis_report(
            sport="football", as_of=AS_OF, event_start=START,
            observations=[], market_assessment={"decimal_odds": 2.0},
        )
    except ValueError as exc:
        assert "model_probability" in str(exc)
    else:
        raise AssertionError("missing market fields must be rejected")


def test_event_report_api_returns_abstention_for_empty_research():
    response = client.post("/api/v1/analysis/event-report", json={
        "sport": "football",
        "as_of": AS_OF,
        "event_start": START,
        "observations": [],
        "market_assessment": valid_market(),
    })
    assert response.status_code == 200
    assert response.json()["status"] == "abstain"


def test_event_report_api_rejects_temporal_leakage():
    response = client.post("/api/v1/analysis/event-report", json={
        "sport": "football",
        "as_of": "2026-12-02T19:00:00Z",
        "event_start": START,
        "observations": [],
    })
    assert response.status_code == 422
