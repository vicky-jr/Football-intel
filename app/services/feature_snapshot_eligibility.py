"""Fail-closed eligibility checks for point-in-time model feature snapshots.

This is an input-quality gate, not a training pipeline or a claim that data is
representative. It checks traceability, temporal ordering, schema compatibility,
and configurable source recency before a snapshot can be considered for training.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any


def _aware(value: Any, field: str) -> datetime:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} must be a timezone-aware ISO-8601 timestamp")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"{field} must be a timezone-aware ISO-8601 timestamp") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError(f"{field} must include a timezone")
    return parsed.astimezone(timezone.utc)


def _null_paths(value: Any, prefix: str = "") -> list[str]:
    if value is None:
        return [prefix or "$"]
    if isinstance(value, dict):
        paths: list[str] = []
        for key, child in value.items():
            paths.extend(_null_paths(child, f"{prefix}.{key}" if prefix else str(key)))
        return paths
    if isinstance(value, list):
        paths = []
        for index, child in enumerate(value):
            paths.extend(_null_paths(child, f"{prefix}[{index}]"))
        return paths
    return []


def assess_feature_snapshot_eligibility(
    snapshot: dict[str, Any],
    *,
    required_schema_version: str,
    training_started_at: str,
    max_source_age_seconds: int = 86400,
) -> dict[str, Any]:
    """Assess one stored snapshot; any unresolved quality issue blocks eligibility."""
    if not isinstance(snapshot, dict):
        raise ValueError("snapshot must be an object")
    if not isinstance(required_schema_version, str) or not required_schema_version.strip():
        raise ValueError("required_schema_version is required")
    if not isinstance(max_source_age_seconds, int) or isinstance(max_source_age_seconds, bool) or not 0 <= max_source_age_seconds <= 31536000:
        raise ValueError("max_source_age_seconds must be between 0 and 31536000")

    as_of = _aware(snapshot.get("as_of"), "snapshot.as_of")
    training_start = _aware(training_started_at, "training_started_at")
    reasons: list[str] = []
    checks: dict[str, Any] = {}

    checks["schema_compatible"] = snapshot.get("schema_version") == required_schema_version
    if not checks["schema_compatible"]:
        reasons.append("feature_schema_version_mismatch")

    checks["point_in_time_safe"] = as_of <= training_start
    if not checks["point_in_time_safe"]:
        reasons.append("snapshot_created_after_training_started")

    features = snapshot.get("features")
    if not isinstance(features, dict) or not features:
        reasons.append("features_missing_or_invalid")
        null_paths: list[str] = []
    else:
        null_paths = sorted(_null_paths(features))
        if null_paths:
            reasons.append("feature_values_missing")
    checks["feature_values_complete"] = bool(features) and not null_paths

    lineage = snapshot.get("feature_lineage")
    feature_names = set(features) if isinstance(features, dict) else set()
    lineage_names = set(lineage) if isinstance(lineage, dict) else set()
    unlinked = sorted(feature_names - lineage_names)
    checks["lineage_complete"] = (
        snapshot.get("lineage_status") == "complete"
        and not unlinked
        and lineage_names == feature_names
    )
    if not checks["lineage_complete"]:
        reasons.append("feature_source_lineage_incomplete")

    sources = snapshot.get("source_observations")
    source_by_id = {
        item.get("source_id"): item
        for item in sources
        if isinstance(item, dict) and isinstance(item.get("source_id"), str)
    } if isinstance(sources, list) else {}
    referenced_ids = {
        source_id
        for refs in lineage.values() if isinstance(refs, list)
        for source_id in refs if isinstance(source_id, str)
    } if isinstance(lineage, dict) else set()
    missing_sources = sorted(referenced_ids - set(source_by_id))
    if missing_sources:
        reasons.append("lineage_references_missing_source_observations")

    stale_sources = []
    invalid_source_timestamps = []
    for source_id in sorted(referenced_ids & set(source_by_id)):
        try:
            observed_at = _aware(source_by_id[source_id].get("observed_at"), f"source[{source_id}].observed_at")
            retrieved_at = _aware(source_by_id[source_id].get("retrieved_at"), f"source[{source_id}].retrieved_at")
            age = (as_of - observed_at).total_seconds()
            if observed_at > as_of or retrieved_at > as_of or age < 0:
                invalid_source_timestamps.append(source_id)
            elif age > max_source_age_seconds:
                stale_sources.append(source_id)
        except ValueError:
            invalid_source_timestamps.append(source_id)

    checks["source_timestamps_valid"] = not invalid_source_timestamps
    checks["source_freshness_passed"] = not stale_sources
    if invalid_source_timestamps:
        reasons.append("source_timestamps_invalid_or_after_snapshot")
    if stale_sources:
        reasons.append("source_observations_stale")

    return {
        "snapshot_id": snapshot.get("snapshot_id"),
        "eligible_for_training_input": not reasons,
        "status": "eligible" if not reasons else "blocked",
        "checks": checks,
        "reasons": reasons,
        "diagnostics": {
            "feature_count": len(feature_names),
            "unlinked_features": unlinked,
            "missing_feature_paths": null_paths,
            "referenced_source_count": len(referenced_ids),
            "missing_source_ids": missing_sources,
            "stale_source_ids": stale_sources,
            "invalid_source_timestamp_ids": invalid_source_timestamps,
            "max_source_age_seconds": max_source_age_seconds,
        },
        "limitations": [
            "Eligibility is a deterministic input-quality screen, not proof of source truth or representativeness.",
            "This result does not train, validate, calibrate, or approve a model.",
        ],
    }
