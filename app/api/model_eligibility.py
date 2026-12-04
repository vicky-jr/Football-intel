"""Operator-only API for point-in-time feature snapshot eligibility."""
from __future__ import annotations

import os
import secrets

from fastapi import APIRouter, Header, HTTPException, Query

from app.services.feature_snapshot_eligibility import assess_feature_snapshot_eligibility
from app.services.temporal_model_registry import TemporalModelRegistry

router = APIRouter(prefix="/api/v1/models", tags=["model-eligibility"])
registry = TemporalModelRegistry(os.getenv("FOOTBALL_INTEL_DB_PATH", "data/football_intel.sqlite3"))


def _require_operator(token: str | None) -> None:
    expected = os.getenv("FOOTBALL_INTEL_MODEL_REGISTRY_TOKEN", "")
    if not expected:
        raise HTTPException(status_code=503, detail="model_registry_operator_token_not_configured")
    if not token or not secrets.compare_digest(token, expected):
        raise HTTPException(status_code=403, detail="model_registry_operator_access_required")


@router.get("/feature-snapshots/{snapshot_id}/eligibility")
def feature_snapshot_eligibility(
    snapshot_id: str,
    required_schema_version: str = Query(..., min_length=1, max_length=200),
    training_started_at: str = Query(..., min_length=1),
    max_source_age_seconds: int = Query(default=86400, ge=0, le=31536000),
    x_model_registry_token: str | None = Header(default=None),
):
    _require_operator(x_model_registry_token)
    try:
        snapshot = registry.get_feature_snapshot(snapshot_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="feature snapshot not found") from exc
    try:
        return assess_feature_snapshot_eligibility(
            snapshot,
            required_schema_version=required_schema_version,
            training_started_at=training_started_at,
            max_source_age_seconds=max_source_age_seconds,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
