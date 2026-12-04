import sqlite3
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services.temporal_model_registry import TemporalModelRegistry


client = TestClient(app)


def snapshot_payload(snapshot_id=None):
    return {
        "snapshot_id": snapshot_id or "snap-" + uuid4().hex,
        "entity_type": "event",
        "entity_id": "event-123",
        "feature_set": "football-prematch-core",
        "schema_version": "1.0.0",
        "as_of": "2026-11-29T10:00:00Z",
        "event_start": "2026-11-29T16:00:00+00:00",
        "features": {"home_form_points": 12, "away_form_points": 8},
        "source_observations": [{
            "source_id": "official-source:lineup-42",
            "observed_at": "2026-11-29T09:45:00Z",
            "retrieved_at": "2026-11-29T09:50:00Z",
            "source_version": "v3",
        }],
    }


def model_payload():
    return {
        "model_id": "football-match-outcome-baseline",
        "version": "0.1.0",
        "task": "three_way_match_outcome",
        "sport": "football",
        "market_family": "match_result",
        "model_family": "poisson_baseline",
        "feature_schema_version": "1.0.0",
        "training_started_at": "2026-01-01T00:00:00Z",
        "training_ended_at": "2026-10-01T00:00:00Z",
        "registered_at": "2026-11-01T00:00:00Z",
        "artifact_sha256": "a" * 64,
        "model_card": {"description": "Experimental baseline"},
        "evaluation_summary": {"status": "not_evaluated"},
    }


def test_feature_snapshot_is_idempotent_and_content_addressed(tmp_path):
    store = TemporalModelRegistry(tmp_path / "registry.sqlite3")
    payload = snapshot_payload()
    first = store.create_feature_snapshot(payload)
    second = store.create_feature_snapshot(payload)
    assert first["content_sha256"] == second["content_sha256"]
    assert first["immutable"] is True
    assert first["features"]["home_form_points"] == 12

    changed = snapshot_payload(payload["snapshot_id"])
    changed["features"]["home_form_points"] = 99
    with pytest.raises(ValueError, match="different immutable content"):
        store.create_feature_snapshot(changed)


def test_feature_snapshot_rejects_temporal_leakage_and_future_sources(tmp_path):
    store = TemporalModelRegistry(tmp_path / "registry.sqlite3")
    payload = snapshot_payload()
    payload["as_of"] = "2026-11-29T17:00:00Z"
    with pytest.raises(ValueError, match="after event_start"):
        store.create_feature_snapshot(payload)

    payload = snapshot_payload()
    payload["source_observations"][0]["observed_at"] = "2026-11-29T10:01:00Z"
    with pytest.raises(ValueError, match="cannot be after snapshot"):
        store.create_feature_snapshot(payload)


def test_feature_snapshot_requires_timezone_aware_timestamps(tmp_path):
    store = TemporalModelRegistry(tmp_path / "registry.sqlite3")
    payload = snapshot_payload()
    payload["as_of"] = "2026-11-29T10:00:00"
    with pytest.raises(ValueError, match="include a timezone"):
        store.create_feature_snapshot(payload)


def test_feature_snapshots_are_immutable_at_database_level(tmp_path):
    path = tmp_path / "registry.sqlite3"
    store = TemporalModelRegistry(path)
    record = store.create_feature_snapshot(snapshot_payload())
    with pytest.raises(sqlite3.IntegrityError, match="immutable"):
        with store._connection() as db:
            db.execute(
                "UPDATE feature_snapshots SET features_json = '{}' WHERE snapshot_id = ?",
                (record["snapshot_id"],),
            )
    with pytest.raises(sqlite3.IntegrityError, match="immutable"):
        with store._connection() as db:
            db.execute(
                "DELETE FROM feature_snapshots WHERE snapshot_id = ?",
                (record["snapshot_id"],),
            )


