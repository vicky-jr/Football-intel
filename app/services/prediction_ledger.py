"""Append-only, provenance-aware ledger for issued forecasts and verified outcomes.

Forecast records are immutable. Outcome corrections are appended as new records
that explicitly supersede prior observations; the original evidence is retained.
"""
from __future__ import annotations

import hashlib
import json
import math
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator


def _parse_timestamp(value: Any, field: str) -> datetime:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} must be a timezone-aware ISO-8601 timestamp")
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"{field} must be a timezone-aware ISO-8601 timestamp") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError(f"{field} must include a timezone")
    return parsed.astimezone(timezone.utc)


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _required_text(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} is required")
    return value.strip()


def _validate_probabilities(value: Any) -> dict[str, float]:
    if not isinstance(value, dict) or len(value) < 2:
        raise ValueError("probabilities must be an object with at least two outcomes")
    probabilities: dict[str, float] = {}
    for key, raw in value.items():
        label = _required_text(key, "probability outcome label")
        if isinstance(raw, bool) or not isinstance(raw, (int, float)):
            raise ValueError("probabilities must be finite numbers")
        number = float(raw)
        if not math.isfinite(number) or number < 0 or number > 1:
            raise ValueError("probabilities must be finite numbers between 0 and 1")
        probabilities[label] = number
    if abs(sum(probabilities.values()) - 1.0) > 1e-6:
        raise ValueError("probabilities must sum to 1")
    return probabilities


def _validate_odds(value: Any) -> dict[str, float] | None:
    if value is None:
        return None
    if not isinstance(value, dict):
        raise ValueError("offered_odds must be an object keyed by outcome")
    result: dict[str, float] = {}
    for key, raw in value.items():
        label = _required_text(key, "odds outcome label")
        if isinstance(raw, bool) or not isinstance(raw, (int, float)):
            raise ValueError("offered odds must be finite decimal numbers greater than 1")
        number = float(raw)
        if not math.isfinite(number) or number <= 1:
            raise ValueError("offered odds must be finite decimal numbers greater than 1")
        result[label] = number
    return result


