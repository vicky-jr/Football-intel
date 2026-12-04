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
    monkeypatch.setenv("FOOTBALL_INTEL_VERIFIED_RESULT_SOURCES", "official-result-review")
    monkeypatch.setenv("FOOTBALL_INTEL_VERIFIED_RESULT_SOURCE_HOSTS", '{"official-result-review":["results.example.org"]}')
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
            "source_url": "https://results.example.org/match/123",
            "verification_note": "Checked the final score against the competition's official match report.",
        },
    )
    assert verified.status_code == 200
    assert verified.json()["verified"] is True
    evaluable = client.get(
        "/api/v1/models/predictions/evaluable", params={"owner_id": "account-A"}
    )
    assert len(evaluable.json()["forecasts"]) == 1



def test_account_ledger_evaluation_scores_only_verified_outcomes(monkeypatch, tmp_path):
    monkeypatch.setattr(features, "DB_PATH", str(tmp_path / "app.sqlite3"))
    monkeypatch.setenv("FOOTBALL_INTEL_MODEL_REGISTRY_TOKEN", "test-operator-secret")
    monkeypatch.setenv("FOOTBALL_INTEL_VERIFIED_RESULT_SOURCES", "official-result-review")
    monkeypatch.setenv("FOOTBALL_INTEL_VERIFIED_RESULT_SOURCE_HOSTS", '{"official-result-review":["results.example.org"]}')
    for forecast_id, event_id, predicted_at in [
        ("forecast-A", "event-A", "2026-12-01T10:00:00Z"),
        ("forecast-B", "event-B", "2026-12-02T10:00:00Z"),
    ]:
        created = client.post("/api/v1/models/predictions", json={
            **forecast_payload(
                canonical_event_id=event_id,
                predicted_at=predicted_at,
                event_start=predicted_at.replace("10:00:00", "18:00:00"),
            ),
            "owner_id": "account-A",
            "forecast_id": forecast_id,
        })
        assert created.status_code == 200

    provisional = client.post(
        "/api/v1/models/predictions/forecast-B/outcomes",
        params={"owner_id": "account-A"},
        json={
            "outcome": "away",
            "observed_at": "2026-12-02T20:00:00Z",
            "source_name": "user-submitted",
        },
    )
    assert provisional.status_code == 200

    verified = client.post(
        "/api/v1/models/predictions/forecast-A/verified-outcomes",
        params={"owner_id": "account-A"},
        headers={"X-Model-Registry-Token": "test-operator-secret"},
        json={
            "outcome": "home",
            "observed_at": "2026-12-01T20:00:00Z",
            "source_name": "official-result-review",
            "source_url": "https://results.example.org/match/123",
            "verification_note": "Checked the final score against the competition's official match report.",
        },
    )
    assert verified.status_code == 200

    result = client.get(
        "/api/v1/models/predictions/evaluation",
        params={"owner_id": "account-A"},
    )
    assert result.status_code == 200
    body = result.json()
    assert body["status"] == "evaluated"
    assert body["sample_size"] == 1
    assert body["metrics"]["sample_size"] == 1
    assert body["excluded_outcomes"]["provisional"] == 1
    assert body["excluded_outcomes"]["unrecorded"] == 0

    other_owner = client.get(
        "/api/v1/models/predictions/evaluation",
        params={"owner_id": "account-B"},
    )
    assert other_owner.status_code == 200
    assert other_owner.json()["sample_size"] == 0


def test_account_ledger_evaluation_reports_insufficient_data_until_verified(monkeypatch, tmp_path):
    monkeypatch.setattr(features, "DB_PATH", str(tmp_path / "app.sqlite3"))
    created = client.post("/api/v1/models/predictions", json={
        **forecast_payload(), "owner_id": "account-A", "forecast_id": "forecast-A"
    })
    assert created.status_code == 200

    result = client.get(
        "/api/v1/models/predictions/evaluation",
        params={"owner_id": "account-A"},
    )
    assert result.status_code == 200
    assert result.json()["status"] == "insufficient_data"
    assert result.json()["metrics"] is None
    assert result.json()["excluded_outcomes"]["unrecorded"] == 1



