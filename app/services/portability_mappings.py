"""Persistent evidence-backed mappings used by cross-bookmaker slip portability.

Mappings are scoped by provider and mapping scope. Candidates are never treated as
verified identities. Administrative mutations are service-level only; this module
does not expose public write endpoints.
"""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit, urlunsplit
from uuid import uuid4
import json
import sqlite3


_SCOPES = {"event", "market", "selection"}
_STATES = {"candidate", "verified", "rejected"}


def _required(value: Any, name: str, maximum: int = 300) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} is required")
    result = value.strip()
    if len(result) > maximum:
        raise ValueError(f"{name} must not exceed {maximum} characters")
    return result


def _clean_evidence_url(value: str | None) -> str | None:
    if not value:
        return None
    parsed = urlsplit(value.strip())
    if parsed.scheme.casefold() != "https" or not parsed.hostname:
        raise ValueError("evidence_url must be an HTTPS URL")
    try:
        port = parsed.port
    except ValueError as exc:
        raise ValueError("evidence_url contains an invalid port") from exc
    host = parsed.hostname
    netloc = host if port is None else f"{host}:{port}"
    return urlunsplit(("https", netloc, parsed.path, "", ""))


def _parse_reviewed_at(value: str) -> str:
    timestamp = _required(value, "reviewed_at", 80)
    try:
        parsed = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError("reviewed_at must be a valid ISO-8601 timestamp") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError("reviewed_at must include a timezone")
    return parsed.astimezone(timezone.utc).isoformat()


