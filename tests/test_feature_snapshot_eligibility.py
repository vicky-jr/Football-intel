from app.services.feature_snapshot_eligibility import assess_feature_snapshot_eligibility


def snapshot():
    return {
        "snapshot_id": "snap-1",
        "schema_version": "1.0.0",
        "as_of": "2026-11-29T10:00:00Z",
        "features": {"home_form": 3, "away_form": 2},
        "feature_lineage": {
            "home_form": ["src-1"],
            "away_form": ["src-1"],
        },
        "lineage_status": "complete",
        "source_observations": [{
            "source_id": "src-1",
            "observed_at": "2026-11-29T09:55:00Z",
            "retrieved_at": "2026-11-29T09:56:00Z",
        }],
    }


def assess(record, **overrides):
    return assess_feature_snapshot_eligibility(
        record,
        required_schema_version=overrides.pop("required_schema_version", "1.0.0"),
        training_started_at=overrides.pop("training_started_at", "2026-11-30T00:00:00Z"),
        **overrides,
    )


def test_complete_fresh_point_in_time_snapshot_is_eligible():
    result = assess(snapshot())
    assert result["eligible_for_training_input"] is True
    assert result["status"] == "eligible"
    assert all(result["checks"].values())


def test_incomplete_lineage_blocks_snapshot():
    record = snapshot()
    record["feature_lineage"].pop("away_form")
    record["lineage_status"] = "incomplete"
    result = assess(record)
    assert result["status"] == "blocked"
    assert "feature_source_lineage_incomplete" in result["reasons"]


def test_stale_source_blocks_snapshot():
    record = snapshot()
    record["source_observations"][0]["observed_at"] = "2026-11-27T00:00:00Z"
    result = assess(record, max_source_age_seconds=3600)
    assert "source_observations_stale" in result["reasons"]


def test_schema_mismatch_and_temporal_leakage_block_snapshot():
    result = assess(
        snapshot(),
        required_schema_version="2.0.0",
        training_started_at="2026-11-29T09:00:00Z",
    )
    assert result["status"] == "blocked"
    assert "feature_schema_version_mismatch" in result["reasons"]
    assert "snapshot_created_after_training_started" in result["reasons"]


def test_null_nested_feature_values_are_reported_and_blocked():
    record = snapshot()
    record["features"]["player_stats"] = {"shots": None}
    result = assess(record)
    assert "feature_values_missing" in result["reasons"]
    assert "player_stats.shots" in result["diagnostics"]["missing_feature_paths"]


def test_missing_source_observation_blocks_snapshot():
    record = snapshot()
    record["source_observations"] = []
    result = assess(record)
    assert "lineage_references_missing_source_observations" in result["reasons"]
