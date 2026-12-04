from fastapi.testclient import TestClient

from app.main import app


client = TestClient(app)


def test_market_baseline_api_requires_operator_token(monkeypatch):
    from app.api import features

    monkeypatch.delenv("FOOTBALL_INTEL_MODEL_REGISTRY_TOKEN", raising=False)
    response = client.post("/api/v1/models/market-baseline", json={
        "class_order": ["home", "draw", "away"],
        "forecasts": [],
    })
    assert response.status_code == 503

    monkeypatch.setenv("FOOTBALL_INTEL_MODEL_REGISTRY_TOKEN", "operator-test")
    denied = client.post("/api/v1/models/market-baseline", json={
        "class_order": ["home", "draw", "away"],
        "forecasts": [],
    }, headers={"X-Model-Registry-Token": "wrong"})
    assert denied.status_code == 403


def test_market_baseline_api_returns_insufficient_data(monkeypatch):
    monkeypatch.setenv("FOOTBALL_INTEL_MODEL_REGISTRY_TOKEN", "operator-test")
    response = client.post("/api/v1/models/market-baseline", json={
        "class_order": ["home", "draw", "away"],
        "forecasts": [],
        "minimum_common_events": 30,
    }, headers={"X-Model-Registry-Token": "operator-test"})
    assert response.status_code == 200
    assert response.json()["status"] == "insufficient_common_data"
    assert response.json()["sample_size"] == 0
