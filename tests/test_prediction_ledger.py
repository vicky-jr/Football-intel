import sqlite3

import pytest

from app.services.prediction_ledger import PredictionLedger


def ledger(tmp_path):
    return PredictionLedger(tmp_path / "predictions.sqlite3")


def record(ledger, **overrides):
    values = {
        "forecast_id": "forecast-1",
        "canonical_event_id": "event-1",
        "sport": "football",
        "competition": "Premier League",
        "market_key": "match_winner",
        "selection_key": "home",
        "predicted_at": "2026-12-01T10:00:00Z",
        "event_start": "2026-12-01T18:00:00Z",
        "probabilities": {"home": 0.6, "draw": 0.2, "away": 0.2},
        "offered_odds": {"home": 1.8, "draw": 3.5, "away": 4.2},
        "model_id": "football-outcome",
        "model_version": "0.1.0",
        "feature_snapshot_id": "snapshot-abc",
        "evidence": [{"kind": "team_news", "ref": "source-1"}],
        "source_refs": [{"source": "provider-a", "observed_at": "2026-12-01T09:30:00Z"}],
    }
    values.update(overrides)
    return ledger.record_forecast(**values)


def test_forecast_is_persisted_with_complete_provenance(tmp_path):
    store = ledger(tmp_path)
    item = record(store)
    assert item["forecast_id"] == "forecast-1"
    assert item["probabilities"]["home"] == 0.6
    assert item["offered_odds"]["home"] == 1.8
    assert item["model_version"] == "0.1.0"
    assert item["feature_snapshot_id"] == "snapshot-abc"
    assert item["outcome_status"] == "unrecorded"
    assert item["payload_sha256"]


def test_identical_forecast_id_is_idempotent_but_changed_payload_is_rejected(tmp_path):
    store = ledger(tmp_path)
    first = record(store)
    second = record(store)
    assert second["forecast_id"] == first["forecast_id"]
    assert len(store.list_forecasts()) == 1
    with pytest.raises(ValueError, match="different content"):
        record(store, probabilities={"home": 0.7, "draw": 0.1, "away": 0.2})


def test_forecast_rejects_temporal_leakage_and_naive_timestamps(tmp_path):
    store = ledger(tmp_path)
    with pytest.raises(ValueError, match="leakage"):
        record(store, predicted_at="2026-12-01T19:00:00Z")
    with pytest.raises(ValueError, match="strictly before"):
        record(store, predicted_at="2026-12-01T18:00:00Z")
    with pytest.raises(ValueError, match="timezone"):
        record(store, predicted_at="2026-12-01T10:00:00")


@pytest.mark.parametrize("probabilities", [
    {"home": 0.5, "draw": 0.2, "away": 0.2},
    {"home": 1.2, "draw": -0.1, "away": -0.1},
    {"home": True, "draw": 0, "away": 0},
    {"home": float("nan"), "draw": 0, "away": 0},
])
def test_invalid_probability_distributions_are_rejected(tmp_path, probabilities):
    with pytest.raises(ValueError):
        record(ledger(tmp_path), probabilities=probabilities)


def test_outcome_requires_existing_forecast_and_post_event_observation(tmp_path):
    store = ledger(tmp_path)
    with pytest.raises(KeyError, match="forecast"):
        store.record_outcome(
            forecast_id="missing", outcome="home",
            observed_at="2026-12-01T20:00:00Z", source_name="official",
        )
    record(store)
    with pytest.raises(ValueError, match="precede event start"):
        store.record_outcome(
            forecast_id="forecast-1", outcome="home",
            observed_at="2026-12-01T17:59:00Z", source_name="official",
        )


