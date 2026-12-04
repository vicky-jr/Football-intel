import pytest

from app.services.market_value import assess_market_value


BASE = {
    "model_probability": 0.60,
    "probability_lower": 0.56,
    "probability_upper": 0.64,
    "decimal_odds": 2.0,
    "model_calibrated": True,
    "market_mapping_verified": True,
    "settlement_verified": True,
    "bookmaker_availability_verified": True,
    "quote_freshness": "fresh",
}


def test_positive_value_candidate_requires_lower_bound_to_clear_hurdle():
    result = assess_market_value(**BASE, minimum_expected_value=0.05)
    assert result["status"] == "value_candidate"
    assert result["decision"] == "eligible_for_independent_review"
    assert result["expected_value_per_unit_stake"] == pytest.approx(0.20)
    assert result["conservative_edge"] == pytest.approx(0.12)


def test_point_estimate_positive_but_lower_bound_negative_does_not_qualify():
    payload = {**BASE, "probability_lower": 0.45, "probability_upper": 0.70}
    result = assess_market_value(**payload)
    assert result["expected_value_per_unit_stake"] > 0
    assert result["status"] == "no_robust_value"


def test_unverified_bookmaker_availability_forces_abstention():
    payload = {**BASE, "bookmaker_availability_verified": False}
    result = assess_market_value(**payload)
    assert result["status"] == "abstain"
    assert "bookmaker_availability_not_verified" in result["blocking_reasons"]


def test_stale_quote_forces_abstention():
    payload = {**BASE, "quote_freshness": "stale"}
    assert assess_market_value(**payload)["status"] == "abstain"


@pytest.mark.parametrize("field,value", [
    ("model_probability", float("nan")),
    ("probability_lower", -0.1),
    ("probability_upper", 1.1),
    ("decimal_odds", 1.0),
])
def test_invalid_probability_or_price_is_rejected(field, value):
    payload = {**BASE, field: value}
    with pytest.raises(ValueError):
        assess_market_value(**payload)


def test_probability_interval_must_contain_point_estimate():
    payload = {**BASE, "probability_lower": 0.61}
    with pytest.raises(ValueError, match="contain"):
        assess_market_value(**payload)


def test_no_zero_probability_division():
    payload = {**BASE, "model_probability": 0.0, "probability_lower": 0.0,
               "probability_upper": 0.0, "decimal_odds": 4.0}
    result = assess_market_value(**payload)
    assert result["fair_odds_from_model"] is None
