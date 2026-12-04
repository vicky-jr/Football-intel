import pytest

from app.services.backtesting import compare_forecasts_to_market_baseline


def market_rows():
    rows = []
    outcomes = ["home", "away", "draw", "home", "away"]
    probs = [
        [0.70, 0.20, 0.10],
        [0.10, 0.20, 0.70],
        [0.20, 0.60, 0.20],
        [0.65, 0.20, 0.15],
        [0.15, 0.20, 0.65],
    ]
    for i, (outcome, values) in enumerate(zip(outcomes, probs), 1):
        rows.append({
            "canonical_event_id": f"event-{i}",
            "event_start": f"2026-12-{i:02d}T12:00:00Z",
            "predicted_at": f"2026-12-{i:02d}T10:00:00Z",
            "market_key": "three_way_result",
            "selection_key": "full_time",
            "probabilities": dict(zip(["home", "draw", "away"], values)),
            "offered_odds": {"home": 1.5, "draw": 4.0, "away": 6.0},
            "odds_bookmaker_id": "bookmaker:test",
            "odds_captured_at": f"2026-12-{i:02d}T09:59:00Z",
            "outcome": outcome,
            "outcome_verified": True,
        })
    return rows


def test_model_is_paired_against_complete_de_vigged_market_baseline():
    result = compare_forecasts_to_market_baseline(
        market_rows(), class_order=["home", "draw", "away"], minimum_common_events=5
    )
    assert result["status"] == "compared"
    assert result["sample_size"] == 5
    assert result["market_baseline_metrics"]["status"] == "evaluated"
    assert result["metric_deltas_model_minus_market"]["multiclass_brier_score"] < 0


def test_unverified_outcomes_and_incomplete_prices_are_excluded():
    rows = market_rows()
    rows[0]["outcome_verified"] = False
    rows[1]["offered_odds"].pop("draw")
    result = compare_forecasts_to_market_baseline(
        rows, class_order=["home", "draw", "away"], minimum_common_events=1
    )
    assert result["sample_size"] == 3
    assert result["rejected_counts"]["unverified_outcome"] == 1
    assert result["rejected_counts"]["missing_or_incomplete_odds"] == 1


def test_invalid_prices_are_excluded_and_sample_shortfall_is_explicit():
    rows = market_rows()
    rows[0]["offered_odds"]["home"] = float("nan")
    result = compare_forecasts_to_market_baseline(
        rows, class_order=["home", "draw", "away"], minimum_common_events=5
    )
    assert result["status"] == "insufficient_common_data"
    assert result["sample_size"] == 4
    assert result["rejected_counts"]["invalid_odds"] == 1


def test_market_baseline_rejects_temporal_leakage():
    rows = market_rows()
    rows[0]["predicted_at"] = rows[0]["event_start"]
    with pytest.raises(ValueError, match="strictly before"):
        compare_forecasts_to_market_baseline(rows, class_order=["home", "draw", "away"])


def test_market_baseline_requires_quote_provenance_and_freshness():
    rows = market_rows()
    rows[0].pop("odds_bookmaker_id")
    rows[1]["odds_captured_at"] = "2026-12-02T09:00:00Z"
    result = compare_forecasts_to_market_baseline(
        rows, class_order=["home", "draw", "away"], minimum_common_events=1
    )
    assert result["sample_size"] == 3
    assert result["rejected_counts"]["missing_quote_provenance"] == 1
    assert result["rejected_counts"]["stale_or_future_quote"] == 1


def test_market_baseline_rejects_quote_captured_after_prediction_time():
    rows = market_rows()
    rows[0]["odds_captured_at"] = "2026-12-01T10:01:00Z"
    result = compare_forecasts_to_market_baseline(
        rows, class_order=["home", "draw", "away"], minimum_common_events=1
    )
    assert result["sample_size"] == 4
    assert result["rejected_counts"]["stale_or_future_quote"] == 1