class PortabilityMappingRegistry:
    """SQLite-backed candidate and verified canonical identity mapping catalogue."""

    def __init__(self, database_path: str | Path) -> None:
        self.database_path = str(database_path)
        if self.database_path != ":memory:":
            Path(self.database_path).expanduser().parent.mkdir(parents=True, exist_ok=True)
        with self._connection() as db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS portability_mappings (
                    mapping_id TEXT PRIMARY KEY,
                    scope TEXT NOT NULL,
                    provider_id TEXT NOT NULL,
                    parent_source_id TEXT,
                    source_id TEXT NOT NULL,
                    source_label TEXT,
                    canonical_id TEXT NOT NULL,
                    sport TEXT NOT NULL,
                    source_period TEXT,
                    canonical_period TEXT,
                    line TEXT,
                    verification_status TEXT NOT NULL,
                    evidence_url TEXT,
                    reviewed_at TEXT,
                    reviewed_by TEXT,
                    notes TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    UNIQUE(scope, provider_id, parent_source_id, source_id)
                )
            """)
            db.execute("""
                CREATE INDEX IF NOT EXISTS idx_portability_mapping_lookup
                ON portability_mappings(scope, provider_id, verification_status)
            """)
            # SQLite UNIQUE indexes treat NULL parent IDs as distinct. Coalesce
            # the optional parent so event/market source IDs remain truly unique.
            db.execute("""
                CREATE UNIQUE INDEX IF NOT EXISTS idx_portability_mapping_identity
                ON portability_mappings(
                    scope, provider_id, COALESCE(parent_source_id, ''), source_id
                )
            """)
            db.execute("""
                CREATE TABLE IF NOT EXISTS portability_mapping_history (
                    sequence_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    history_id TEXT NOT NULL UNIQUE,
                    mapping_id TEXT NOT NULL,
                    changed_at TEXT NOT NULL,
                    changed_by TEXT NOT NULL,
                    action TEXT NOT NULL,
                    before_status TEXT,
                    after_status TEXT NOT NULL,
                    evidence_url TEXT,
                    reason TEXT NOT NULL
                )
            """)
            db.execute("""
                CREATE INDEX IF NOT EXISTS idx_portability_mapping_history
                ON portability_mapping_history(mapping_id, sequence_id)
            """)
            db.execute("""
                CREATE TRIGGER IF NOT EXISTS portability_history_no_update
                BEFORE UPDATE ON portability_mapping_history
                BEGIN
                    SELECT RAISE(ABORT, 'mapping history is append-only');
                END
            """)
            db.execute("""
                CREATE TRIGGER IF NOT EXISTS portability_history_no_delete
                BEFORE DELETE ON portability_mapping_history
                BEGIN
                    SELECT RAISE(ABORT, 'mapping history is append-only');
                END
            """)

    def _connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.database_path, timeout=30)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys = ON")
        db.execute("PRAGMA busy_timeout = 30000")
        return db

    from contextlib import contextmanager
    from collections.abc import Iterator

    @contextmanager
    def _connection(self):
        db = self._connect()
        try:
            yield db
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    def add_candidate(
        self,
        *,
        scope: str,
        provider_id: str,
        source_id: str,
        canonical_id: str,
        sport: str,
        parent_source_id: str | None = None,
        source_label: str | None = None,
        source_period: str | None = None,
        canonical_period: str | None = None,
        line: str | int | float | None = None,
        created_by: str = "system:unspecified",
        reason: str = "Candidate identity mapping recorded",
    ) -> dict[str, Any]:
        if scope not in _SCOPES:
            raise ValueError("scope must be event, market or selection")
        provider = _required(provider_id, "provider_id").casefold()
        source = _required(source_id, "source_id")
        canonical = _required(canonical_id, "canonical_id")
        sport_value = _required(sport, "sport").casefold()
        creator = _required(created_by, "created_by", 128)
        explanation = _required(reason, "reason", 1000)
        parent = _required(parent_source_id, "parent_source_id") if parent_source_id else None
        label = _required(source_label, "source_label") if source_label else None
        src_period = _required(source_period, "source_period").casefold() if source_period else None
        canonical_period_value = _required(canonical_period, "canonical_period").casefold() if canonical_period else None
        if scope == "selection" and not parent:
            raise ValueError("selection mappings require parent_source_id (source market ID)")
        if scope == "event" and parent:
            raise ValueError("event mappings cannot have parent_source_id")
        if scope == "market" and not src_period:
            raise ValueError("market mappings require source_period")
        if scope == "market" and not canonical_period_value:
            raise ValueError("market mappings require canonical_period")
        line_value = None
        if line is not None:
            from decimal import Decimal, InvalidOperation
            if isinstance(line, bool):
                raise ValueError("line must be numeric")
            try:
                number = Decimal(str(line))
            except (InvalidOperation, TypeError, ValueError) as exc:
                raise ValueError("line must be numeric") from exc
            if not number.is_finite():
                raise ValueError("line must be finite")
            line_value = "0" if number == 0 else format(number.normalize(), "f")

        now = datetime.now(timezone.utc).isoformat()
        mapping_id = str(uuid4())
        with self._connection() as db:
            try:
                db.execute("""
                    INSERT INTO portability_mappings (
                        mapping_id, scope, provider_id, parent_source_id, source_id,
                        source_label, canonical_id, sport, source_period, canonical_period,
                        line, verification_status, evidence_url, reviewed_at, reviewed_by,
                        notes, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'candidate', NULL, NULL,
                              NULL, ?, ?, ?)
                """, (
                    mapping_id, scope, provider, parent, source, label, canonical,
                    sport_value, src_period, canonical_period_value, line_value,
                    explanation, now, now,
                ))
            except sqlite3.IntegrityError as exc:
                raise ValueError("a mapping already exists for this provider scope and source ID") from exc
            self._append_history(
                db, mapping_id=mapping_id, changed_by=creator, action="candidate_created",
                before_status=None, after_status="candidate", evidence_url=None,
                reason=explanation,
            )
        return self.get(mapping_id)

    def review(
        self,
        mapping_id: str,
        *,
        verification_status: str,
        reviewed_by: str,
        reviewed_at: str,
        evidence_url: str | None = None,
        reason: str,
    ) -> dict[str, Any]:
        if verification_status not in _STATES:
            raise ValueError("verification_status must be candidate, verified or rejected")
        reviewer = _required(reviewed_by, "reviewed_by", 128)
        timestamp = _parse_reviewed_at(reviewed_at)
        explanation = _required(reason, "reason", 1000)
        evidence = _clean_evidence_url(evidence_url)
        if verification_status == "verified" and not evidence:
            raise ValueError("verified mappings require evidence_url")
        with self._connection() as db:
            row = db.execute(
                "SELECT * FROM portability_mappings WHERE mapping_id = ?",
                (mapping_id,),
            ).fetchone()
            if row is None:
                raise KeyError(f"portability mapping not found: {mapping_id}")
            previous = row["verification_status"]
            db.execute("""
                UPDATE portability_mappings SET
                    verification_status = ?, evidence_url = ?, reviewed_at = ?,
                    reviewed_by = ?, notes = ?, updated_at = ?
                WHERE mapping_id = ?
            """, (
                verification_status, evidence, timestamp, reviewer,
                explanation, datetime.now(timezone.utc).isoformat(), mapping_id,
            ))
            self._append_history(
                db, mapping_id=mapping_id, changed_by=reviewer,
                action="reviewed", before_status=previous,
                after_status=verification_status, evidence_url=evidence,
                reason=explanation,
            )
        return self.get(mapping_id)

    def _append_history(
        self, db: sqlite3.Connection, *, mapping_id: str, changed_by: str,
        action: str, before_status: str | None, after_status: str,
        evidence_url: str | None, reason: str,
    ) -> None:
        db.execute("""
            INSERT INTO portability_mapping_history (
                history_id, mapping_id, changed_at, changed_by, action,
                before_status, after_status, evidence_url, reason
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            str(uuid4()), mapping_id, datetime.now(timezone.utc).isoformat(),
            changed_by, action, before_status, after_status, evidence_url, reason,
        ))

    @staticmethod
    def _from_row(row: sqlite3.Row) -> dict[str, Any]:
        return {key: row[key] for key in row.keys()}

    def get(self, mapping_id: str) -> dict[str, Any]:
        with self._connection() as db:
            row = db.execute(
                "SELECT * FROM portability_mappings WHERE mapping_id = ?",
                (mapping_id,),
            ).fetchone()
        if row is None:
            raise KeyError(f"portability mapping not found: {mapping_id}")
        return self._from_row(row)


    def resolve_native_leg(
        self,
        *,
        provider_id: str,
        source_event_id: str,
        source_market_id: str,
        source_selection_id: str,
        sport: str,
        source_period: str,
        line: str | int | float | None = None,
        selection_name: str | None = None,
    ) -> dict[str, Any]:
        """Resolve provider-native IDs through verified mappings only."""
        provider = _required(provider_id, "provider_id").casefold()
        event_id = _required(source_event_id, "source_event_id")
        market_id = _required(source_market_id, "source_market_id")
        selection_id = _required(source_selection_id, "source_selection_id")
        sport_value = _required(sport, "sport").casefold()
        period_value = _required(source_period, "source_period").casefold()
        line_value = None
        if line is not None:
            from decimal import Decimal, InvalidOperation
            if isinstance(line, bool):
                raise ValueError("line must be finite numeric value or null")
            try:
                number = Decimal(str(line))
            except (InvalidOperation, TypeError, ValueError) as exc:
                raise ValueError("line must be finite numeric value or null") from exc
            if not number.is_finite():
                raise ValueError("line must be finite numeric value or null")
            line_value = "0" if number == 0 else format(number.normalize(), "f")

        with self._connection() as db:
            event = db.execute(
                "SELECT * FROM portability_mappings WHERE scope='event' "
                "AND provider_id=? AND source_id=? AND parent_source_id IS NULL",
                (provider, event_id),
            ).fetchone()
            market = db.execute(
                "SELECT * FROM portability_mappings WHERE scope='market' "
                "AND provider_id=? AND source_id=? AND source_period=? "
                "AND parent_source_id IS NULL",
                (provider, market_id, period_value),
            ).fetchone()
            selection = db.execute(
                "SELECT * FROM portability_mappings WHERE scope='selection' "
                "AND provider_id=? AND source_id=? AND parent_source_id=?",
                (provider, selection_id, market_id),
            ).fetchone()

        records = {"event": event, "market": market, "selection": selection}
        states = {
            name: row["verification_status"] if row is not None else "not_found"
            for name, row in records.items()
        }
        if any(value == "rejected" for value in states.values()):
            status = "rejected"
        elif any(value == "not_found" for value in states.values()):
            status = "unmapped"
        elif any(value != "verified" for value in states.values()):
            status = "requires_review"
        elif event["sport"] != sport_value or market["sport"] != sport_value:
            status = "sport_mismatch"
        else:
            status = "resolved"

        result: dict[str, Any] = {
            "status": status,
            "provider_id": provider,
            "source_event_id": event_id,
            "source_market_id": market_id,
            "source_selection_id": selection_id,
            "mapping_status": states,
            "canonical_leg": None,
            "mapping_ids": {
                name: row["mapping_id"] if row is not None else None
                for name, row in records.items()
            },
            "note": (
                "A canonical leg is returned only when all three mappings are verified. "
                "The source line is passed through unchanged; adapters must normalise "
                "non-equivalent line conventions before resolution."
            ),
        }
        if status == "resolved":
            result["canonical_leg"] = {
                "canonical_event_id": event["canonical_id"],
                "sport": sport_value,
                "canonical_market_id": market["canonical_id"],
                "selection_key": selection["canonical_id"],
                "market_period": market["canonical_period"],
                "line": line_value,
                "selection_name": selection_name.strip() if selection_name else None,
            }
        return result

    def list_mappings(
        self,
        *,
        scope: str | None = None,
        provider_id: str | None = None,
        verification_status: str | None = None,
        limit: int = 500,
    ) -> list[dict[str, Any]]:
        if not 1 <= limit <= 5000:
            raise ValueError("limit must be between 1 and 5000")
        if scope is not None and scope not in _SCOPES:
            raise ValueError("scope must be event, market or selection")
        if verification_status is not None and verification_status not in _STATES:
            raise ValueError("unsupported verification_status")
        clauses = []
        params: list[Any] = []
        if scope:
            clauses.append("scope = ?"); params.append(scope)
        if provider_id:
            clauses.append("provider_id = ?"); params.append(provider_id.strip().casefold())
        if verification_status:
            clauses.append("verification_status = ?"); params.append(verification_status)
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        params.append(limit)
        with self._connection() as db:
            rows = db.execute(
                f"SELECT * FROM portability_mappings{where} ORDER BY created_at DESC, mapping_id LIMIT ?",
                params,
            ).fetchall()
        return [self._from_row(row) for row in rows]

    def history(self, mapping_id: str, limit: int = 100) -> list[dict[str, Any]]:
        if not 1 <= limit <= 1000:
            raise ValueError("limit must be between 1 and 1000")
        with self._connection() as db:
            rows = db.execute("""
                SELECT history_id, mapping_id, changed_at, changed_by, action,
                       before_status, after_status, evidence_url, reason
                FROM portability_mapping_history
                WHERE mapping_id = ?
                ORDER BY sequence_id DESC LIMIT ?
            """, (mapping_id, limit)).fetchall()
        return [self._from_row(row) for row in rows]

    def summary(self) -> dict[str, Any]:
        with self._connection() as db:
            rows = db.execute("""
                SELECT scope, verification_status, COUNT(*) AS count
                FROM portability_mappings GROUP BY scope, verification_status
            """).fetchall()
        counts = {scope: {state: 0 for state in sorted(_STATES)} for scope in sorted(_SCOPES)}
        for row in rows:
            counts[row["scope"]][row["verification_status"]] = row["count"]
        return {
            "mapping_counts": counts,
            "mapping_total": sum(sum(values.values()) for values in counts.values()),
            "verified_mapping_total": sum(values["verified"] for values in counts.values()),
            "note": "Only verified mappings may be used for portability matching; candidates and rejected mappings are excluded.",
        }
