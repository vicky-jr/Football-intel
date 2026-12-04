from fastapi.testclient import TestClient

from app.main import app


client = TestClient(app)


def test_market_value_endpoint_returns_value_candidate_when_all_gates_pass():
    response = client.post("/api/v1/analysis/market-value", json={
        "model_probability": 0.60,
        "probability_lower": 0.56,
        "probability_upper": 0.64,
        "decimal_odds": 2.0,
        "model_calibrated": True,
        "market_mapping_verified": True,
        "settlement_verified": True,
        "bookmaker_availability_verified": True,
        "quote_freshness": "fresh",
        "minimum_expected_value": 0.05,
    })
    assert response.status_code == 200
    assert response.json()["status"] == "value_candidate"


def test_market_value_endpoint_abstains_when_market_is_not_verified():
    response = client.post("/api/v1/analysis/market-value", json={
        "model_probability": 0.60,
        "probability_lower": 0.56,
        "probability_upper": 0.64,
        "decimal_odds": 2.0,
        "model_calibrated": True,
        "market_mapping_verified": False,
        "settlement_verified": True,
        "bookmaker_availability_verified": True,
        "quote_freshness": "fresh",
    })
    assert response.status_code == 200
    assert response.json()["status"] == "abstain"
    assert "market_mapping_not_verified" in response.json()["blocking_reasons"]


def test_market_value_endpoint_rejects_invalid_probability():
    response = client.post("/api/v1/analysis/market-value", json={
        "model_probability": 1.2,
        "probability_lower": 0.56,
        "probability_upper": 1.2,
        "decimal_odds": 2.0,
        "model_calibrated": True,
        "market_mapping_verified": True,
        "settlement_verified": True,
        "bookmaker_availability_verified": True,
        "quote_freshness": "fresh",
    })
    assert response.status_code == 422
