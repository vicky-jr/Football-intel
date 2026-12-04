"""Immutable point-in-time feature snapshots and model-version registry.

This is a metadata/evidence foundation, not a training or prediction engine.
Model artifacts remain outside the database; only their SHA-256 digest is stored.
"""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator


_SHA256 = re.compile(r"^[0-9a-f]{64}$")


def _timestamp(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} must be a timezone-aware ISO-8601 timestamp")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"{field} must be a timezone-aware ISO-8601 timestamp") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError(f"{field} must include a timezone")
    return parsed.astimezone(timezone.utc).isoformat()


def _required_text(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} is required")
    if len(value.strip()) > 200:
        raise ValueError(f"{field} must be at most 200 characters")
    return value.strip()


def _json(value: Any, field: str) -> str:
    try:
        return json.dumps(
            value, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
            allow_nan=False,
        )
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{field} must contain finite JSON-compatible values") from exc


class TemporalModelRegistry:
    """Append-only storage for point-in-time features and model-version cards."""

    def __init__(self, database_path: str | Path = "data/football_intel.sqlite3") -> None:
        self.database_path = str(database_path)
        if self.database_path != ":memory:":
            Path(self.database_path).expanduser().parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.database_path, timeout=30)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA busy_timeout = 30000")
        return connection

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        connection = self._connect()
        try:
            yield connection
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def _initialize(self) -> None:
        with self._connection() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS feature_snapshots (
                    snapshot_id TEXT PRIMARY KEY,
                    entity_type TEXT NOT NULL,
                    entity_id TEXT NOT NULL,
                    feature_set TEXT NOT NULL,
                    schema_version TEXT NOT NULL,
                    as_of TEXT NOT NULL,
                    event_start TEXT,
                    features_json TEXT NOT NULL,
                    source_observations_json TEXT NOT NULL,
                    feature_lineage_json TEXT NOT NULL DEFAULT '{}',
                    content_sha256 TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_feature_snapshots_entity_time
                    ON feature_snapshots(entity_type, entity_id, as_of);

                CREATE TABLE IF NOT EXISTS model_versions (
                    model_id TEXT NOT NULL,
                    version TEXT NOT NULL,
                    task TEXT NOT NULL,
                    sport TEXT NOT NULL,
                    market_family TEXT NOT NULL,
                    model_family TEXT NOT NULL,
                    feature_schema_version TEXT NOT NULL,
                    training_started_at TEXT NOT NULL,
                    training_ended_at TEXT NOT NULL,
                    registered_at TEXT NOT NULL,
                    artifact_sha256 TEXT NOT NULL,
                    lifecycle_status TEXT NOT NULL CHECK(lifecycle_status = 'candidate'),
                    model_card_json TEXT NOT NULL,
                    evaluation_summary_json TEXT NOT NULL,
                    PRIMARY KEY(model_id, version)
                );
                CREATE INDEX IF NOT EXISTS idx_model_versions_scope
                    ON model_versions(sport, market_family, task);
                CREATE TRIGGER IF NOT EXISTS feature_snapshots_no_update
                BEFORE UPDATE ON feature_snapshots
                BEGIN SELECT RAISE(ABORT, 'feature snapshots are immutable'); END;
                CREATE TRIGGER IF NOT EXISTS feature_snapshots_no_delete
                BEFORE DELETE ON feature_snapshots
                BEGIN SELECT RAISE(ABORT, 'feature snapshots are immutable'); END;
                CREATE TRIGGER IF NOT EXISTS model_versions_no_update
                BEFORE UPDATE ON model_versions
                BEGIN SELECT RAISE(ABORT, 'model versions are immutable'); END;
                CREATE TRIGGER IF NOT EXISTS model_versions_no_delete
                BEFORE DELETE ON model_versions
                BEGIN SELECT RAISE(ABORT, 'model versions are immutable'); END;
            """)
            # Safe additive migration for databases created before feature-level
            # source lineage was stored. Existing snapshots remain immutable.
            columns = {row["name"] for row in db.execute("PRAGMA table_info(feature_snapshots)")}
            if "feature_lineage_json" not in columns:
                db.execute("ALTER TABLE feature_snapshots ADD COLUMN feature_lineage_json TEXT NOT NULL DEFAULT '{}'" )

    @staticmethod
    def _digest(value: str) -> str:
        return hashlib.sha256(value.encode("utf-8")).hexdigest()

    def create_feature_snapshot(self, payload: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(payload, dict):
            raise ValueError("snapshot payload must be an object")
        snapshot_id = _required_text(payload.get("snapshot_id"), "snapshot_id")
        entity_type = _required_text(payload.get("entity_type"), "entity_type").lower()
        entity_id = _required_text(payload.get("entity_id"), "entity_id")
        feature_set = _required_text(payload.get("feature_set"), "feature_set")
        schema_version = _required_text(payload.get("schema_version"), "schema_version")
        as_of = _timestamp(payload.get("as_of"), "as_of")
        event_start_raw = payload.get("event_start")
        event_start = _timestamp(event_start_raw, "event_start") if event_start_raw else None
        if event_start and as_of > event_start:
            raise ValueError("feature snapshot as_of cannot be after event_start")

        features = payload.get("features")
        if not isinstance(features, dict) or not features:
            raise ValueError("features must be a non-empty object")
        feature_lineage = payload.get("feature_lineage", {})
        if not isinstance(feature_lineage, dict):
            raise ValueError("feature_lineage must be an object mapping feature names to source IDs")
        if any(not isinstance(name, str) or not name.strip() for name in features):
            raise ValueError("feature names must be non-empty strings")
        if any(not isinstance(name, str) or not name.strip() for name in feature_lineage):
            raise ValueError("feature_lineage keys must be non-empty strings")
        unknown_features = sorted(set(feature_lineage) - set(features))
        if unknown_features:
            raise ValueError("feature_lineage references unknown features: " + ", ".join(unknown_features))
        sources = payload.get("source_observations", [])
        if not isinstance(sources, list):
            raise ValueError("source_observations must be a list")
        normalised_sources = []
        for index, source in enumerate(sources):
            if not isinstance(source, dict):
                raise ValueError(f"source_observations[{index}] must be an object")
            source_id = _required_text(source.get("source_id"), f"source_observations[{index}].source_id")
            observed_at = _timestamp(source.get("observed_at"), f"source_observations[{index}].observed_at")
            retrieved_at = _timestamp(source.get("retrieved_at"), f"source_observations[{index}].retrieved_at")
            if observed_at > as_of or retrieved_at > as_of:
                raise ValueError("source observation timestamps cannot be after snapshot as_of")
            if any(item["source_id"] == source_id for item in normalised_sources):
                raise ValueError(f"duplicate source_id in source_observations: {source_id}")
            normalised_sources.append({
                "source_id": source_id,
                "observed_at": observed_at,
                "retrieved_at": retrieved_at,
                "source_version": str(source.get("source_version") or ""),
            })

        known_source_ids = {source["source_id"] for source in normalised_sources}
        normalised_lineage: dict[str, list[str]] = {}
        for feature_name, source_ids in feature_lineage.items():
            name = _required_text(feature_name, "feature_lineage feature name")
            if not isinstance(source_ids, list) or not source_ids:
                raise ValueError(f"feature_lineage[{name!r}] must be a non-empty list of source IDs")
            refs = [_required_text(source_id, f"feature_lineage[{name!r}] source ID") for source_id in source_ids]
            if len(refs) != len(set(refs)):
                raise ValueError(f"feature_lineage[{name!r}] contains duplicate source IDs")
            unknown_sources = sorted(set(refs) - known_source_ids)
            if unknown_sources:
                raise ValueError(f"feature_lineage[{name!r}] references unknown source IDs: " + ", ".join(unknown_sources))
            normalised_lineage[name] = sorted(refs)

        features_json = _json(features, "features")
        sources_json = _json(normalised_sources, "source_observations")
        lineage_json = _json(normalised_lineage, "feature_lineage")
        canonical = _json({
            "snapshot_id": snapshot_id,
            "entity_type": entity_type,
            "entity_id": entity_id,
            "feature_set": feature_set,
            "schema_version": schema_version,
            "as_of": as_of,
            "event_start": event_start,
            "features": json.loads(features_json),
            "source_observations": normalised_sources,
            "feature_lineage": normalised_lineage,
        }, "snapshot")
        digest = self._digest(canonical)
        created_at = datetime.now(timezone.utc).isoformat()

        with self._connection() as db:
            existing = db.execute(
                "SELECT content_sha256 FROM feature_snapshots WHERE snapshot_id = ?",
                (snapshot_id,),
            ).fetchone()
            if existing:
                existing_digest = existing["content_sha256"]
                # Preserve idempotent retries for snapshots written before the
                # lineage column existed: their original digest omitted that key.
                legacy_canonical = _json({
                    "snapshot_id": snapshot_id,
                    "entity_type": entity_type,
                    "entity_id": entity_id,
                    "feature_set": feature_set,
                    "schema_version": schema_version,
                    "as_of": as_of,
                    "event_start": event_start,
                    "features": json.loads(features_json),
                    "source_observations": normalised_sources,
                }, "legacy snapshot")
                legacy_digest = self._digest(legacy_canonical)
                if existing_digest not in {digest, legacy_digest}:
                    raise ValueError("snapshot_id already exists with different immutable content")
                return self.get_feature_snapshot(snapshot_id)
            db.execute("""
                INSERT INTO feature_snapshots (
                    snapshot_id, entity_type, entity_id, feature_set, schema_version,
                    as_of, event_start, features_json, source_observations_json,
                    feature_lineage_json, content_sha256, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                snapshot_id, entity_type, entity_id, feature_set, schema_version,
                as_of, event_start, features_json, sources_json, lineage_json, digest, created_at,
            ))
        return self.get_feature_snapshot(snapshot_id)

    def get_feature_snapshot(self, snapshot_id: str) -> dict[str, Any]:
        with self._connection() as db:
            row = db.execute(
                "SELECT * FROM feature_snapshots WHERE snapshot_id = ?",
                (snapshot_id,),
            ).fetchone()
        if not row:
            raise KeyError(snapshot_id)
        return {
            "snapshot_id": row["snapshot_id"],
            "entity_type": row["entity_type"],
            "entity_id": row["entity_id"],
            "feature_set": row["feature_set"],
            "schema_version": row["schema_version"],
            "as_of": row["as_of"],
            "event_start": row["event_start"],
            "features": json.loads(row["features_json"]),
            "source_observations": json.loads(row["source_observations_json"]),
            "feature_lineage": json.loads(row["feature_lineage_json"]),
            "unlinked_features": sorted(set(json.loads(row["features_json"])) - set(json.loads(row["feature_lineage_json"]))),
            "lineage_status": "complete" if set(json.loads(row["features_json"])) == set(json.loads(row["feature_lineage_json"])) else "incomplete",
            "content_sha256": row["content_sha256"],
            "created_at": row["created_at"],
            "immutable": True,
        }

    def list_feature_snapshots(
        self, *, entity_type: str | None = None, entity_id: str | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        if not 1 <= limit <= 500:
            raise ValueError("limit must be between 1 and 500")
        clauses, params = [], []
        if entity_type:
            clauses.append("entity_type = ?")
            params.append(entity_type.lower())
        if entity_id:
            clauses.append("entity_id = ?")
            params.append(entity_id)
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        params.append(limit)
        with self._connection() as db:
            rows = db.execute(
                "SELECT snapshot_id FROM feature_snapshots" + where +
                " ORDER BY as_of DESC, snapshot_id LIMIT ?", params,
            ).fetchall()
        return [self.get_feature_snapshot(row["snapshot_id"]) for row in rows]

    def register_model_version(self, payload: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(payload, dict):
            raise ValueError("model version payload must be an object")
        model_id = _required_text(payload.get("model_id"), "model_id")
        version = _required_text(payload.get("version"), "version")
        task = _required_text(payload.get("task"), "task")
        sport = _required_text(payload.get("sport"), "sport").lower()
        market_family = _required_text(payload.get("market_family"), "market_family").lower()
        model_family = _required_text(payload.get("model_family"), "model_family")
        feature_schema_version = _required_text(payload.get("feature_schema_version"), "feature_schema_version")
        training_started_at = _timestamp(payload.get("training_started_at"), "training_started_at")
        training_ended_at = _timestamp(payload.get("training_ended_at"), "training_ended_at")
        registered_at = _timestamp(payload.get("registered_at"), "registered_at")
        if training_started_at > training_ended_at:
            raise ValueError("training_started_at cannot be after training_ended_at")
        if training_ended_at > registered_at:
            raise ValueError("training_ended_at cannot be after registered_at")
        artifact_sha256 = payload.get("artifact_sha256")
        if not isinstance(artifact_sha256, str) or not _SHA256.fullmatch(artifact_sha256.lower()):
            raise ValueError("artifact_sha256 must be a 64-character hexadecimal SHA-256 digest")
        model_card = payload.get("model_card", {})
        evaluation = payload.get("evaluation_summary", {"status": "not_evaluated"})
        if not isinstance(model_card, dict) or not isinstance(evaluation, dict):
            raise ValueError("model_card and evaluation_summary must be objects")
        if payload.get("lifecycle_status", "candidate") != "candidate":
            raise ValueError("new model versions must start as candidate; promotion requires a separate review workflow")
        card_json = _json(model_card, "model_card")
        evaluation_json = _json(evaluation, "evaluation_summary")
        with self._connection() as db:
            try:
                db.execute("""
                    INSERT INTO model_versions (
                        model_id, version, task, sport, market_family, model_family,
                        feature_schema_version, training_started_at, training_ended_at,
                        registered_at, artifact_sha256, lifecycle_status,
                        model_card_json, evaluation_summary_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'candidate', ?, ?)
                """, (
                    model_id, version, task, sport, market_family, model_family,
                    feature_schema_version, training_started_at, training_ended_at,
                    registered_at, artifact_sha256.lower(), card_json, evaluation_json,
                ))
            except sqlite3.IntegrityError as exc:
                raise ValueError("model_id and version already exist; registered versions are immutable") from exc
        return self.get_model_version(model_id, version)

    def get_model_version(self, model_id: str, version: str) -> dict[str, Any]:
        with self._connection() as db:
            row = db.execute(
                "SELECT * FROM model_versions WHERE model_id = ? AND version = ?",
                (model_id, version),
            ).fetchone()
        if not row:
            raise KeyError((model_id, version))
        return self._model_row(row)

    @staticmethod
    def _model_row(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "model_id": row["model_id"],
            "version": row["version"],
            "task": row["task"],
            "sport": row["sport"],
            "market_family": row["market_family"],
            "model_family": row["model_family"],
            "feature_schema_version": row["feature_schema_version"],
            "training_started_at": row["training_started_at"],
            "training_ended_at": row["training_ended_at"],
            "registered_at": row["registered_at"],
            "artifact_sha256": row["artifact_sha256"],
            "lifecycle_status": row["lifecycle_status"],
            "model_card": json.loads(row["model_card_json"]),
            "evaluation_summary": json.loads(row["evaluation_summary_json"]),
            "immutable": True,
        }

    def list_model_versions(
        self, *, sport: str | None = None, market_family: str | None = None,
        task: str | None = None, limit: int = 100,
    ) -> list[dict[str, Any]]:
        if not 1 <= limit <= 500:
            raise ValueError("limit must be between 1 and 500")
        clauses, params = [], []
        for column, value in (("sport", sport), ("market_family", market_family), ("task", task)):
            if value:
                clauses.append(f"{column} = ?")
                params.append(value.lower() if column != "task" else value)
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        params.append(limit)
        with self._connection() as db:
            rows = db.execute(
                "SELECT * FROM model_versions" + where +
                " ORDER BY registered_at DESC, model_id, version LIMIT ?", params,
            ).fetchall()
        return [self._model_row(row) for row in rows]
