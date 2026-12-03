from dataclasses import asdict
from datetime import datetime, timezone

from app.providers.base import ProviderEvent, ProviderMarket, ProviderSelection
from app.services.fixture_discovery import search_stored_fixture_candidates
from app.services.market_inventory import EventMarketSnapshot
from app.services.market_data_quality import audit_market_batch
from app.services.ingestion import IngestionReport
from app.services.sqlite_store import SQLiteMarketStore


NOW = datetime(2026, 11, 28, 18, 0, tzinfo=timezone.utc)


def add_fixture(store, *, provider="feed-a", event_id="event-1",
                name="Arsenal v Chelsea", home="Arsenal", away="Chelsea",
                competition="Premier League", start="2026-11-28T20:00:00Z",
                captured="2026-11-28T17:55:00+00:00"):
    store.start_scan(
        f"scan-{provider}-{event_id}", provider, "2026-11-28", "prematch",
        captured,
    )
    event = ProviderEvent(
        provider=provider, source_event_id=event_id, sport="football",
        competition=competition, name=name, start_time=start, status="scheduled",
        raw={"sport_event": {"competitors": [
            {"name": home, "qualifier": "home"},
            {"name": away, "qualifier": "away"},
        ]}},
    )
    store.record_event(event, captured)
    market = ProviderMarket(
        provider=provider, source_event_id=event_id, source_market_id="market-1",
        name="Match Result", period="90min", line=None, status="active",
        selections=[
            ProviderSelection("home", home, 1.8),
            ProviderSelection("draw", "Draw", 3.4),
            ProviderSelection("away", away, 4.2),
        ],
        source_book_id="book-1", source_book_name="Example Book",
    )
    snapshot_markets = [asdict(market)]
    audit = audit_market_batch(
        provider_id=provider,
        event={"source_event_id": event_id, "sport": "football", "name": name, "start_time": start},
        markets=snapshot_markets,
    )
    store.record_snapshot(
        EventMarketSnapshot(
            provider=provider, source_event_id=event_id,
            captured_at=datetime.fromisoformat(captured.replace("Z", "+00:00")),
            markets=(market,),
        ),
        f"scan-{provider}-{event_id}",
    )
    report = IngestionReport(
        provider=provider, scan_date="2026-11-28",
        started_at=datetime.fromisoformat(captured.replace("Z", "+00:00")),
    )
    report.completed_at = datetime.fromisoformat(captured.replace("Z", "+00:00"))
    report.data_quality_audits = [audit]
    report.quality_passed_events = 1 if audit["status"] == "pass" else 0
    report.quality_review_events = 1 if audit["status"] == "review" else 0
    report.quality_failed_events = 1 if audit["status"] == "fail" else 0
    store.finish_scan(f"scan-{provider}-{event_id}", report)


def test_fixture_search_returns_ranked_candidate_with_stored_market_evidence(tmp_path):
    store = SQLiteMarketStore(tmp_path / "fixtures.sqlite3")
    add_fixture(store)
    add_fixture(store, event_id="event-2", name="Liverpool v Everton",
                home="Liverpool", away="Everton", start="2026-11-29T15:00:00Z")
    result = search_stored_fixture_candidates(
        store=store, event_description="Arsenal vs Chelsea",
        sport="football", now=NOW,
    )
    assert result["status"] == "candidates_found"
    assert result["candidate_count"] == 1
    item = result["candidates"][0]
    assert item["event"]["source_event_id"] == "event-1"
    assert item["event"]["home"] == "Arsenal"
    assert item["match_strength"] == "strong"
    assert item["status"] == "requires_user_confirmation"
    assert item["market_evidence"]["freshness"] == "fresh"
    assert item["market_evidence"]["markets"][0]["source_market_id"] == "market-1"
    assert item["market_evidence"]["markets"][0]["selections"][0]["odds_decimal"] == 1.8


def test_fixture_search_handles_reversed_team_order_and_sport_filter(tmp_path):
    store = SQLiteMarketStore(tmp_path / "fixtures.sqlite3")
    add_fixture(store)
    result = search_stored_fixture_candidates(
        store=store, event_description="Chelsea v Arsenal", sport="football", now=NOW,
    )
    assert result["candidate_count"] == 1
    assert result["candidates"][0]["components"]["reversed_home_away"] is True
    assert result["candidates"][0]["status"] == "requires_user_confirmation"
    no_sport = search_stored_fixture_candidates(
        store=store, event_description="Arsenal v Chelsea", sport="basketball", now=NOW,
    )
    assert no_sport["status"] == "no_stored_fixture_candidates"


def test_fixture_search_uses_competition_and_kickoff_context(tmp_path):
    store = SQLiteMarketStore(tmp_path / "fixtures.sqlite3")
    add_fixture(store, competition="Premier League")
    add_fixture(store, provider="feed-b", event_id="event-2",
                competition="Cup", start="2026-11-30T20:00:00Z")
    result = search_stored_fixture_candidates(
        store=store, event_description="Arsenal vs Chelsea",
        competition="Premier League", start_time="2026-11-28T20:00:00Z",
        now=NOW,
    )
    assert result["candidate_count"] >= 1
    assert result["candidates"][0]["event"]["competition"] == "Premier League"
    assert result["candidates"][0]["components"]["kickoff_delta_minutes"] == 0


def test_fixture_search_marks_old_snapshots_stale_and_does_not_auto_confirm(tmp_path):
    store = SQLiteMarketStore(tmp_path / "fixtures.sqlite3")
    add_fixture(store, captured="2026-11-28T15:00:00+00:00")
    result = search_stored_fixture_candidates(
        store=store, event_description="Arsenal v Chelsea", now=NOW,
    )
    assert result["candidates"][0]["market_evidence"]["freshness"] == "stale"
    assert result["candidates"][0]["status"] == "requires_user_confirmation"


def test_fixture_search_empty_database_is_honest_and_validates_query(tmp_path):
    import pytest
    store = SQLiteMarketStore(tmp_path / "empty.sqlite3")
    result = search_stored_fixture_candidates(
        store=store, event_description="No Such Fixture", now=NOW,
    )
    assert result["status"] == "no_stored_fixture_candidates"
    assert result["candidates"] == []
    with pytest.raises(ValueError):
        search_stored_fixture_candidates(store=store, event_description=" ")



def test_fixture_discovery_excludes_snapshots_without_quality_pass(tmp_path):
    import json
    store = SQLiteMarketStore(tmp_path / "fixtures.sqlite3")
    add_fixture(store)
    with store._connection() as connection:
        row = connection.execute(
            "SELECT report_json FROM scan_runs WHERE scan_id = ?",
            ("scan-feed-a-event-1",),
        ).fetchone()
        report = json.loads(row["report_json"])
        report["data_quality_audits"][0]["status"] = "review"
        report["data_quality_audits"][0]["safe_for_downstream_processing"] = False
        connection.execute(
            "UPDATE scan_runs SET report_json = ? WHERE scan_id = ?",
            (json.dumps(report), "scan-feed-a-event-1"),
        )
    result = search_stored_fixture_candidates(
        store=store, event_description="Arsenal v Chelsea", now=NOW,
    )
    assert result["candidate_count"] == 0
    assert result["quality_excluded_count"] == 1