class PredictionLedger:
    """SQLite append-only forecast/outcome ledger suitable for later calibration."""

    def __init__(self, database_path: str | Path) -> None:
        self.database_path = str(database_path)
        self._uri = self.database_path == ":memory:"
        self._anchor: sqlite3.Connection | None = None
        if self._uri:
            self.database_path = f"file:prediction-ledger-{uuid.uuid4().hex}?mode=memory&cache=shared"
            self._anchor = sqlite3.connect(self.database_path, uri=True, check_same_thread=False)
        else:
            Path(self.database_path).expanduser().parent.mkdir(parents=True, exist_ok=True)
        with self._connection() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS prediction_forecasts (
                    forecast_id TEXT PRIMARY KEY,
                    canonical_event_id TEXT NOT NULL,
                    sport TEXT NOT NULL,
                    competition TEXT,
                    market_key TEXT NOT NULL,
                    selection_key TEXT NOT NULL,
                    predicted_at TEXT NOT NULL,
                    event_start TEXT NOT NULL,
                    probabilities_json TEXT NOT NULL,
                    offered_odds_json TEXT,
                    model_id TEXT NOT NULL,
                    model_version TEXT NOT NULL,
                    feature_snapshot_id TEXT,
                    evidence_json TEXT NOT NULL,
                    source_refs_json TEXT NOT NULL,
                    payload_sha256 TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_prediction_forecasts_event
                    ON prediction_forecasts(canonical_event_id, predicted_at);
                CREATE INDEX IF NOT EXISTS idx_prediction_forecasts_model
                    ON prediction_forecasts(model_id, model_version, predicted_at);

                CREATE TABLE IF NOT EXISTS prediction_outcomes (
                    outcome_id TEXT PRIMARY KEY,
                    forecast_id TEXT NOT NULL REFERENCES prediction_forecasts(forecast_id),
                    outcome TEXT NOT NULL,
                    observed_at TEXT NOT NULL,
                    source_name TEXT NOT NULL,
                    source_url TEXT,
                    verified INTEGER NOT NULL DEFAULT 0,
                    supersedes_outcome_id TEXT REFERENCES prediction_outcomes(outcome_id),
                    correction_reason TEXT,
                    verification_note TEXT,
                    payload_sha256 TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_prediction_outcomes_forecast
                    ON prediction_outcomes(forecast_id, observed_at);

                CREATE TRIGGER IF NOT EXISTS prediction_forecasts_no_update
                BEFORE UPDATE ON prediction_forecasts
                BEGIN SELECT RAISE(ABORT, 'prediction forecasts are immutable'); END;

                CREATE TRIGGER IF NOT EXISTS prediction_forecasts_no_delete
                BEFORE DELETE ON prediction_forecasts
                BEGIN SELECT RAISE(ABORT, 'prediction forecasts are immutable'); END;

                CREATE TRIGGER IF NOT EXISTS prediction_outcomes_no_update
                BEFORE UPDATE ON prediction_outcomes
                BEGIN SELECT RAISE(ABORT, 'prediction outcomes are append-only'); END;

                CREATE TRIGGER IF NOT EXISTS prediction_outcomes_no_delete
                BEFORE DELETE ON prediction_outcomes
                BEGIN SELECT RAISE(ABORT, 'prediction outcomes are append-only'); END;
            """)
            # Existing local databases predate verification-note persistence.
            columns = {
                row["name"] for row in db.execute("PRAGMA table_info(prediction_outcomes)")
            }
            if "verification_note" not in columns:
                db.execute("ALTER TABLE prediction_outcomes ADD COLUMN verification_note TEXT")

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        db = sqlite3.connect(self.database_path, timeout=30, uri=self._uri)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys = ON")
        db.execute("PRAGMA busy_timeout = 30000")
        try:
            yield db
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    def close(self) -> None:
        """Release the anchor connection used to keep an in-memory database alive."""
        if self._anchor is not None:
            self._anchor.close()
            self._anchor = None

    def record_forecast(
        self,
        *,
        canonical_event_id: str,
        sport: str,
        market_key: str,
        selection_key: str,
        predicted_at: str,
        event_start: str,
        probabilities: dict[str, float],
        model_id: str,
        model_version: str,
        competition: str | None = None,
        offered_odds: dict[str, float] | None = None,
        feature_snapshot_id: str | None = None,
        evidence: list[dict[str, Any]] | None = None,
        source_refs: list[dict[str, Any]] | None = None,
        forecast_id: str | None = None,
    ) -> dict[str, Any]:
        event_id = _required_text(canonical_event_id, "canonical_event_id")
        sport_value = _required_text(sport, "sport")
        market_value = _required_text(market_key, "market_key")
        selection_value = _required_text(selection_key, "selection_key")
        model_value = _required_text(model_id, "model_id")
        version_value = _required_text(model_version, "model_version")
        predicted = _parse_timestamp(predicted_at, "predicted_at")
        starts = _parse_timestamp(event_start, "event_start")
        if predicted >= starts:
            raise ValueError("forecast timestamp must be strictly before event start (temporal leakage)")
        probs = _validate_probabilities(probabilities)
        odds = _validate_odds(offered_odds)
        if evidence is not None and not isinstance(evidence, list):
            raise ValueError("evidence must be a list")
        if source_refs is not None and not isinstance(source_refs, list):
            raise ValueError("source_refs must be a list")
        if feature_snapshot_id is not None:
            feature_snapshot_id = _required_text(feature_snapshot_id, "feature_snapshot_id")
        if competition is not None:
            competition = _required_text(competition, "competition")

        record_id = _required_text(forecast_id, "forecast_id") if forecast_id else str(uuid.uuid4())
        payload = {
            "forecast_id": record_id,
            "canonical_event_id": event_id,
            "sport": sport_value,
            "competition": competition,
            "market_key": market_value,
            "selection_key": selection_value,
            "predicted_at": predicted.isoformat(),
            "event_start": starts.isoformat(),
            "probabilities": probs,
            "offered_odds": odds,
            "model_id": model_value,
            "model_version": version_value,
            "feature_snapshot_id": feature_snapshot_id,
            "evidence": evidence or [],
            "source_refs": source_refs or [],
        }
        canonical = _canonical_json(payload)
        digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
        with self._connection() as db:
            existing = db.execute(
                "SELECT payload_sha256 FROM prediction_forecasts WHERE forecast_id=?",
                (record_id,),
            ).fetchone()
            if existing:
                if existing["payload_sha256"] != digest:
                    raise ValueError("forecast_id already exists with different content")
            else:
                db.execute(
                    """INSERT INTO prediction_forecasts VALUES
                    (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        record_id, event_id, sport_value, competition, market_value,
                        selection_value, predicted.isoformat(), starts.isoformat(),
                        _canonical_json(probs), _canonical_json(odds) if odds is not None else None,
                        model_value, version_value, feature_snapshot_id,
                        _canonical_json(evidence or []), _canonical_json(source_refs or []), digest,
                    ),
                )
        return self.get_forecast(record_id)

    def record_outcome(
        self,
        *,
        forecast_id: str,
        outcome: str,
        observed_at: str,
        source_name: str,
        verified: bool = False,
        source_url: str | None = None,
        supersedes_outcome_id: str | None = None,
        correction_reason: str | None = None,
        verification_note: str | None = None,
    ) -> dict[str, Any]:
        record_id = _required_text(forecast_id, "forecast_id")
        outcome_value = _required_text(outcome, "outcome")
        source_value = _required_text(source_name, "source_name")
        observed = _parse_timestamp(observed_at, "observed_at")
        if not isinstance(verified, bool):
            raise ValueError("verified must be a boolean")
        if source_url is not None:
            source_url = _required_text(source_url, "source_url")
        if verification_note is not None:
            verification_note = _required_text(verification_note, "verification_note")
        if verified and (verification_note is None or len(verification_note) < 20):
            raise ValueError("verified outcomes require a verification_note of at least 20 characters")
        if not verified and verification_note is not None:
            raise ValueError("verification_note is reserved for operator-verified outcomes")
        if supersedes_outcome_id is not None:
            supersedes_outcome_id = _required_text(supersedes_outcome_id, "supersedes_outcome_id")
            correction_reason = _required_text(correction_reason, "correction_reason")
        elif correction_reason is not None:
            raise ValueError("correction_reason requires supersedes_outcome_id")

        outcome_id = str(uuid.uuid4())
        with self._connection() as db:
            forecast = db.execute(
                "SELECT event_start, probabilities_json FROM prediction_forecasts WHERE forecast_id=?",
                (record_id,),
            ).fetchone()
            if not forecast:
                raise KeyError("forecast not found")
            if observed < _parse_timestamp(forecast["event_start"], "event_start"):
                raise ValueError("outcome observation cannot precede event start")
            if outcome_value not in json.loads(forecast["probabilities_json"]):
                raise ValueError("outcome must match one of the forecast probability classes")
            if supersedes_outcome_id:
                prior = db.execute(
                    "SELECT forecast_id, observed_at FROM prediction_outcomes WHERE outcome_id=?",
                    (supersedes_outcome_id,),
                ).fetchone()
                if not prior or prior["forecast_id"] != record_id:
                    raise ValueError("superseded outcome must belong to the same forecast")
                if observed < _parse_timestamp(prior["observed_at"], "prior outcome observed_at"):
                    raise ValueError("correction observation cannot precede the superseded outcome")
                already_superseded = db.execute(
                    "SELECT 1 FROM prediction_outcomes WHERE supersedes_outcome_id=? LIMIT 1",
                    (supersedes_outcome_id,),
                ).fetchone()
                if already_superseded:
                    raise ValueError("only the current outcome record can be superseded")
            payload = {
                "outcome_id": outcome_id,
                "forecast_id": record_id,
                "outcome": outcome_value,
                "observed_at": observed.isoformat(),
                "source_name": source_value,
                "source_url": source_url,
                "verified": verified,
                "supersedes_outcome_id": supersedes_outcome_id,
                "correction_reason": correction_reason,
                "verification_note": verification_note,
            }
            digest = hashlib.sha256(_canonical_json(payload).encode("utf-8")).hexdigest()
            db.execute(
                """INSERT INTO prediction_outcomes
                (outcome_id, forecast_id, outcome, observed_at, source_name, source_url,
                 verified, supersedes_outcome_id, correction_reason, verification_note, payload_sha256)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    outcome_id, record_id, outcome_value, observed.isoformat(), source_value,
                    source_url, int(verified), supersedes_outcome_id, correction_reason,
                    verification_note, digest,
                ),
            )
        return self.get_outcome(outcome_id)

    def get_outcome(self, outcome_id: str) -> dict[str, Any]:
        with self._connection() as db:
            row = db.execute(
                "SELECT * FROM prediction_outcomes WHERE outcome_id=?", (outcome_id,)
            ).fetchone()
        if not row:
            raise KeyError("outcome not found")
        return self._outcome_row(row)

    @staticmethod
    def _outcome_row(row: sqlite3.Row) -> dict[str, Any]:
        item = dict(row)
        item["verified"] = bool(item["verified"])
        return item

    def get_forecast(self, forecast_id: str) -> dict[str, Any]:
        with self._connection() as db:
            row = db.execute(
                "SELECT * FROM prediction_forecasts WHERE forecast_id=?", (forecast_id,)
            ).fetchone()
            outcomes = db.execute(
                "SELECT * FROM prediction_outcomes WHERE forecast_id=? ORDER BY observed_at, outcome_id",
                (forecast_id,),
            ).fetchall()
        if not row:
            raise KeyError("forecast not found")
        forecast = dict(row)
        for source, target in (
            ("probabilities_json", "probabilities"),
            ("offered_odds_json", "offered_odds"),
            ("evidence_json", "evidence"),
            ("source_refs_json", "source_refs"),
        ):
            forecast[target] = json.loads(forecast.pop(source)) if forecast[source] is not None else None
        history = [self._outcome_row(item) for item in outcomes]
        superseded = {item["supersedes_outcome_id"] for item in history if item["supersedes_outcome_id"]}
        leaves = [item for item in history if item["outcome_id"] not in superseded]
        distinct = {item["outcome"] for item in leaves}
        if not leaves:
            effective = None
            outcome_status = "unrecorded"
        elif len(distinct) > 1:
            effective = None
            outcome_status = "disputed"
        else:
            effective = max(leaves, key=lambda item: item["observed_at"])
            outcome_status = "verified" if effective["verified"] else "provisional"
        forecast["outcome_history"] = history
        forecast["effective_outcome"] = effective
        forecast["outcome_status"] = outcome_status
        return forecast

    def list_evaluable_forecasts(
        self,
        *,
        model_id: str | None = None,
        limit: int = 1000,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        """Return only forecasts with a single, verified, non-disputed effective result.

        The returned rows are shaped for the chronological probabilistic evaluator.
        Provisional, unrecorded and disputed outcomes are deliberately excluded.
        """
        records = self.list_forecasts(model_id=model_id, limit=limit, offset=offset)
        eligible: list[dict[str, Any]] = []
        for record in records:
            effective = record.get("effective_outcome")
            if record.get("outcome_status") != "verified" or not effective:
                continue
            eligible.append({**record, "outcome": effective["outcome"], "outcome_verified": True})
        return eligible

    def list_forecasts(
        self,
        *,
        canonical_event_id: str | None = None,
        model_id: str | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        if not 1 <= limit <= 1000:
            raise ValueError("limit must be between 1 and 1000")
        if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
            raise ValueError("offset must be a non-negative integer")
        clauses: list[str] = []
        params: list[Any] = []
        if canonical_event_id is not None:
            clauses.append("canonical_event_id=?")
            params.append(_required_text(canonical_event_id, "canonical_event_id"))
        if model_id is not None:
            clauses.append("model_id=?")
            params.append(_required_text(model_id, "model_id"))
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        params.append(limit)
        with self._connection() as db:
            rows = db.execute(
                f"SELECT forecast_id FROM prediction_forecasts{where} ORDER BY predicted_at DESC, forecast_id LIMIT ? OFFSET ?",
                [*params, offset],
            ).fetchall()
        return [self.get_forecast(row["forecast_id"]) for row in rows]