def test_recorded_baseline_creates_three_account_scoped_experimental_forecasts(monkeypatch, tmp_path):
    monkeypatch.setattr(features, "DB_PATH", str(tmp_path / "app.sqlite3"))
    payload = {
        "owner_id": "account-A",
        "canonical_event_id": "premier-league:event-123",
        "sport": "football",
        "competition": "Premier League",
        "event_start": "2026-12-10T18:00:00Z",
        "analysis": {
            "home": {
                "name": "Home FC",
                "avg_goals_scored": 1.8,
                "avg_goals_conceded": 0.8,
                "form_points_per_game": 2.1,
            },
            "away": {
                "name": "Away FC",
                "avg_goals_scored": 1.1,
                "avg_goals_conceded": 1.4,
                "form_points_per_game": 1.2,
            },
            "home_advantage": 1.12,
        },
    }

    response = client.post("/api/v1/analysis/recorded-baseline", json=payload)
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "recorded_experimental_baseline"
    assert body["forecast_count"] == 3
    assert "not calibrated" in body["model_notice"]

    forecasts = client.get(
        "/api/v1/models/predictions", params={"owner_id": "account-A"}
    ).json()["forecasts"]
    assert len(forecasts) == 3
    assert {item["market_key"] for item in forecasts} == {
        "three_way_result", "total_goals_2_5", "both_teams_to_score"
    }
    for forecast in forecasts:
        assert forecast["canonical_event_id"] == "premier-league:event-123"
        assert forecast["model_id"] == "poisson-baseline-experimental"
        assert abs(sum(forecast["probabilities"].values()) - 1.0) < 1e-6
        assert forecast["outcome_status"] == "unrecorded"
        assert forecast["evidence"][0]["kind"] == "user_supplied_team_statistics"

    other_account = client.get(
        "/api/v1/models/predictions", params={"owner_id": "account-B"}
    ).json()["forecasts"]
    assert other_account == []


def test_recorded_baseline_requires_canonical_event_and_start_time(monkeypatch, tmp_path):
    monkeypatch.setattr(features, "DB_PATH", str(tmp_path / "app.sqlite3"))
    response = client.post("/api/v1/analysis/recorded-baseline", json={
        "owner_id": "account-A",
        "analysis": {
            "home": {
                "name": "Home FC",
                "avg_goals_scored": 1.8,
                "avg_goals_conceded": 0.8,
                "form_points_per_game": 2.1,
            },
            "away": {
                "name": "Away FC",
                "avg_goals_scored": 1.1,
                "avg_goals_conceded": 1.4,
                "form_points_per_game": 1.2,
            },
        },
    })
    assert response.status_code == 422



def test_verified_outcome_fails_closed_without_source_allowlist(monkeypatch, tmp_path):
    monkeypatch.setattr(features, "DB_PATH", str(tmp_path / "app.sqlite3"))
    monkeypatch.setenv("FOOTBALL_INTEL_MODEL_REGISTRY_TOKEN", "test-operator-secret")
    monkeypatch.delenv("FOOTBALL_INTEL_VERIFIED_RESULT_SOURCES", raising=False)
    client.post("/api/v1/models/predictions", json={
        **forecast_payload(), "owner_id": "account-A", "forecast_id": "forecast-A"
    })
    response = client.post(
        "/api/v1/models/predictions/forecast-A/verified-outcomes",
        params={"owner_id": "account-A"},
        headers={"X-Model-Registry-Token": "test-operator-secret"},
        json={
            "outcome": "home", "observed_at": "2026-12-01T20:00:00Z",
            "source_name": "official-result-review",
            "source_url": "https://results.example.org/match/123",
            "verification_note": "Checked official final score and match report.",
        },
    )
    assert response.status_code == 503
    assert response.json()["detail"] == "verified_result_sources_not_configured"


def test_verified_outcome_rejects_unapproved_source_and_missing_provenance(monkeypatch, tmp_path):
    monkeypatch.setattr(features, "DB_PATH", str(tmp_path / "app.sqlite3"))
    monkeypatch.setenv("FOOTBALL_INTEL_MODEL_REGISTRY_TOKEN", "test-operator-secret")
    monkeypatch.setenv("FOOTBALL_INTEL_VERIFIED_RESULT_SOURCES", "official-result-review")
    client.post("/api/v1/models/predictions", json={
        **forecast_payload(), "owner_id": "account-A", "forecast_id": "forecast-A"
    })
    headers = {"X-Model-Registry-Token": "test-operator-secret"}
    base = {"outcome": "home", "observed_at": "2026-12-01T20:00:00Z"}
    unapproved = client.post(
        "/api/v1/models/predictions/forecast-A/verified-outcomes",
        params={"owner_id": "account-A"}, headers=headers,
        json={**base, "source_name": "random-blog",
              "source_url": "https://example.org/result",
              "verification_note": "Checked the final score against a report."},
    )
    assert unapproved.status_code == 422
    missing_note = client.post(
        "/api/v1/models/predictions/forecast-A/verified-outcomes",
        params={"owner_id": "account-A"}, headers=headers,
        json={**base, "source_name": "official-result-review",
              "source_url": "http://results.example.org/match/123"},
    )
    assert missing_note.status_code == 422

 