def test_model_versions_start_as_candidates_and_are_immutable(tmp_path):
    path = tmp_path / "registry.sqlite3"
    store = TemporalModelRegistry(path)
    payload = model_payload()
    model = store.register_model_version(payload)
    assert model["lifecycle_status"] == "candidate"
    assert model["evaluation_summary"]["status"] == "not_evaluated"
    assert model["artifact_sha256"] == "a" * 64

    with pytest.raises(ValueError, match="already exist"):
        store.register_model_version(payload)

    with pytest.raises(sqlite3.IntegrityError, match="immutable"):
        with store._connection() as db:
            db.execute(
                "UPDATE model_versions SET lifecycle_status = 'validated' WHERE model_id = ?",
                (model["model_id"],),
            )


def test_model_registration_rejects_bad_digest_and_future_training(tmp_path):
    store = TemporalModelRegistry(tmp_path / "registry.sqlite3")
    payload = model_payload()
    payload["artifact_sha256"] = "not-a-digest"
    with pytest.raises(ValueError, match="SHA-256"):
        store.register_model_version(payload)

    payload = model_payload()
    payload["training_ended_at"] = "2026-12-01T00:00:00Z"
    with pytest.raises(ValueError, match="after registered_at"):
        store.register_model_version(payload)

    payload = model_payload()
    payload["lifecycle_status"] = "validated"
    with pytest.raises(ValueError, match="must start as candidate"):
        store.register_model_version(payload)


def test_model_registry_filters_by_sport_and_market_family(tmp_path):
    store = TemporalModelRegistry(tmp_path / "registry.sqlite3")
    store.register_model_version(model_payload())
    assert len(store.list_model_versions(sport="football", market_family="match_result")) == 1
    assert store.list_model_versions(sport="basketball") == []


def test_model_registry_api_fails_closed_without_operator_token(monkeypatch, tmp_path):
    from app.api import features

    monkeypatch.setattr(features, "temporal_model_registry", TemporalModelRegistry(tmp_path / "api.sqlite3"))
    monkeypatch.delenv("FOOTBALL_INTEL_MODEL_REGISTRY_TOKEN", raising=False)
    response = client.post("/api/v1/models/feature-snapshots", json=snapshot_payload())
    assert response.status_code == 503

    monkeypatch.setenv("FOOTBALL_INTEL_MODEL_REGISTRY_TOKEN", "test-operator-secret")
    denied = client.post(
        "/api/v1/models/feature-snapshots",
        headers={"X-Model-Registry-Token": "wrong"},
        json=snapshot_payload(),
    )
    assert denied.status_code == 403

    payload = snapshot_payload()
    accepted = client.post(
        "/api/v1/models/feature-snapshots",
        headers={"X-Model-Registry-Token": "test-operator-secret"},
        json=payload,
    )
    assert accepted.status_code == 200
    assert accepted.json()["immutable"] is True

    registered = client.post(
        "/api/v1/models/registry",
        headers={"X-Model-Registry-Token": "test-operator-secret"},
        json=model_payload(),
    )
    assert registered.status_code == 200
    assert registered.json()["lifecycle_status"] == "candidate"


def test_feature_snapshot_tracks_per_feature_source_lineage_and_unlinked_features(tmp_path):
    store = TemporalModelRegistry(tmp_path / "registry.sqlite3")
    payload = snapshot_payload()
    payload["feature_lineage"] = {"home_form_points": ["official-source:lineup-42"]}
    record = store.create_feature_snapshot(payload)
    assert record["feature_lineage"] == {
        "home_form_points": ["official-source:lineup-42"]
    }
    assert record["unlinked_features"] == ["away_form_points"]
    assert record["lineage_status"] == "incomplete"


def test_feature_snapshot_reports_complete_lineage_when_every_feature_is_linked(tmp_path):
    store = TemporalModelRegistry(tmp_path / "registry.sqlite3")
    payload = snapshot_payload()
    payload["feature_lineage"] = {
        "home_form_points": ["official-source:lineup-42"],
        "away_form_points": ["official-source:lineup-42"],
    }
    record = store.create_feature_snapshot(payload)
    assert record["unlinked_features"] == []
    assert record["lineage_status"] == "complete"


def test_feature_snapshot_rejects_lineage_to_unknown_source_or_feature(tmp_path):
    store = TemporalModelRegistry(tmp_path / "registry.sqlite3")
    payload = snapshot_payload()
    payload["feature_lineage"] = {"home_form_points": ["missing-source"]}
    with pytest.raises(ValueError, match="unknown source IDs"):
        store.create_feature_snapshot(payload)

    payload = snapshot_payload()
    payload["feature_lineage"] = {"unknown_feature": ["official-source:lineup-42"]}
    with pytest.raises(ValueError, match="unknown features"):
        store.create_feature_snapshot(payload)


