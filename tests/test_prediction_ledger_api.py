from fastapi.testclient import TestClient

from app.main import app
from app.api import features


client = TestClient(app)


def forecast_payload(**overrides):
    payload = {
        "canonical_event_id": "event-1",
        "sport": "football",
        "competition": "Premier League",
        "market_key": "three_way_result",
        "selection_key": "full_time",
        "predicted_at": "2026-12-01T10:00:00Z",
        "event_start": "2026-12-01T18:00:00Z",
        "probabilities": {"home": 0.6, "draw": 0.2, "away": 0.2},
        "offered_odds": {"home": 1.8, "draw": 3.5, "away": 4.2},
        "model_id": "baseline",
        "model_version": "0.1.0",
        "evidence": [{"kind": "source", "ref": "evidence-1"}],
        "source_refs": [],
    }
    payload.update(overrides)
    return payload


def test_prediction_ledgers_are_isolated_per_owner(monkeypatch, tmp_path):
    monkeypatch.setattr(features, "DB_PATH", str(tmp_path / "app.sqlite3"))
    first = client.post("/api/v1/models/predictions", json={
        **forecast_payload(), "owner_id": "account-A", "forecast_id": "forecast-A"
    })
    assert first.status_code == 200

    owner_a = client.get("/api/v1/models/predictions", params={"owner_id": "account-A"})
    owner_b = client.get("/api/v1/models/predictions", params={"owner_id": "account-B"})
    assert len(owner_a.json()["forecasts"]) == 1
    assert owner_b.json()["forecasts"] == []

    hidden = client.get(
        "/api/v1/models/predictions/forecast-A", params={"owner_id": "account-B"}
    )
    assert hidden.status_code == 404


def test_user_cannot_self_mark_prediction_outcome_verified(monkeypatch, tmp_path):
    monkeypatch.setattr(features, "DB_PATH", str(tmp_path / "app.sqlite3"))
    created = client.post("/api/v1/models/predictions", json={
        **forecast_payload(), "owner_id": "account-A", "forecast_id": "forecast-A"
    })
    assert created.status_code == 200

    outcome = client.post(
        "/api/v1/models/predictions/forecast-A/outcomes",
        params={"owner_id": "account-A"},
        json={
            "outcome": "home",
            "observed_at": "2026-12-01T20:00:00Z",
            "source_name": "user-submitted",
            "verified": True,
        },
    )
    assert outcome.status_code == 200
    assert outcome.json()["verified"] is False
    evaluable = client.get(
        "/api/v1/models/predictions/evaluable", params={"owner_id": "account-A"}
    )
    assert evaluable.json()["forecasts"] == []


def test_operator_can_append_verified_outcome_for_one_owner(monkeypatch, tmp_path):
    monkeypatch.setattr(features, "DB_PATH", str(tmp_path / "app.sqlite3"))
    monkeypatch.setenv("FOOTBALL_INTEL_MODEL_REGISTRY_TOKEN", "test-operator-secret")
    created = client.post("/api/v1/models/predictions", json={
        **forecast_payload(), "owner_id": "account-A", "forecast_id": "forecast-A"
    })
    assert created.status_code == 200

    verified = client.post(
        "/api/v1/models/predictions/forecast-A/verified-outcomes",
        params={"owner_id": "account-A"},
        headers={"X-Model-Registry-Token": "test-operator-secret"},
        json={
            "outcome": "home",
            "observed_at": "2026-12-01T20:00:00Z",
            "source_name": "official-result-review",
        },
    )
    assert verified.status_code == 200
    assert verified.json()["verified"] is True
    evaluable = client.get(
        "/api/v1/models/predictions/evaluable", params={"owner_id": "account-A"}
    )
    assert len(evaluable.json()["forecasts"]) == 1