def test_verified_result_rejects_source_url_host_mismatch(monkeypatch, tmp_path):
    monkeypatch.setattr(features, "DB_PATH", str(tmp_path / "app.sqlite3"))
    monkeypatch.setenv("FOOTBALL_INTEL_MODEL_REGISTRY_TOKEN", "test-operator-secret")
    monkeypatch.setenv("FOOTBALL_INTEL_VERIFIED_RESULT_SOURCES", "official-result-review")
    monkeypatch.setenv("FOOTBALL_INTEL_VERIFIED_RESULT_SOURCE_HOSTS", '{"official-result-review":["results.example.org"]}')
    client.post("/api/v1/models/predictions", json={
        **forecast_payload(), "owner_id": "account-A", "forecast_id": "forecast-A"
    })
    response = client.post(
        "/api/v1/models/predictions/forecast-A/verified-outcomes",
        params={"owner_id": "account-A"},
        headers={"X-Model-Registry-Token": "test-operator-secret"},
        json={
            "outcome": "home", "observed_at": "2026-12-01T20:00:00Z",
            "source_name": "official-result-review",
            "source_url": "https://attacker.example.org/fake-result",
            "verification_note": "Checked the final score against the competition's official match report.",
        },
    )
    assert response.status_code == 422
    assert "host is not approved" in response.text


def test_verified_result_requires_source_host_mapping(monkeypatch, tmp_path):
    monkeypatch.setattr(features, "DB_PATH", str(tmp_path / "app.sqlite3"))
    monkeypatch.setenv("FOOTBALL_INTEL_MODEL_REGISTRY_TOKEN", "test-operator-secret")
    monkeypatch.setenv("FOOTBALL_INTEL_VERIFIED_RESULT_SOURCES", "official-result-review")
    monkeypatch.delenv("FOOTBALL_INTEL_VERIFIED_RESULT_SOURCE_HOSTS", raising=False)
    client.post("/api/v1/models/predictions", json={
        **forecast_payload(), "owner_id": "account-A", "forecast_id": "forecast-A"
    })
    response = client.post(
        "/api/v1/models/predictions/forecast-A/verified-outcomes",
        params={"owner_id": "account-A"},
        headers={"X-Model-Registry-Token": "test-operator-secret"},
        json={
            "outcome": "home", "observed_at": "2026-12-01T20:00:00Z",
            "source_name": "official-result-review",
            "source_url": "https://results.example.org/match/123",
            "verification_note": "Checked the final score against the competition's official match report.",
        },
    )
    assert response.status_code == 503
    assert response.json()["detail"] == "verified_result_source_hosts_not_configured"


def test_authenticated_owner_identity_overrides_caller_supplied_owner(monkeypatch):
    from types import SimpleNamespace
    monkeypatch.setattr(features, "AUTH_REQUIRED", True)
    request = SimpleNamespace(state=SimpleNamespace(
        user={"user_id": "session-account-A"}
    ))
    assert features._owner_from_request(
        request, "attacker-selected-account-B"
    ) == "session-account-A"


def test_production_owner_resolution_fails_closed_without_session(monkeypatch):
    from types import SimpleNamespace
    from fastapi import HTTPException
    monkeypatch.setattr(features, "AUTH_REQUIRED", True)
    request = SimpleNamespace(state=SimpleNamespace())
    try:
        features._owner_from_request(request, "caller-supplied-account")
    except HTTPException as exc:
        assert exc.status_code == 401
        assert exc.detail == "authentication_required"
    else:
        raise AssertionError("production owner resolution must require a session")


def test_development_owner_resolution_requires_explicit_owner(monkeypatch):
    from types import SimpleNamespace
    from fastapi import HTTPException
    monkeypatch.setattr(features, "AUTH_REQUIRED", False)
    request = SimpleNamespace(state=SimpleNamespace())
    try:
        features._owner_from_request(request, None)
    except HTTPException as exc:
        assert exc.status_code == 422
        assert exc.detail == "owner_id is required in local development mode"
    else:
        raise AssertionError("development owner resolution must not invent an owner")