def test_feature_snapshot_rejects_empty_and_duplicate_lineage_references(tmp_path):
    store = TemporalModelRegistry(tmp_path / "registry.sqlite3")
    payload = snapshot_payload()
    payload["feature_lineage"] = {"home_form_points": []}
    with pytest.raises(ValueError, match="non-empty list"):
        store.create_feature_snapshot(payload)

    payload = snapshot_payload()
    payload["feature_lineage"] = {
        "home_form_points": ["official-source:lineup-42", "official-source:lineup-42"]
    }
    with pytest.raises(ValueError, match="duplicate source IDs"):
        store.create_feature_snapshot(payload)


def test_feature_snapshot_rejects_non_string_feature_lineage_keys(tmp_path):
    store = TemporalModelRegistry(tmp_path / "registry.sqlite3")
    payload = snapshot_payload()
    payload["feature_lineage"] = {1: ["official-source:lineup-42"]}
    with pytest.raises(ValueError, match="keys must be non-empty strings"):
        store.create_feature_snapshot(payload)


def test_feature_snapshot_rejects_duplicate_source_observation_ids(tmp_path):
    store = TemporalModelRegistry(tmp_path / "registry.sqlite3")
    payload = snapshot_payload()
    payload["source_observations"].append(dict(payload["source_observations"][0]))
    with pytest.raises(ValueError, match="duplicate source_id"):
        store.create_feature_snapshot(payload)


def test_feature_snapshot_eligibility_api_requires_operator_and_fails_closed(monkeypatch, tmp_path):
    from app.api import features

    monkeypatch.setattr(
        features, "temporal_model_registry",
        TemporalModelRegistry(tmp_path / "eligibility-api.sqlite3"),
    )
    monkeypatch.setenv("FOOTBALL_INTEL_MODEL_REGISTRY_TOKEN", "eligibility-secret")
    payload = snapshot_payload()
    payload["feature_lineage"] = {
        "home_form_points": ["official-source:lineup-42"],
        "away_form_points": ["official-source:lineup-42"],
    }
    features.temporal_model_registry.create_feature_snapshot(payload)

    denied = client.post(
        f"/api/v1/models/feature-snapshots/{payload['snapshot_id']}/eligibility",
        json={
            "required_schema_version": "1.0.0",
            "training_started_at": "2026-11-30T00:00:00Z",
        },
    )
    assert denied.status_code == 403

    accepted = client.post(
        f"/api/v1/models/feature-snapshots/{payload['snapshot_id']}/eligibility",
        headers={"X-Model-Registry-Token": "eligibility-secret"},
        json={
            "required_schema_version": "1.0.0",
            "training_started_at": "2026-11-30T00:00:00Z",
        },
    )
    assert accepted.status_code == 200
    assert accepted.json()["eligible_for_training_input"] is True
    assert accepted.json()["status"] == "eligible"


def test_feature_snapshot_eligibility_api_blocks_incomplete_lineage(monkeypatch, tmp_path):
    from app.api import features

    monkeypatch.setattr(
        features, "temporal_model_registry",
        TemporalModelRegistry(tmp_path / "eligibility-blocked-api.sqlite3"),
    )
    monkeypatch.setenv("FOOTBALL_INTEL_MODEL_REGISTRY_TOKEN", "eligibility-secret")
    payload = snapshot_payload()
    features.temporal_model_registry.create_feature_snapshot(payload)

    response = client.post(
        f"/api/v1/models/feature-snapshots/{payload['snapshot_id']}/eligibility",
        headers={"X-Model-Registry-Token": "eligibility-secret"},
        json={
            "required_schema_version": "1.0.0",
            "training_started_at": "2026-11-30T00:00:00Z",
        },
    )
    assert response.status_code == 200
    assert response.json()["eligible_for_training_input"] is False
    assert "feature_source_lineage_incomplete" in response.json()["reasons"]