def test_outcome_correction_appends_history_and_replaces_effective_outcome(tmp_path):
    store = ledger(tmp_path)
    record(store)
    first = store.record_outcome(
        forecast_id="forecast-1", outcome="home",
        observed_at="2026-12-01T20:00:00Z", source_name="league-feed",
        verified=True, source_url="https://example.org/result",
        verification_note="Confirmed against the league official match report.",
    )
    correction = store.record_outcome(
        forecast_id="forecast-1", outcome="draw",
        observed_at="2026-12-02T09:00:00Z", source_name="official-correction",
        verified=True, verification_note="Correction confirmed against the official disciplinary update.",
        supersedes_outcome_id=first["outcome_id"],
        correction_reason="Official result amended after review",
    )
    result = store.get_forecast("forecast-1")
    assert len(result["outcome_history"]) == 2
    assert result["outcome_history"][0]["outcome_id"] == first["outcome_id"]
    assert result["effective_outcome"]["outcome_id"] == correction["outcome_id"]
    assert result["effective_outcome"]["outcome"] == "draw"
    assert result["outcome_status"] == "verified"


def test_conflicting_unsuperseded_outcomes_are_disputed(tmp_path):
    store = ledger(tmp_path)
    record(store)
    for outcome, source in [("home", "source-a"), ("away", "source-b")]:
        store.record_outcome(
            forecast_id="forecast-1", outcome=outcome,
            observed_at="2026-12-01T20:00:00Z", source_name=source,
        )
    result = store.get_forecast("forecast-1")
    assert result["outcome_status"] == "disputed"
    assert result["effective_outcome"] is None


def test_forecast_and_outcome_rows_are_append_only(tmp_path):
    path = tmp_path / "predictions.sqlite3"
    store = PredictionLedger(path)
    record(store)
    outcome = store.record_outcome(
        forecast_id="forecast-1", outcome="home",
        observed_at="2026-12-01T20:00:00Z", source_name="official",
    )
    with sqlite3.connect(path) as db:
        with pytest.raises(sqlite3.IntegrityError, match="immutable"):
            db.execute("UPDATE prediction_forecasts SET model_version='tampered'")
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            db.execute("DELETE FROM prediction_outcomes WHERE outcome_id=?", (outcome["outcome_id"],))


def test_outcome_correction_must_reference_same_forecast(tmp_path):
    store = ledger(tmp_path)
    record(store)
    record(store, forecast_id="forecast-2", canonical_event_id="event-2")
    prior = store.record_outcome(
        forecast_id="forecast-1", outcome="home",
        observed_at="2026-12-01T20:00:00Z", source_name="official",
    )
    with pytest.raises(ValueError, match="same forecast"):
        store.record_outcome(
            forecast_id="forecast-2", outcome="draw",
            observed_at="2026-12-01T20:00:00Z", source_name="correction",
            supersedes_outcome_id=prior["outcome_id"], correction_reason="wrong event",
        )


def test_list_forecasts_filters_by_event_and_model(tmp_path):
    store = ledger(tmp_path)
    record(store)
    record(store, forecast_id="forecast-2", canonical_event_id="event-2", model_id="basketball")
    assert len(store.list_forecasts(canonical_event_id="event-1")) == 1
    assert len(store.list_forecasts(model_id="basketball")) == 1



def test_evaluation_view_includes_only_verified_non_disputed_outcomes(tmp_path):
    store = ledger(tmp_path)
    record(store)
    store.record_outcome(
        forecast_id="forecast-1", outcome="home",
        observed_at="2026-12-01T20:00:00Z", source_name="official",
        verified=True, verification_note="Confirmed against the official competition result page.",
    )
    assert len(store.list_evaluable_forecasts()) == 1
    assert store.list_evaluable_forecasts()[0]["outcome_verified"] is True

    record(store, forecast_id="forecast-2", canonical_event_id="event-2")
    store.record_outcome(
        forecast_id="forecast-2", outcome="away",
        observed_at="2026-12-01T20:00:00Z", source_name="unverified-feed",
        verified=False,
    )
    assert [item["forecast_id"] for item in store.list_evaluable_forecasts()] == ["forecast-1"]

    record(store, forecast_id="forecast-3", canonical_event_id="event-3")
    for outcome, source in [("home", "feed-a"), ("away", "feed-b")]:
        store.record_outcome(
            forecast_id="forecast-3", outcome=outcome,
            observed_at="2026-12-01T20:00:00Z", source_name=source,
            verified=True, verification_note="Confirmed against independent official event result evidence.",
        )
    assert [item["forecast_id"] for item in store.list_evaluable_forecasts()] == ["forecast-1"]


