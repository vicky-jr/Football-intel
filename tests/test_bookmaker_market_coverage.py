import json
from datetime import datetime, timezone

from app.providers.base import ProviderEvent, ProviderMarket, ProviderSelection
from app.services.market_inventory import EventMarketSnapshot
from app.services.sqlite_store import SQLiteMarketStore


def _event(event_id: str, sport: str) -> ProviderEvent:
    return ProviderEvent(
        provider="oddsrelay-raw-ng",
        source_event_id=event_id,
        sport=sport,
        competition="Nigeria Premier League",
        name=f"Home {event_id} v Away",
        start_time="2026-12-04T15:00:00Z",
        status=None,
    )


def _market(book_id: str, book_name: str, market_id: str) -> ProviderMarket:
    return ProviderMarket(
        provider="oddsrelay-raw-ng",
        source_event_id="event-1",
        source_market_id=market_id,
        name=market_id,
        period=None,
        line=None,
        status=None,
        selections=[
            ProviderSelection("home", "Home", 1.8),
            ProviderSelection("draw", "Draw", 3.2),
        ],
        source_updated_at="2026-12-03T17:00:00Z",
        source_book_id=book_id,
        source_book_name=book_name,
    )


def test_bookmaker_market_coverage_reports_only_observed_snapshot_evidence(tmp_path):
    store = SQLiteMarketStore(tmp_path / "coverage.sqlite3")
    now = datetime(2026, 12, 3, 17, 5, tzinfo=timezone.utc)
    store.start_scan("scan-1", "oddsrelay-raw-ng", "2026-12-03", "raw", now.isoformat())

    event = _event("event-1", "Soccer")
    store.record_event(event, now.isoformat())
    snapshot = EventMarketSnapshot(
        provider=event.provider,
        source_event_id=event.source_event_id,
        captured_at=now,
        markets=(
            _market("sportybet", "SportyBet", "h2h"),
            _market("bet9ja", "Bet9ja", "totals"),
        ),
    )
    store.record_snapshot(snapshot, "scan-1")
    with store._connection() as connection:
        connection.execute(
            "UPDATE scan_runs SET report_json = ? WHERE scan_id = ?",
            (
                '{"data_quality_audits":[{"source_event_id":"event-1","status":"pass",'
                '"safe_for_downstream_processing":true}]}',
                "scan-1",
            ),
        )

    report = store.bookmaker_market_coverage_report()

    assert report["basis"] == "persisted_provider_market_snapshots"
    assert report["observation_group_count"] == 2
    assert report["quality_excluded_snapshot_count"] == 0
    assert report["quality_gate"] == "only_snapshots_with_traceable_structural_quality_pass_are_included"
    by_book = {row["source_book_id"]: row for row in report["observations"]}
    assert by_book["sportybet"]["source_book_name"] == "SportyBet"
    assert by_book["sportybet"]["sport"] == "Soccer"
    assert by_book["sportybet"]["source_market_id"] == "h2h"
    assert by_book["sportybet"]["events_observed"] == 1
    assert by_book["sportybet"]["selection_observations"] == 2
    assert by_book["bet9ja"]["market_name"] == "totals"
    assert all(
        row["evidence_status"] == "observed_in_persisted_snapshots"
        for row in report["observations"]
    )
    assert "Absence is not proof" in report["interpretation"]


def test_bookmaker_market_coverage_is_empty_without_persisted_snapshots(tmp_path):
    store = SQLiteMarketStore(tmp_path / "empty.sqlite3")
    report = store.bookmaker_market_coverage_report()
    assert report["observation_group_count"] == 0
    assert report["observations"] == []



def test_bookmaker_market_coverage_excludes_missing_or_failed_quality_audits(tmp_path):
    store = SQLiteMarketStore(tmp_path / "quality-gate.sqlite3")
    now = datetime(2026, 12, 3, 17, 5, tzinfo=timezone.utc)

    for scan_id, event_id, audit in (
        ("scan-failed", "event-failed", {
            "source_event_id": "event-failed",
            "status": "fail",
            "safe_for_downstream_processing": False,
        }),
        ("scan-missing", "event-missing", None),
    ):
        store.start_scan(scan_id, "oddsrelay-raw-ng", "2026-12-03", "raw", now.isoformat())
        event = _event(event_id, "Soccer")
        store.record_event(event, now.isoformat())
        snapshot = EventMarketSnapshot(
            provider=event.provider,
            source_event_id=event.source_event_id,
            captured_at=now,
            markets=(_market("sportybet", "SportyBet", "h2h"),),
        )
        store.record_snapshot(snapshot, scan_id)
        if audit is not None:
            with store._connection() as connection:
                connection.execute(
                    "UPDATE scan_runs SET report_json = ? WHERE scan_id = ?",
                    (json.dumps({"data_quality_audits": [audit]}), scan_id),
                )

    report = store.bookmaker_market_coverage_report()

    assert report["observation_group_count"] == 0
    assert report["observations"] == []
    assert report["quality_excluded_snapshot_count"] == 2
