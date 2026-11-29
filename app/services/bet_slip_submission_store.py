"""Account-scoped persistence for bet-slip intake and review history.

Only extracted text, fingerprints and structured interpretation are stored. Original
image bytes are never accepted by this store. Rows expire automatically and can also
be deleted by their owning account.
"""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import json
import sqlite3
from pathlib import Path
from typing import Any, Iterator


class BetSlipSubmissionStore:
    """SQLite store for private, retention-limited submission history."""

    def __init__(
        self,
        database_path: str | Path,
        *,
        retention_days: int = 90,
        max_per_account: int = 200,
    ) -> None:
        if not 1 <= retention_days <= 3650:
            raise ValueError("retention_days must be between 1 and 3650")
        if not 1 <= max_per_account <= 2000:
            raise ValueError("max_per_account must be between 1 and 2000")
        self.database_path = str(database_path)
        self.retention_days = retention_days
        self.max_per_account = max_per_account
        if self.database_path != ":memory:":
            Path(self.database_path).expanduser().parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.database_path, timeout=30)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys = ON")
        db.execute("PRAGMA busy_timeout = 30000")
        return db

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        db = self._connect()
        try:
            yield db
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    def _initialize(self) -> None:
        with self._connection() as db:
            db.executescript(
                """
                CREATE TABLE IF NOT EXISTS bet_slip_submissions (
                    submission_id TEXT PRIMARY KEY,
                    owner_id TEXT NOT NULL,
                    workflow_mode TEXT NOT NULL,
                    source_type TEXT NOT NULL,
                    source_sha256 TEXT NOT NULL,
                    selection_count INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    expires_at TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    review_state_json TEXT NOT NULL DEFAULT '{}'
                );

                CREATE INDEX IF NOT EXISTS idx_bet_slip_submissions_owner_created
                    ON bet_slip_submissions(owner_id, created_at DESC);

                CREATE INDEX IF NOT EXISTS idx_bet_slip_submissions_expiry
                    ON bet_slip_submissions(owner_id, expires_at);
                """
            )

    @staticmethod
    def _validate_owner(owner_id: str) -> str:
        if not isinstance(owner_id, str) or not owner_id.strip() or len(owner_id) > 128:
            raise ValueError("owner_id must be a non-empty identifier of at most 128 characters")
        return owner_id.strip()

    @staticmethod
    def _contains_binary_payload(value: Any) -> bool:
        if isinstance(value, (bytes, bytearray, memoryview)):
            return True
        if isinstance(value, dict):
            forbidden_keys = {"image_bytes", "original_image_bytes", "raw_image_bytes"}
            for key, item in value.items():
                if str(key).casefold() in forbidden_keys or BetSlipSubmissionStore._contains_binary_payload(item):
                    return True
        if isinstance(value, (list, tuple)):
            return any(BetSlipSubmissionStore._contains_binary_payload(item) for item in value)
        return False

    @staticmethod
    def _summary(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "submission_id": row["submission_id"],
            "workflow_mode": row["workflow_mode"],
            "source_type": row["source_type"],
            "source_sha256": row["source_sha256"],
            "selection_count": int(row["selection_count"]),
            "created_at": row["created_at"],
            "expires_at": row["expires_at"],
        }

    def _purge_expired(self, db: sqlite3.Connection, owner_id: str, now: datetime) -> int:
        cursor = db.execute(
            "DELETE FROM bet_slip_submissions WHERE owner_id = ? AND expires_at <= ?",
            (owner_id, now.isoformat()),
        )
        return cursor.rowcount

    def create(
        self,
        owner_id: str,
        envelope: dict[str, Any],
        *,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        owner = self._validate_owner(owner_id)
        if not isinstance(envelope, dict):
            raise ValueError("submission envelope must be an object")
        source = envelope.get("source_evidence")
        if not isinstance(source, dict):
            raise ValueError("submission envelope is missing source evidence")
        submission_id = envelope.get("submission_id")
        if not isinstance(submission_id, str) or not submission_id.strip() or len(submission_id) > 128:
            raise ValueError("submission_id must be a non-empty identifier of at most 128 characters")
        workflow_mode = envelope.get("workflow_mode")
        if workflow_mode not in {"my_selections", "ai_predictions", "improve_selections"}:
            raise ValueError("submission workflow mode is invalid")
        source_type = source.get("source_type")
        if source_type not in {"text", "image"}:
            raise ValueError("submission source type is invalid")
        fingerprint = source.get("sha256")
        if not isinstance(fingerprint, str) or len(fingerprint) != 64:
            raise ValueError("submission source fingerprint is invalid")
        if self._contains_binary_payload(envelope):
            raise ValueError("original image bytes must not be persisted")
        interpretation = envelope.get("interpretation", {})
        if not isinstance(interpretation, dict):
            raise ValueError("submission interpretation must be an object")
        selection_count = interpretation.get("selection_count", 0)
        if isinstance(selection_count, bool) or not isinstance(selection_count, int) or selection_count < 0:
            raise ValueError("selection_count must be a non-negative integer")

        current = now or datetime.now(timezone.utc)
        if current.tzinfo is None or current.utcoffset() is None:
            raise ValueError("now must be timezone-aware")
        current = current.astimezone(timezone.utc)
        expires = current + timedelta(days=self.retention_days)

        # Persist the actual account/retention state in the saved envelope as well.
        stored_envelope = dict(envelope)
        stored_source = dict(source)
        stored_source["server_persistence"] = "account_scoped"
        stored_source["retention_expires_at"] = expires.isoformat()
        stored_source["retention_days"] = self.retention_days
        stored_envelope["source_evidence"] = stored_source
        # JSON serialisation also ensures no binary image payload can slip into storage.
        payload_json = json.dumps(
            stored_envelope, ensure_ascii=False, separators=(",", ":")
        )
        with self._connection() as db:
            self._purge_expired(db, owner, current)
            db.execute(
                """
                INSERT INTO bet_slip_submissions(
                    submission_id, owner_id, workflow_mode, source_type, source_sha256,
                    selection_count, created_at, expires_at, payload_json, review_state_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, '{}')
                """,
                (
                    submission_id.strip(), owner, workflow_mode, source_type,
                    fingerprint.lower(), selection_count, current.isoformat(),
                    expires.isoformat(), payload_json,
                ),
            )
            overflow = db.execute(
                """
                SELECT submission_id FROM bet_slip_submissions
                WHERE owner_id = ?
                ORDER BY created_at DESC, submission_id DESC
                LIMIT -1 OFFSET ?
                """,
                (owner, self.max_per_account),
            ).fetchall()
            if overflow:
                db.executemany(
                    "DELETE FROM bet_slip_submissions WHERE submission_id = ? AND owner_id = ?",
                    [(row["submission_id"], owner) for row in overflow],
                )
        return {
            "submission_id": submission_id.strip(),
            "created_at": current.isoformat(),
            "expires_at": expires.isoformat(),
        }

    def list_submissions(
        self,
        owner_id: str,
        *,
        limit: int = 30,
        now: datetime | None = None,
    ) -> list[dict[str, Any]]:
        owner = self._validate_owner(owner_id)
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 100:
            raise ValueError("limit must be between 1 and 100")
        current = now or datetime.now(timezone.utc)
        if current.tzinfo is None or current.utcoffset() is None:
            raise ValueError("now must be timezone-aware")
        with self._connection() as db:
            self._purge_expired(db, owner, current.astimezone(timezone.utc))
            rows = db.execute(
                """
                SELECT submission_id, workflow_mode, source_type, source_sha256,
                       selection_count, created_at, expires_at
                FROM bet_slip_submissions
                WHERE owner_id = ?
                ORDER BY created_at DESC, submission_id DESC
                LIMIT ?
                """,
                (owner, limit),
            ).fetchall()
        return [self._summary(row) for row in rows]

    def get_submission(
        self,
        owner_id: str,
        submission_id: str,
        *,
        now: datetime | None = None,
    ) -> dict[str, Any] | None:
        owner = self._validate_owner(owner_id)
        current = now or datetime.now(timezone.utc)
        if current.tzinfo is None or current.utcoffset() is None:
            raise ValueError("now must be timezone-aware")
        with self._connection() as db:
            self._purge_expired(db, owner, current.astimezone(timezone.utc))
            row = db.execute(
                """
                SELECT * FROM bet_slip_submissions
                WHERE owner_id = ? AND submission_id = ?
                """,
                (owner, submission_id),
            ).fetchone()
        if row is None:
            return None
        return {
            **self._summary(row),
            "payload": json.loads(row["payload_json"]),
            "review_state": json.loads(row["review_state_json"]),
        }

    def set_review_state(self, owner_id: str, submission_id: str, state: dict[str, Any]) -> bool:
        owner = self._validate_owner(owner_id)
        if not isinstance(state, dict):
            raise ValueError("review state must be an object")
        state_json = json.dumps(state, ensure_ascii=False, separators=(",", ":"))
        if len(state_json.encode("utf-8")) > 1_000_000:
            raise ValueError("review state exceeds the 1 MB limit")
        now = datetime.now(timezone.utc)
        with self._connection() as db:
            self._purge_expired(db, owner, now)
            cursor = db.execute(
                """
                UPDATE bet_slip_submissions SET review_state_json = ?
                WHERE owner_id = ? AND submission_id = ?
                """,
                (state_json, owner, submission_id),
            )
        return cursor.rowcount > 0

    def delete_submission(self, owner_id: str, submission_id: str) -> bool:
        owner = self._validate_owner(owner_id)
        with self._connection() as db:
            cursor = db.execute(
                "DELETE FROM bet_slip_submissions WHERE owner_id = ? AND submission_id = ?",
                (owner, submission_id),
            )
        return cursor.rowcount > 0

    def delete_all(self, owner_id: str) -> int:
        owner = self._validate_owner(owner_id)
        with self._connection() as db:
            cursor = db.execute(
                "DELETE FROM bet_slip_submissions WHERE owner_id = ?",
                (owner,),
            )
        return cursor.rowcount
    def export_all(
        self,
        owner_id: str,
        *,
        now: datetime | None = None,
    ) -> list[dict[str, Any]]:
        """Return every unexpired submission owned by an account for portability."""
        owner = self._validate_owner(owner_id)
        current = now or datetime.now(timezone.utc)
        if current.tzinfo is None or current.utcoffset() is None:
            raise ValueError("now must be timezone-aware")
        with self._connection() as db:
            self._purge_expired(db, owner, current.astimezone(timezone.utc))
            rows = db.execute(
                """
                SELECT * FROM bet_slip_submissions
                WHERE owner_id = ?
                ORDER BY created_at DESC, submission_id DESC
                """,
                (owner,),
            ).fetchall()
        return [
            {
                **self._summary(row),
                "payload": json.loads(row["payload_json"]),
                "review_state": json.loads(row["review_state_json"]),
            }
            for row in rows
        ]

