"""SQLite persistence for timestamped provider market observations.

SQLite is the local-development persistence backend. The interface is deliberately
small so a managed PostgreSQL implementation can replace it without changing
provider adapters or the ingestion orchestration contract.
"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from contextlib import contextmanager
from dataclasses import asdict
from pathlib import Path
from typing import Any, Iterator, TYPE_CHECKING

from app.providers.base import ProviderEvent
if TYPE_CHECKING:
    from app.services.ingestion import IngestionReport
from app.services.market_inventory import EventMarketSnapshot


class SQLiteMarketStore:
    """Persist scan history, provider events and loss-aware market snapshots."""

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
        with self._connection() as connection:
            connection.executescript(
                """
                PRAGMA journal_mode = WAL;

                CREATE TABLE IF NOT EXISTS scan_runs (
                    scan_id TEXT PRIMARY KEY,
                    provider TEXT NOT NULL,
                    scan_date TEXT NOT NULL,
                    package TEXT NOT NULL,
                    started_at TEXT NOT NULL,
                    completed_at TEXT,
                    status TEXT NOT NULL,
                    report_json TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS scan_failures (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    scan_id TEXT NOT NULL REFERENCES scan_runs(scan_id) ON DELETE CASCADE,
                    stage TEXT NOT NULL,
                    scope TEXT NOT NULL,
                    message TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS provider_discovery_items (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    scan_id TEXT NOT NULL REFERENCES scan_runs(scan_id) ON DELETE CASCADE,
                    provider TEXT NOT NULL,
                    stage TEXT NOT NULL,
                    scope TEXT NOT NULL,
                    package TEXT NOT NULL,
                    source_id TEXT,
                    name TEXT,
                    captured_at TEXT NOT NULL,
                    raw_json TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_provider_discovery_scan
                    ON provider_discovery_items(scan_id, stage, scope);
                CREATE INDEX IF NOT EXISTS idx_provider_discovery_lookup
                    ON provider_discovery_items(provider, stage, captured_at);

                CREATE TABLE IF NOT EXISTS provider_events (
                    provider TEXT NOT NULL,
                    source_event_id TEXT NOT NULL,
                    sport TEXT NOT NULL,
                    competition TEXT,
                    name TEXT NOT NULL,
                    start_time TEXT,
                    status TEXT,
                    raw_json TEXT NOT NULL,
                    last_seen_at TEXT NOT NULL,
                    PRIMARY KEY (provider, source_event_id)
                );

                CREATE TABLE IF NOT EXISTS market_snapshots (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    scan_id TEXT NOT NULL REFERENCES scan_runs(scan_id) ON DELETE CASCADE,
                    provider TEXT NOT NULL,
                    source_event_id TEXT NOT NULL,
                    captured_at TEXT NOT NULL,
                    markets_json TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_market_snapshots_event_time
                    ON market_snapshots(provider, source_event_id, captured_at);

                CREATE INDEX IF NOT EXISTS idx_market_snapshots_provider_time
                    ON market_snapshots(provider, captured_at);
                CREATE INDEX IF NOT EXISTS idx_market_snapshots_scan
                    ON market_snapshots(scan_id);
                CREATE INDEX IF NOT EXISTS idx_scan_runs_provider_date
                    ON scan_runs(provider, scan_date);
                """
            )

    @staticmethod
    def _json(value: Any) -> str:
        # Provider payloads are JSON in normal operation. default=str keeps an
        # unexpected adapter value diagnosable instead of losing the whole scan.
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"), default=str)

    def start_scan(
        self,
        scan_id: str,
        provider: str,
        scan_date: str,
        package: str,
        started_at: str,
    ) -> None:
        with self._connection() as connection:
            connection.execute(
                """
                INSERT INTO scan_runs
                    (scan_id, provider, scan_date, package, started_at, status, report_json)
                VALUES (?, ?, ?, ?, ?, 'running', '{}')
                """,
                (scan_id, provider, scan_date, package, started_at),
            )

    def record_discovery_items(
        self,
        scan_id: str,
        provider: str,
        stage: str,
        scope: str,
        package: str,
        items: list[dict[str, Any]],
        captured_at: str,
    ) -> None:
        """Persist exact Books/Sports/Competition/Stage discovery results for audit and coverage."""
        if stage not in {"books", "sports", "competitions", "stages"}:
            raise ValueError("stage must be books, sports, competitions or stages")
        if not provider.strip() or not scope.strip() or not package.strip():
            raise ValueError("provider, scope and package are required")
        if not captured_at.strip():
            raise ValueError("captured_at is required")
        rows = []
        for item in items:
            if not isinstance(item, dict):
                continue
            source_id = item.get("id") or item.get("source_id")
            rows.append((
                scan_id, provider, stage, scope, package,
                str(source_id) if source_id is not None else None,
                str(item.get("name") or item.get("label") or "") or None,
                captured_at, self._json(item),
            ))
        if rows:
            with self._connection() as connection:
                connection.executemany(
                    """
                    INSERT INTO provider_discovery_items
                        (scan_id, provider, stage, scope, package, source_id,
                         name, captured_at, raw_json)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    rows,
                )

    def discovery_inventory(
        self,
        *,
        provider: str | None = None,
        stage: str | None = None,
        limit: int = 500,
    ) -> list[dict[str, Any]]:
        """Return persisted raw discovery items, newest first."""
        if not 1 <= limit <= 5000:
            raise ValueError("limit must be between 1 and 5000")
        if stage is not None and stage not in {"books", "sports", "competitions", "stages"}:
            raise ValueError("stage must be books, sports, competitions or stages")
        clauses = []
        parameters: list[Any] = []
        if provider:
            clauses.append("provider = ?")
            parameters.append(provider)
        if stage:
            clauses.append("stage = ?")
            parameters.append(stage)
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        parameters.append(limit)
        with self._connection() as connection:
            rows = connection.execute(
                f"""
                SELECT scan_id, provider, stage, scope, package, source_id,
                       name, captured_at, raw_json
                FROM provider_discovery_items
                {where}
                ORDER BY captured_at DESC, id DESC
                LIMIT ?
                """,
                parameters,
            ).fetchall()
        return [
            {
                "scan_id": row["scan_id"],
                "provider": row["provider"],
                "stage": row["stage"],
                "scope": row["scope"],
                "package": row["package"],
                "source_id": row["source_id"],
                "name": row["name"],
                "captured_at": row["captured_at"],
                "raw": json.loads(row["raw_json"]),
            }
            for row in rows
        ]

    def record_event(self, event: ProviderEvent, seen_at: str) -> None:
        with self._connection() as connection:
            connection.execute(
                """
                INSERT INTO provider_events (
                    provider, source_event_id, sport, competition, name,
                    start_time, status, raw_json, last_seen_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(provider, source_event_id) DO UPDATE SET
                    sport=excluded.sport,
                    competition=excluded.competition,
                    name=excluded.name,
                    start_time=excluded.start_time,
                    status=excluded.status,
                    raw_json=excluded.raw_json,
                    last_seen_at=excluded.last_seen_at
                """,
                (
                    event.provider, event.source_event_id, event.sport,
                    event.competition, event.name, event.start_time, event.status,
                    self._json(event.raw), seen_at,
                ),
            )

    def record_snapshot(self, snapshot: EventMarketSnapshot, scan_id: str) -> None:
        markets = []
        for market in snapshot.markets:
            payload = asdict(market)
            # Preserve each source selection and its raw provider payload.
            markets.append(payload)
        with self._connection() as connection:
            connection.execute(
                """
                INSERT INTO market_snapshots
                    (scan_id, provider, source_event_id, captured_at, markets_json)
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    scan_id, snapshot.provider, snapshot.source_event_id,
                    snapshot.captured_at.isoformat(), self._json(markets),
                ),
            )

    def finish_scan(self, scan_id: str, report: "IngestionReport") -> None:
        report_data = {
            "books_discovered": report.books_discovered,
            "sports_discovered": report.sports_discovered,
            "competitions_discovered": report.competitions_discovered,
            "stages_discovered": report.stages_discovered,
            "events_discovered": report.events_discovered,
            "events_scanned": report.events_scanned,
            "market_snapshots_recorded": report.market_snapshots_recorded,
            "markets_received": report.markets_received,
            "selections_received": report.selections_received,
            "quality_passed_events": report.quality_passed_events,
            "quality_review_events": report.quality_review_events,
            "quality_failed_events": report.quality_failed_events,
            "data_quality_audits": report.data_quality_audits,
            "failures": [asdict(failure) for failure in report.failures],
            "coverage_warnings": list(report.coverage_warnings),
        }
        status = "complete" if report.complete else "partial"
        with self._connection() as connection:
            connection.execute(
                """
                UPDATE scan_runs
                SET completed_at = ?, status = ?, report_json = ?
                WHERE scan_id = ?
                """,
                (
                    report.completed_at.isoformat() if report.completed_at else None,
                    status, self._json(report_data), scan_id,
                ),
            )
            connection.execute("DELETE FROM scan_failures WHERE scan_id = ?", (scan_id,))
            connection.executemany(
                """
                INSERT INTO scan_failures (scan_id, stage, scope, message)
                VALUES (?, ?, ?, ?)
                """,
                [
                    (scan_id, failure.stage, failure.scope, failure.message)
                    for failure in report.failures
                ],
            )

    def bookmaker_market_coverage_report(self) -> dict[str, Any]:
        """Summarize bookmaker/sport/market observations actually persisted.

        This is positive evidence from collected snapshots only. Missing rows do
        not establish that a bookmaker or market is unsupported or unavailable.
        """
        with self._connection() as connection:
            rows = connection.execute(
                """
                SELECT s.scan_id, s.provider, s.source_event_id, s.captured_at,
                       s.markets_json, sr.report_json, e.sport, e.competition
                FROM market_snapshots AS s
                LEFT JOIN scan_runs AS sr ON sr.scan_id = s.scan_id
                LEFT JOIN provider_events AS e
                  ON e.provider = s.provider
                 AND e.source_event_id = s.source_event_id
                ORDER BY s.captured_at
                """
            ).fetchall()

        coverage: dict[tuple[str, str, str, str, str, str, str], dict[str, Any]] = {}
        quality_excluded_snapshot_count = 0
        for row in rows:
            try:
                report = json.loads(row["report_json"] or "{}")
            except (TypeError, ValueError):
                report = {}
            audits = report.get("data_quality_audits") if isinstance(report, dict) else None
            audit = next((
                item for item in audits
                if isinstance(item, dict)
                and item.get("source_event_id") == row["source_event_id"]
            ), None) if isinstance(audits, list) else None
            if not (
                isinstance(audit, dict)
                and audit.get("status") == "pass"
                and audit.get("safe_for_downstream_processing") is True
            ):
                quality_excluded_snapshot_count += 1
                continue
            markets = json.loads(row["markets_json"])
            if not isinstance(markets, list):
                quality_excluded_snapshot_count += 1
                continue
            for market in markets:
                if not isinstance(market, dict):
                    continue
                book_id = market.get("source_book_id")
                book_name = market.get("source_book_name")
                if not book_id:
                    continue
                market_id = market.get("source_market_id")
                market_name = market.get("name")
                key = (
                    str(row["provider"]), str(book_id), str(row["sport"] or "unknown"),
                    str(row["competition"] or "unknown"), str(market_id or "unknown"),
                    str(market.get("period") or ""), str(market.get("line") or ""),
                )
                item = coverage.setdefault(
                    key,
                    {
                        "provider": key[0],
                        "source_book_id": key[1],
                        "source_book_name": str(book_name or book_id),
                        "sport": key[2],
                        "competition": key[3],
                        "source_market_id": key[4] if key[4] != "unknown" else None,
                        "market_name": str(market_name or market_id or "unknown"),
                        "period": key[5] or None,
                        "line": key[6] or None,
                        "event_ids": set(),
                        "observation_count": 0,
                        "selection_observations": 0,
                        "last_observed_at": None,
                    },
                )
                item["event_ids"].add(str(row["source_event_id"]))
                item["observation_count"] += 1
                selections = market.get("selections")
                if isinstance(selections, list):
                    item["selection_observations"] += len(selections)
                item["last_observed_at"] = row["captured_at"]

        rows_out = []
        for item in coverage.values():
            event_ids = item.pop("event_ids")
            item["events_observed"] = len(event_ids)
            item["evidence_status"] = "observed_in_persisted_snapshots"
            rows_out.append(item)
        rows_out.sort(
            key=lambda item: (
                item["provider"], item["source_book_name"].casefold(),
                item["sport"], item["market_name"].casefold(),
            )
        )
        return {
            "basis": "persisted_provider_market_snapshots",
            "interpretation": (
                "Rows prove only that these bookmaker/sport/market observations "
                "were present in stored snapshots. Absence is not proof of lack "
                "of support or current unavailability."
            ),
            "observation_group_count": len(rows_out),
            "quality_excluded_snapshot_count": quality_excluded_snapshot_count,
            "quality_gate": "only_snapshots_with_traceable_structural_quality_pass_are_included",
            "observations": rows_out,
        }

    def coverage_report(self) -> dict[str, Any]:
        with self._connection() as connection:
            rows = connection.execute(
                """
                SELECT provider, source_event_id, captured_at, markets_json
                FROM market_snapshots ORDER BY captured_at
                """
            ).fetchall()

        providers: dict[str, dict[str, Any]] = {}
        for row in rows:
            stats = providers.setdefault(
                row["provider"],
                {
                    "events_scanned": 0,
                    "snapshots": 0,
                    "markets_received": 0,
                    "selections_received": 0,
                    "unclassified_markets": 0,
                    "last_captured_at": None,
                },
            )
            markets = json.loads(row["markets_json"])
            stats["snapshots"] += 1
            stats["markets_received"] += len(markets)
            stats["selections_received"] += sum(
                len(market.get("selections", [])) for market in markets
            )
            stats["unclassified_markets"] += sum(
                not market.get("classified", False) for market in markets
            )
            stats["last_captured_at"] = row["captured_at"]
            stats.setdefault("_event_ids", set()).add(row["source_event_id"])

        for stats in providers.values():
            event_ids = stats.pop("_event_ids")
            stats["events_scanned"] = len(event_ids)

        return {"providers": providers, "snapshot_count": len(rows)}

    def scan_history(self, limit: int = 50) -> list[dict[str, Any]]:
        if not 1 <= limit <= 500:
            raise ValueError("limit must be between 1 and 500")
        with self._connection() as connection:
            rows = connection.execute(
                """
                SELECT scan_id, provider, scan_date, package, started_at,
                       completed_at, status, report_json
                FROM scan_runs ORDER BY started_at DESC LIMIT ?
                """,
                (limit,),
            ).fetchall()
        return [
            {
                "scan_id": row["scan_id"],
                "provider": row["provider"],
                "scan_date": row["scan_date"],
                "package": row["package"],
                "started_at": row["started_at"],
                "completed_at": row["completed_at"],
                "status": row["status"],
                "report": json.loads(row["report_json"]),
            }
            for row in rows
        ]

    def scan_by_id(self, scan_id: str) -> dict[str, Any] | None:
        """Return one scan by its immutable ID, without a recent-history limit."""
        if not isinstance(scan_id, str) or not scan_id.strip():
            return None
        with self._connection() as connection:
            row = connection.execute(
                """
                SELECT scan_id, provider, scan_date, package, started_at,
                       completed_at, status, report_json
                FROM scan_runs WHERE scan_id = ?
                """,
                (scan_id.strip(),),
            ).fetchone()
        if row is None:
            return None
        return {
            "scan_id": row["scan_id"],
            "provider": row["provider"],
            "scan_date": row["scan_date"],
            "package": row["package"],
            "started_at": row["started_at"],
            "completed_at": row["completed_at"],
            "status": row["status"],
            "report": json.loads(row["report_json"]),
        }

    def snapshots_for_event(
        self, provider: str, source_event_id: str, limit: int = 100
    ) -> list[dict[str, Any]]:
        """Return newest persisted snapshots with their original market payloads."""
        if not 1 <= limit <= 500:
            raise ValueError("limit must be between 1 and 500")
        with self._connection() as connection:
            rows = connection.execute(
                """
                SELECT scan_id, captured_at, markets_json
                FROM market_snapshots
                WHERE provider = ? AND source_event_id = ?
                ORDER BY captured_at DESC, id DESC
                LIMIT ?
                """,
                (provider, source_event_id, limit),
            ).fetchall()
        return [
            {
                "scan_id": row["scan_id"],
                "captured_at": row["captured_at"],
                "markets": json.loads(row["markets_json"]),
            }
            for row in rows
        ]

    def recent_snapshots(
        self, providers: list[str], limit: int = 20000
    ) -> list[dict[str, Any]]:
        """Return recent stored market snapshots for explicitly selected providers."""
        if not isinstance(providers, list) or not providers:
            return []
        if len(providers) > 100 or any(
            not isinstance(provider, str) or not provider.strip()
            for provider in providers
        ):
            raise ValueError("providers must contain between 1 and 100 non-empty IDs")
        if not 1 <= limit <= 20000:
            raise ValueError("limit must be between 1 and 20000")
        normalized = sorted({provider.strip().casefold() for provider in providers})
        placeholders = ",".join("?" for _ in normalized)
        with self._connection() as connection:
            rows = connection.execute(
                f"""
                SELECT ms.id, ms.scan_id, ms.provider, ms.source_event_id,
                       ms.captured_at, ms.markets_json, pe.sport
                FROM market_snapshots AS ms
                LEFT JOIN provider_events AS pe
                  ON pe.provider = ms.provider
                 AND pe.source_event_id = ms.source_event_id
                WHERE lower(ms.provider) IN ({placeholders})
                ORDER BY ms.captured_at DESC, ms.id DESC
                LIMIT ?
                """,
                [*normalized, limit],
            ).fetchall()
        return [
            {
                "id": row["id"],
                "scan_id": row["scan_id"],
                "provider": row["provider"],
                "source_event_id": row["source_event_id"],
                "captured_at": row["captured_at"],
                "sport": row["sport"],
                "markets": json.loads(row["markets_json"]),
            }
            for row in rows
        ]
    def fixture_candidates(
        self,
        *,
        providers: list[str] | None = None,
        sport: str | None = None,
        limit: int = 2000,
    ) -> list[dict[str, Any]]:
        """Return each stored event's latest market snapshot and observation count."""
        if not 1 <= limit <= 20000:
            raise ValueError("limit must be between 1 and 20000")
        if providers is not None:
            if not isinstance(providers, list) or not providers or len(providers) > 100:
                raise ValueError("providers must contain between 1 and 100 IDs")
            if any(not isinstance(item, str) or not item.strip() for item in providers):
                raise ValueError("providers must contain non-empty strings")
            provider_values = sorted({item.strip().casefold() for item in providers})
        else:
            provider_values = []
        clauses = []
        params: list[Any] = []
        if provider_values:
            placeholders = ",".join("?" for _ in provider_values)
            clauses.append(f"lower(pe.provider) IN ({placeholders})")
            params.extend(provider_values)
        if sport is not None:
            if not isinstance(sport, str) or not sport.strip():
                raise ValueError("sport must be non-empty text")
            clauses.append("lower(pe.sport) = ?")
            params.append(sport.strip().casefold())
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        params.append(limit)
        with self._connection() as connection:
            rows = connection.execute(
                f"""
                WITH ranked_snapshots AS (
                    SELECT
                        ms.id, ms.scan_id, ms.provider, ms.source_event_id,
                        ms.captured_at, ms.markets_json,
                        COUNT(*) OVER (
                            PARTITION BY ms.provider, ms.source_event_id
                        ) AS snapshot_count,
                        ROW_NUMBER() OVER (
                            PARTITION BY ms.provider, ms.source_event_id
                            ORDER BY ms.captured_at DESC, ms.id DESC
                        ) AS row_number
                    FROM market_snapshots AS ms
                )
                SELECT
                    pe.provider, pe.source_event_id, pe.sport, pe.competition,
                    pe.name, pe.start_time, pe.status, pe.raw_json, pe.last_seen_at,
                    rs.id AS snapshot_id, rs.scan_id, rs.captured_at,
                    rs.markets_json, rs.snapshot_count
                FROM provider_events AS pe
                JOIN ranked_snapshots AS rs
                  ON rs.provider = pe.provider
                 AND rs.source_event_id = pe.source_event_id
                 AND rs.row_number = 1
                {where}
                ORDER BY
                    CASE WHEN pe.start_time IS NULL THEN 1 ELSE 0 END,
                    pe.start_time ASC, rs.captured_at DESC
                LIMIT ?
                """,
                params,
            ).fetchall()
        return [
            {
                "provider": row["provider"],
                "source_event_id": row["source_event_id"],
                "sport": row["sport"],
                "competition": row["competition"],
                "name": row["name"],
                "start_time": row["start_time"],
                "status": row["status"],
                "raw": json.loads(row["raw_json"]),
                "last_seen_at": row["last_seen_at"],
                "latest_snapshot": {
                    "snapshot_id": row["snapshot_id"],
                    "scan_id": row["scan_id"],
                    "captured_at": row["captured_at"],
                    "snapshot_count": row["snapshot_count"],
                    "markets": json.loads(row["markets_json"]),
                },
            }
            for row in rows
        ]

    def selection_price_history(
        self,
        provider: str,
        source_event_id: str,
        source_market_id: str,
        source_selection_id: str,
        limit: int = 500,
        source_book_id: str | None = None,
    ) -> list[dict[str, Any]]:
        """Return chronologically ordered prices for one provider-native selection."""
        if not 1 <= limit <= 2000:
            raise ValueError("limit must be between 1 and 2000")
        with self._connection() as connection:
            rows = connection.execute(
                """
                SELECT id, captured_at, markets_json
                FROM market_snapshots
                WHERE provider = ? AND source_event_id = ?
                ORDER BY captured_at DESC, id DESC
                LIMIT ?
                """,
                (provider, source_event_id, limit),
            ).fetchall()

        observations: list[dict[str, Any]] = []
        for row in reversed(rows):
            markets = json.loads(row["markets_json"])
            for market in markets:
                if market.get("source_market_id") != source_market_id:
                    continue
                if source_book_id and market.get("source_book_id") != source_book_id:
                    continue
                for selection in market.get("selections", []):
                    if selection.get("source_selection_id") != source_selection_id:
                        continue
                    price = selection.get("odds_decimal")
                    if (
                        isinstance(price, bool)
                        or not isinstance(price, (int, float))
                        or price <= 0
                    ):
                        continue
                    observations.append(
                        {
                            "captured_at": row["captured_at"],
                            "provider": provider,
                            "source_event_id": source_event_id,
                            "source_market_id": source_market_id,
                            "source_selection_id": source_selection_id,
                            "source_book_id": market.get("source_book_id"),
                            "source_book_name": market.get("source_book_name"),
                            "market_name": market.get("name"),
                            "market_period": market.get("period"),
                            "market_line": market.get("line"),
                            "market_status": market.get("status"),
                            "selection_name": selection.get("name"),
                            "odds_decimal": float(price),
                        }
                    )
        observed_books = {
            item["source_book_id"] for item in observations
            if item.get("source_book_id")
        }
        if source_book_id is None and len(observed_books) > 1:
            raise ValueError(
                "source_book_id is required when this selection exists at multiple bookmakers"
            )
        return observations

    def event_sport(self, provider: str, source_event_id: str) -> str | None:
        """Return the latest known sport label for a provider-native event."""
        with self._connection() as connection:
            row = connection.execute(
                """
                SELECT sport FROM provider_events
                WHERE provider = ? AND source_event_id = ?
                """,
                (provider, source_event_id),
            ).fetchone()
        return row["sport"] if row else None


    def source_book_coverage_report(
        self, provider: str | None = None
    ) -> dict[str, Any]:
        """Summarize actually observed markets by provider-native bookmaker ID."""
        clauses = []
        parameters: list[Any] = []
        if provider:
            clauses.append("ms.provider = ?")
            parameters.append(provider)
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        with self._connection() as connection:
            rows = connection.execute(
                f"""
                SELECT ms.id, ms.provider, ms.source_event_id, ms.captured_at,
                       ms.markets_json, sr.package
                FROM market_snapshots AS ms
                LEFT JOIN scan_runs AS sr ON sr.scan_id = ms.scan_id
                {where}
                ORDER BY ms.captured_at DESC, ms.id DESC
                """,
                parameters,
            ).fetchall()
            if provider:
                event_rows = connection.execute(
                    """
                    SELECT provider, source_event_id, sport, competition
                    FROM provider_events WHERE provider = ?
                    """,
                    (provider,),
                ).fetchall()
            else:
                event_rows = connection.execute(
                    "SELECT provider, source_event_id, sport, competition FROM provider_events"
                ).fetchall()

        event_details = {
            (row["provider"], row["source_event_id"]): {
                "sport": row["sport"], "competition": row["competition"]
            }
            for row in event_rows
        }
        grouped: dict[tuple[str, str], dict[str, Any]] = {}
        unattributed_observations = 0
        for row in rows:
            for market in json.loads(row["markets_json"]):
                book_id = market.get("source_book_id")
                if book_id is None or str(book_id).strip() == "":
                    unattributed_observations += 1
                    continue
                key = (row["provider"], str(book_id))
                stats = grouped.setdefault(key, {
                    "provider_id": row["provider"],
                    "source_book_id": str(book_id),
                    "source_book_name": market.get("source_book_name"),
                    "snapshot_ids": set(),
                    "event_ids": set(),
                    "market_names": set(),
                    "market_observations": 0,
                    "selections_received": 0,
                    "last_captured_at": row["captured_at"],
                    "sports": set(),
                    "competitions": set(),
                    "packages": set(),
                })
                stats["snapshot_ids"].add(row["id"])
                stats["event_ids"].add(row["source_event_id"])
                stats["market_observations"] += 1
                if row["package"]:
                    stats["packages"].add(row["package"])
                if not stats["source_book_name"] and market.get("source_book_name"):
                    stats["source_book_name"] = market["source_book_name"]
                if market.get("name"):
                    stats["market_names"].add(str(market["name"]))
                stats["selections_received"] += len(market.get("selections", []))
                details = event_details.get((row["provider"], row["source_event_id"]), {})
                if details.get("sport"):
                    stats["sports"].add(details["sport"])
                if details.get("competition"):
                    stats["competitions"].add(details["competition"])

        source_books = []
        for stats in grouped.values():
            source_books.append({
                "provider_id": stats["provider_id"],
                "source_book_id": stats["source_book_id"],
                "source_book_name": stats["source_book_name"],
                "snapshots_observed": len(stats["snapshot_ids"]),
                "events_observed": len(stats["event_ids"]),
                "market_observations": stats["market_observations"],
                "distinct_market_names": len(stats["market_names"]),
                "packages_observed": sorted(stats["packages"]),
                "market_names_observed": sorted(stats["market_names"]),
                "selections_received": stats["selections_received"],
                "sports_observed": sorted(stats["sports"]),
                "competitions_observed": sorted(stats["competitions"]),
                "last_captured_at": stats["last_captured_at"],
            })
        source_books.sort(key=lambda item: (
            item["provider_id"], (item["source_book_name"] or "").casefold(),
            item["source_book_id"],
        ))
        return {
            "source_books": source_books,
            "source_book_count": len(source_books),
            "unattributed_market_observations": unattributed_observations,
            "note": (
                "Counts describe stored observations, not a guarantee of complete "
                "bookmaker market inventory."
            ),
        }


    def provider_capability_report(
        self, provider: str | None = None
    ) -> dict[str, Any]:
        """Report source capabilities evidenced by scans and persisted observations.

        This describes what has actually been discovered or observed. It is not
        a statement of commercial entitlement, geographic availability or feed
        completeness.
        """
        clauses = []
        parameters: list[Any] = []
        if provider:
            clauses.append("provider = ?")
            parameters.append(provider)
        where = " WHERE " + " AND ".join(clauses) if clauses else ""

        with self._connection() as connection:
            scan_rows = connection.execute(
                f"""
                SELECT provider, package, started_at, completed_at, status
                FROM scan_runs
                {where}
                ORDER BY started_at DESC
                """,
                parameters,
            ).fetchall()
            discovery_rows = connection.execute(
                f"""
                SELECT provider, stage, package, source_id, name, captured_at
                FROM provider_discovery_items
                {where}
                ORDER BY captured_at DESC, id DESC
                """,
                parameters,
            ).fetchall()
            event_rows = connection.execute(
                f"""
                SELECT provider, source_event_id, sport, competition, status, last_seen_at
                FROM provider_events
                {where}
                """,
                parameters,
            ).fetchall()
            market_rows = connection.execute(
                f"""
                SELECT ms.provider, ms.source_event_id, ms.captured_at,
                       ms.markets_json, sr.package
                FROM market_snapshots AS ms
                LEFT JOIN scan_runs AS sr ON sr.scan_id = ms.scan_id
                {" WHERE ms.provider = ?" if provider else ""}
                ORDER BY ms.captured_at DESC
                """,
                (provider,) if provider else [],
            ).fetchall()

        reports: dict[str, dict[str, Any]] = {}

        def ensure(provider_id: str) -> dict[str, Any]:
            return reports.setdefault(provider_id, {
                "scan_packages": set(),
                "scan_count": 0,
                "complete_scans": 0,
                "partial_scans": 0,
                "last_scan_status": None,
                "last_scan_started_at": None,
                "last_scan_completed_at": None,
                "last_successful_scan_at": None,
                "discovery_packages": set(),
                "discovery_ids": {
                    "books": set(), "sports": set(),
                    "competitions": set(), "stages": set(),
                },
                "discovery_names": {
                    "books": set(), "sports": set(),
                    "competitions": set(), "stages": set(),
                },
                "event_ids": set(),
                "event_sports": set(),
                "event_competitions": set(),
                "event_statuses": {},
                "market_packages": set(),
                "market_event_ids": set(),
                "market_book_ids": set(),
                "market_ids": set(),
                "market_names": set(),
                "market_states": {},
                "market_observations": 0,
                "selections_received": 0,
                "classified_market_observations": 0,
                "unclassified_market_observations": 0,
                "live_market_observations": 0,
                "last_market_observation_at": None,
            })

        # Scan health is deliberately separate from observations. A failed scan
        # must remain visible even when earlier successful data still exists.
        for row in scan_rows:
            stats = ensure(row["provider"])
            stats["scan_count"] += 1
            if row["package"]:
                stats["scan_packages"].add(row["package"])
            if stats["last_scan_started_at"] is None:
                stats["last_scan_status"] = row["status"]
                stats["last_scan_started_at"] = row["started_at"]
                stats["last_scan_completed_at"] = row["completed_at"]
            if row["status"] == "complete":
                stats["complete_scans"] += 1
                if (
                    stats["last_successful_scan_at"] is None
                    or (row["completed_at"] or "") > stats["last_successful_scan_at"]
                ):
                    stats["last_successful_scan_at"] = row["completed_at"]
            elif row["status"] == "partial":
                stats["partial_scans"] += 1

        for row in discovery_rows:
            stats = ensure(row["provider"])
            if row["package"]:
                stats["discovery_packages"].add(row["package"])
            stage = row["stage"]
            if stage in stats["discovery_ids"]:
                if row["source_id"]:
                    stats["discovery_ids"][stage].add(str(row["source_id"]))
                if row["name"]:
                    stats["discovery_names"][stage].add(str(row["name"]))

        for row in event_rows:
            stats = ensure(row["provider"])
            stats["event_ids"].add(row["source_event_id"])
            if row["sport"]:
                stats["event_sports"].add(row["sport"])
            if row["competition"]:
                stats["event_competitions"].add(row["competition"])
            event_status = row["status"] or "unknown"
            stats["event_statuses"][event_status] = (
                stats["event_statuses"].get(event_status, 0) + 1
            )

        for row in market_rows:
            stats = ensure(row["provider"])
            stats["market_event_ids"].add(row["source_event_id"])
            if row["package"]:
                stats["market_packages"].add(row["package"])
            if stats["last_market_observation_at"] is None:
                stats["last_market_observation_at"] = row["captured_at"]
            for market in json.loads(row["markets_json"]):
                stats["market_observations"] += 1
                if market.get("source_market_id") is not None:
                    stats["market_ids"].add(str(market["source_market_id"]))
                if market.get("name"):
                    stats["market_names"].add(str(market["name"]))
                if market.get("source_book_id") is not None:
                    stats["market_book_ids"].add(str(market["source_book_id"]))
                state = str(market.get("status") or "unknown").casefold()
                stats["market_states"][state] = (
                    stats["market_states"].get(state, 0) + 1
                )
                if state in {"live", "in_play", "in-play", "inplay"}:
                    stats["live_market_observations"] += 1
                if market.get("classified") is True:
                    stats["classified_market_observations"] += 1
                else:
                    stats["unclassified_market_observations"] += 1
                stats["selections_received"] += len(market.get("selections", []))

        provider_reports: dict[str, dict[str, Any]] = {}
        for provider_id, stats in sorted(reports.items()):
            discovered_sports = stats["discovery_ids"]["sports"]
            observed_sports = stats["event_sports"]
            sports = discovered_sports | observed_sports
            discovered_competitions = stats["discovery_ids"]["competitions"]
            stages = stats["discovery_ids"]["stages"]
            market_packages = stats["market_packages"]
            package_evidence = stats["scan_packages"] | stats["discovery_packages"] | market_packages
            provider_reports[provider_id] = {
                "provider_id": provider_id,
                "scan_health": {
                    "scan_count": stats["scan_count"],
                    "complete_scans": stats["complete_scans"],
                    "partial_scans": stats["partial_scans"],
                    "last_scan_status": stats["last_scan_status"],
                    "last_scan_started_at": stats["last_scan_started_at"],
                    "last_scan_completed_at": stats["last_scan_completed_at"],
                    "last_successful_scan_at": stats["last_successful_scan_at"],
                },
                "packages_observed": sorted(package_evidence),
                "catalogue_discovery": {
                    "book_entries_discovered": len(stats["discovery_ids"]["books"]),
                    "book_names_discovered": sorted(stats["discovery_names"]["books"]),
                    "sports_discovered": sorted(sports),
                    "sports_discovered_count": len(sports),
                    "competitions_discovered": sorted(discovered_competitions),
                    "competition_names_discovered": sorted(
                        stats["discovery_names"]["competitions"]
                    ),
                    "stages_discovered": sorted(stages),
                    "stage_names_discovered": sorted(stats["discovery_names"]["stages"]),
                },
                "observed_activity": {
                    "events_observed": len(stats["event_ids"]),
                    "events_with_market_observations": len(stats["market_event_ids"]),
                    "sports_with_event_observations": sorted(observed_sports),
                    "competitions_with_event_observations": sorted(
                        stats["event_competitions"]
                    ),
                    "bookmakers_with_market_observations": len(stats["market_book_ids"]),
                    "source_book_ids_observed": sorted(stats["market_book_ids"]),
                    "market_observations": stats["market_observations"],
                    "distinct_source_market_ids": len(stats["market_ids"]),
                    "distinct_source_market_names": sorted(stats["market_names"]),
                    "selections_received": stats["selections_received"],
                    "market_state_observations": dict(sorted(stats["market_states"].items())),
                    "live_market_observations": stats["live_market_observations"],
                    "classified_market_observations": stats["classified_market_observations"],
                    "unclassified_market_observations": stats["unclassified_market_observations"],
                    "last_market_observation_at": stats["last_market_observation_at"],
                },
                "scope_assessment": {
                    "regional_availability": "not_established",
                    "proprietary_game_coverage": "not_observed",
                    "live_markets": (
                        "observed" if stats["live_market_observations"] > 0
                        else "not_observed"
                    ),
                    "prematch_package": (
                        "observed" if any("prematch" in str(item).casefold()
                                          for item in package_evidence)
                        else "not_observed"
                    ),
                    "note": (
                        "Not observed does not mean unsupported. Directory and feed "
                        "observations do not establish legal availability, commercial "
                        "entitlement or complete source coverage."
                    ),
                },
            }

        return {
            "provider_filter": provider,
            "provider_count": len(provider_reports),
            "providers": provider_reports,
            "evidence_basis": "persisted scan, catalogue, event and market observations",
            "note": (
                "This report measures observed capability only. It does not infer "
                "unseen sports, regions, products, market families or entitlements."
            ),
        }

    def provider_health_report(
        self,
        provider: str | None = None,
        *,
        stale_after_seconds: int = 1800,
        as_of: datetime | None = None,
    ) -> dict[str, Any]:
        """Summarize recorded collection reliability without probing providers.

        Health labels describe local scan history only. They do not prove provider
        uptime, contractual entitlement, bookmaker coverage or data completeness.
        """
        if (
            isinstance(stale_after_seconds, bool)
            or not isinstance(stale_after_seconds, int)
            or not 1 <= stale_after_seconds <= 604800
        ):
            raise ValueError("stale_after_seconds must be between 1 and 604800")

        reference_time = as_of or datetime.now(timezone.utc)
        if not isinstance(reference_time, datetime):
            raise ValueError("as_of must be a datetime")
        if reference_time.tzinfo is None:
            reference_time = reference_time.replace(tzinfo=timezone.utc)
        reference_time = reference_time.astimezone(timezone.utc)

        def parse_timestamp(value: str | None) -> datetime | None:
            if not value:
                return None
            try:
                parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
            except (TypeError, ValueError):
                return None
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            return parsed.astimezone(timezone.utc)

        clauses = []
        parameters: list[Any] = []
        if provider:
            clauses.append("sr.provider = ?")
            parameters.append(provider)
        where = " WHERE " + " AND ".join(clauses) if clauses else ""

        with self._connection() as connection:
            rows = connection.execute(
                f"""
                SELECT sr.scan_id, sr.provider, sr.package, sr.started_at,
                       sr.completed_at, sr.status, sf.stage
                FROM scan_runs AS sr
                LEFT JOIN scan_failures AS sf ON sf.scan_id = sr.scan_id
                {where}
                ORDER BY sr.provider ASC, sr.started_at DESC, sr.scan_id DESC,
                         sf.stage ASC
                """,
                parameters,
            ).fetchall()

        scans_by_provider: dict[str, list[dict[str, Any]]] = {}
        scans_by_id: dict[str, dict[str, Any]] = {}
        for row in rows:
            scan = scans_by_id.get(row["scan_id"])
            if scan is None:
                scan = {
                    "scan_id": row["scan_id"],
                    "package": row["package"],
                    "started_at": row["started_at"],
                    "completed_at": row["completed_at"],
                    "status": row["status"],
                    "failure_stages": [],
                }
                scans_by_id[row["scan_id"]] = scan
                scans_by_provider.setdefault(row["provider"], []).append(scan)
            if row["stage"]:
                scan["failure_stages"].append(row["stage"])

        provider_reports: dict[str, dict[str, Any]] = {}
        for provider_id, scans in sorted(scans_by_provider.items()):
            latest = scans[0]
            recent = scans[:10]
            last_success = next(
                (
                    item for item in scans
                    if item["status"] == "complete" and item["completed_at"]
                ),
                None,
            )
            last_success_at = (
                last_success["completed_at"] if last_success else None
            )
            last_success_time = parse_timestamp(last_success_at)
            last_success_age = (
                max(0, int((reference_time - last_success_time).total_seconds()))
                if last_success_time else None
            )
            latest_start_time = parse_timestamp(latest["started_at"])
            latest_completed_time = parse_timestamp(latest["completed_at"])
            latest_start_age = (
                max(0, int((reference_time - latest_start_time).total_seconds()))
                if latest_start_time else None
            )
            latest_duration = (
                round(max(0.0, (latest_completed_time - latest_start_time).total_seconds()), 3)
                if latest_completed_time and latest_start_time else None
            )
            recent_complete = sum(item["status"] == "complete" for item in recent)
            recent_partial = sum(item["status"] == "partial" for item in recent)
            recent_running = sum(item["status"] == "running" for item in recent)
            recent_failure_stages: dict[str, int] = {}
            for item in recent:
                for stage in item["failure_stages"]:
                    recent_failure_stages[stage] = recent_failure_stages.get(stage, 0) + 1
            recent_failure_count = sum(recent_failure_stages.values())

            if latest["status"] == "running":
                if (
                    (last_success_age is not None and last_success_age > stale_after_seconds)
                    or (latest_start_age is not None and latest_start_age > stale_after_seconds)
                ):
                    health_status = "stale"
                else:
                    health_status = "running"
            elif last_success_time is None:
                health_status = "degraded"
            elif last_success_age is not None and last_success_age > stale_after_seconds:
                health_status = "stale"
            elif latest["status"] != "complete" or recent_partial > 0:
                health_status = "degraded"
            else:
                health_status = "healthy"

            provider_reports[provider_id] = {
                "provider_id": provider_id,
                "health_status": health_status,
                "stale_after_seconds": stale_after_seconds,
                "last_scan": {
                    **latest,
                    "failure_count": len(latest["failure_stages"]),
                },
                "last_scan_age_seconds": latest_start_age,
                "last_scan_duration_seconds": latest_duration,
                "last_successful_scan_at": last_success_at,
                "last_success_age_seconds": last_success_age,
                "recent_window": {
                    "window_size": len(recent),
                    "complete_scans": recent_complete,
                    "partial_scans": recent_partial,
                    "running_scans": recent_running,
                    "failure_count": recent_failure_count,
                    "failure_stage_counts": dict(sorted(recent_failure_stages.items())),
                    "complete_scan_rate": (
                        round(recent_complete / len(recent), 4) if recent else None
                    ),
                },
                "note": (
                    "Based on locally recorded scans only. This is not an independent "
                    "provider uptime probe and does not establish feed entitlement, "
                    "geographic availability, market completeness or failover safety."
                ),
            }

        return {
            "provider_filter": provider,
            "provider_count": len(provider_reports),
            "stale_after_seconds": stale_after_seconds,
            "providers": provider_reports,
            "evidence_basis": "locally persisted scan_runs and scan_failures",
            "note": (
                "Health is based on recorded collection outcomes. Providers without "
                "recorded scans are not included; no external uptime probe is performed."
            ),
        }
