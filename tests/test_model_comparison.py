import pytest

from app.services.backtesting import compare_model_forecasts


def comparison_rows():
    rows = []
    fixtures = [
        ("event-1", "2026-12-01T12:00:00Z", "home", [0.70, 0.20, 0.10]),
        ("event-2", "2026-12-02T12:00:00Z", "away", [0.10, 0.20, 0.70]),
        ("event-3", "2026-12-03T12:00:00Z", "draw", [0.20, 0.60, 0.20]),
        ("event-4", "2026-12-04T12:00:00Z", "home", [0.65, 0.20, 0.15]),
        ("event-5", "2026-12-05T12:00:00Z", "away", [0.15, 0.20, 0.65]),
    ]
    for model_id, version, adjustment in [
        ("model-a", "1.0", 0.0),
        ("model-b", "2.0", 0.05),
    ]:
        for event_id, start, outcome, base in fixtures:
            probabilities = [max(0.01, p + (adjustment if i == {"home": 0, "draw": 1, "away": 2}[outcome] else -adjustment / 2)) for i, p in enumerate(base)]
            total = sum(probabilities)
            probabilities = [p / total for p in probabilities]
            rows.append({
                "model_id": model_id,
                "model_version": version,
                "canonical_event_id": event_id,
                "event_start": start,
                "predicted_at": "2026-11-30T10:00:00Z",
                "market_key": "three_way_result",
                "selection_key": "full_time",
                "probabilities": dict(zip(["home", "draw", "away"], probabilities)),
                "outcome": outcome,
                "outcome_verified": True,
            })
    return rows


def test_models_are_compared_on_identical_verified_event_market_intersection():
    rows = comparison_rows()
    rows.append({**rows[0], "canonical_event_id": "event-extra"})
    result = compare_model_forecasts(rows, class_order=["home", "draw", "away"])
    assert result["status"] == "compared"
    assert result["common_sample_size"] == 5
    assert all(model["matched_sample_size"] == 5 for model in result["models"])
    assert result["paired_deltas"]["model-b@2.0"]["reference_model"] == "model-a@1.0"


def test_unverified_forecasts_are_excluded_from_model_comparison():
    rows = comparison_rows()
    rows.append({**rows[0], "model_id": "model-a", "canonical_event_id": "unverified"})
    rows[-1]["outcome_verified"] = False
    result = compare_model_forecasts(rows, class_order=["home", "draw", "away"])
    assert result["rejected_unverified_count"] == 1
    assert result["common_sample_size"] == 5


def test_comparison_reports_insufficient_common_data_instead_of_claiming_win():
    rows = comparison_rows()
    partial = [row for row in rows if row["model_id"] == "model-a"]
    partial += [row for row in rows if row["model_id"] == "model-b"][:2]
    result = compare_model_forecasts(
        partial,
        class_order=["home", "draw", "away"],
        minimum_common_events=5,
    )
    assert result["status"] == "insufficient_common_data"
    assert result["common_sample_size"] == 2


def test_comparison_rejects_duplicate_forecast_for_same_model_and_market_key():
    rows = comparison_rows()
    rows.append(rows[0].copy())
    with pytest.raises(ValueError, match="duplicate forecast"):
        compare_model_forecasts(rows, class_order=["home", "draw", "away"])


def test_comparison_requires_exact_market_identity_and_two_models():
    rows = comparison_rows()
    rows = [row for row in rows if row["model_id"] == "model-a"]
    result = compare_model_forecasts(rows, class_order=["home", "draw", "away"])
    assert result["status"] == "insufficient_models"



def test_comparison_normalizes_equivalent_event_start_timezones():
    rows = comparison_rows()
    for row in rows:
        if row["model_id"] == "model-b":
            row["event_start"] = row["event_start"].replace("Z", "+00:00")
    result = compare_model_forecasts(rows, class_order=["home", "draw", "away"])
    assert result["common_sample_size"] == 5


def test_comparison_rejects_forecast_at_exact_event_start():
    rows = comparison_rows()
    rows[0]["predicted_at"] = rows[0]["event_start"]
    with pytest.raises(ValueError, match="strictly before"):
        compare_model_forecasts(rows, class_order=["home", "draw", "away"])