def test_in_memory_ledger_keeps_database_alive_across_connections():
    store = PredictionLedger(":memory:")
    try:
        item = record(store)
        assert store.get_forecast(item["forecast_id"])["forecast_id"] == "forecast-1"
    finally:
        store.close()



def test_outcome_must_match_forecast_probability_class(tmp_path):
    store = ledger(tmp_path)
    record(store)
    with pytest.raises(ValueError, match="probability classes"):
        store.record_outcome(
            forecast_id="forecast-1", outcome="void",
            observed_at="2026-12-01T20:00:00Z", source_name="official",
        )


def test_correction_chain_must_be_linear_and_chronological(tmp_path):
    store = ledger(tmp_path)
    record(store)
    first = store.record_outcome(
        forecast_id="forecast-1", outcome="home",
        observed_at="2026-12-01T20:00:00Z", source_name="feed-a",
    )
    second = store.record_outcome(
        forecast_id="forecast-1", outcome="draw",
        observed_at="2026-12-02T09:00:00Z", source_name="official",
        supersedes_outcome_id=first["outcome_id"],
        correction_reason="official correction",
    )
    with pytest.raises(ValueError, match="current outcome"):
        store.record_outcome(
            forecast_id="forecast-1", outcome="away",
            observed_at="2026-12-03T09:00:00Z", source_name="second correction",
            supersedes_outcome_id=first["outcome_id"],
            correction_reason="attempted branch",
        )
    with pytest.raises(ValueError, match="cannot precede"):
        store.record_outcome(
            forecast_id="forecast-1", outcome="away",
            observed_at="2026-12-01T21:00:00Z", source_name="backdated correction",
            supersedes_outcome_id=second["outcome_id"],
            correction_reason="backdated",
        )


def test_prediction_ledger_listing_supports_stable_offset_pagination(tmp_path):
    store = ledger(tmp_path)
    for index in range(3):
        record(
            store,
            forecast_id=f"forecast-{index}",
            canonical_event_id=f"event-{index}",
            predicted_at=f"2026-12-01T10:0{index}:00Z",
        )
    first_page = store.list_forecasts(limit=2, offset=0)
    second_page = store.list_forecasts(limit=2, offset=2)
    assert [item["forecast_id"] for item in first_page] == ["forecast-2", "forecast-1"]
    assert [item["forecast_id"] for item in second_page] == ["forecast-0"]
    with pytest.raises(ValueError, match="offset"):
        store.list_forecasts(offset=-1)


def test_verified_outcome_persists_verification_note_and_hashes_it(tmp_path):
    store = ledger(tmp_path)
    record(store)
    note = "Confirmed against the official competition result page."
    outcome = store.record_outcome(
        forecast_id="forecast-1", outcome="home",
        observed_at="2026-12-01T20:00:00Z", source_name="official",
        source_url="https://example.org/result", verified=True,
        verification_note=note,
    )
    assert outcome["verification_note"] == note
    assert outcome["payload_sha256"]
    assert store.get_forecast("forecast-1")["effective_outcome"]["verification_note"] == note


def test_verified_outcome_requires_persistable_verification_note(tmp_path):
    store = ledger(tmp_path)
    record(store)
    with pytest.raises(ValueError, match="verification_note"):
        store.record_outcome(
            forecast_id="forecast-1", outcome="home",
            observed_at="2026-12-01T20:00:00Z", source_name="official",
            verified=True, source_url="https://example.org/result",
        )
