from dataclasses import asdict
from datetime import datetime, timezone

from app.providers.base import ProviderEvent, ProviderMarket, ProviderSelection
from app.services.fixture_discovery import search_stored_fixture_candidates
from app.services.market_inventory import EventMarketSnapshot
from app.services.sqlite_store import SQLiteMarketStore
from app.services.market_data_quality import audit_market_batch
from app.services.ingestion import IngestionReport
from app.services.selection_review import preview_stored_market_selection


NOW = datetime(2026, 11, 28, 18, 0, tzinfo=timezone.utc)



def _finish_quality_scan(store, scan_id, provider, event_id, start, markets, captured):
    audit = audit_market_batch(
        provider_id=provider,
        event={"source_event_id": event_id, "sport": "football",
               "name": "Arsenal v Chelsea", "start_time": start},
        markets=[asdict(market) for market in markets],
    )
    report = IngestionReport(
        provider=provider, scan_date="2026-11-28",
        started_at=datetime.fromisoformat(captured.replace("Z", "+00:00")),
    )
    report.completed_at = datetime.fromisoformat(captured.replace("Z", "+00:00"))
    report.data_quality_audits = [audit]
    report.quality_passed_events = int(audit["status"] == "pass")
    report.quality_review_events = int(audit["status"] == "review")
    report.quality_failed_events = int(audit["status"] == "fail")
    store.finish_scan(scan_id, report)



def _store_with_snapshot(tmp_path, *, market_status="active", captured="2026-11-28T17:55:00+00:00"):
    store = SQLiteMarketStore(tmp_path / "review.sqlite3")
    store.start_scan(f"scan-{market_status}-{captured}", "feed-a", "2026-11-28", "prematch", captured)
    event = ProviderEvent("feed-a", "event-1", "football", "Premier League",
                          "Arsenal v Chelsea", "2026-11-28T20:00:00Z", "scheduled")
    store.record_event(event, captured)
    market = ProviderMarket(
        provider="feed-a", source_event_id="event-1", source_market_id="market-1",
        name="Match Result", period="90min", line=None, status=market_status,
        selections=[ProviderSelection("home", "Arsenal", 1.8), ProviderSelection("draw", "Draw", 3.4)],
        source_book_id="book-1", source_book_name="Example Book",
    )
    store.record_snapshot(EventMarketSnapshot(
        "feed-a", "event-1",
        datetime.fromisoformat(captured.replace("Z", "+00:00")), (market,),
    ), f"scan-{market_status}-{captured}")
    _finish_quality_scan(store, f"scan-{market_status}-{captured}", "feed-a", "event-1",
                         "2026-11-28T20:00:00Z", [market], captured)
    return store


def test_selection_review_returns_exact_native_identity_and_requires_confirmation(tmp_path):
    store = _store_with_snapshot(tmp_path)
    result = preview_stored_market_selection(
        store=store, provider_id="feed-a", source_event_id="event-1",
        source_market_id="market-1", source_selection_id="home",
        source_book_id="book-1", now=NOW,
    )
    assert result["status"] == "selection_review_ready"
    assert result["review_status"] == "awaiting_user_confirmation"
    assert result["selection"]["odds_decimal"] == 1.8
    assert result["selection"]["source_book_id"] == "book-1"
    assert result["canonical_resolution"] == "not_attempted"
    assert result["selection"]["selectable_for_next_step"] is True


def test_selection_review_rejects_stale_and_suspended_quotes(tmp_path):
    stale = _store_with_snapshot(tmp_path, captured="2026-11-28T16:00:00+00:00")
    result = preview_stored_market_selection(
        store=stale, provider_id="feed-a", source_event_id="event-1",
        source_market_id="market-1", source_selection_id="home", now=NOW,
    )
    assert result["status"] == "selection_found_with_restrictions"
    assert result["selection"]["selectable_for_next_step"] is False

    suspended = _store_with_snapshot(tmp_path, market_status="suspended")
    result = preview_stored_market_selection(
        store=suspended, provider_id="feed-a", source_event_id="event-1",
        source_market_id="market-1", source_selection_id="home", now=NOW,
    )
    assert result["selection"]["market_status"] == "suspended"
    assert result["selection"]["selectable_for_next_step"] is False


def test_selection_review_requires_exact_bookmaker_when_market_id_collides(tmp_path):
    store = _store_with_snapshot(tmp_path)
    store.start_scan("scan-2", "feed-a", "2026-11-28", "prematch", "2026-11-28T17:56:00+00:00")
    from app.services.market_inventory import EventMarketSnapshot
    from app.providers.base import ProviderMarket, ProviderSelection
    markets = (
        ProviderMarket(
            provider="feed-a", source_event_id="event-1", source_market_id="market-1",
            name="Match Result", period="90min", line=None, status="active",
            selections=[ProviderSelection("home", "Arsenal", 1.8)],
            source_book_id="book-1", source_book_name="Example Book",
        ),
        ProviderMarket(
            provider="feed-a", source_event_id="event-1", source_market_id="market-1",
            name="Match Result", period="90min", line=None, status="active",
            selections=[ProviderSelection("home", "Arsenal", 1.9)],
            source_book_id="book-2", source_book_name="Other Book",
        ),
    )
    store.record_snapshot(EventMarketSnapshot(
        "feed-a", "event-1", datetime(2026, 11, 28, 17, 56, tzinfo=timezone.utc),
        markets,
    ), "scan-2")
    _finish_quality_scan(store, "scan-2", "feed-a", "event-1",
                         "2026-11-28T20:00:00Z", list(markets), "2026-11-28T17:56:00+00:00")
    result = preview_stored_market_selection(
        store=store, provider_id="feed-a", source_event_id="event-1",
        source_market_id="market-1", source_selection_id="home", now=NOW,
    )
    assert result["status"] == "ambiguous_market_identity"
    assert result["matching_market_count"] == 2

    exact = preview_stored_market_selection(
        store=store, provider_id="feed-a", source_event_id="event-1",
        source_market_id="market-1", source_selection_id="home",
        source_book_id="book-2", now=NOW,
    )
    assert exact["selection"]["source_book_id"] == "book-2"
    assert exact["selection"]["odds_decimal"] == 1.9


def test_selection_review_reports_missing_snapshot_and_invalid_ids(tmp_path):
    import pytest
    store = SQLiteMarketStore(tmp_path / "empty.sqlite3")
    result = preview_stored_market_selection(
        store=store, provider_id="feed-a", source_event_id="event-1",
        source_market_id="market-1", source_selection_id="home", now=NOW,
    )
    assert result["status"] == "no_stored_market_snapshot"
    with pytest.raises(ValueError):
        preview_stored_market_selection(
            store=store, provider_id="", source_event_id="event-1",
            source_market_id="market-1", source_selection_id="home",
        )


def test_confirmation_rechecks_latest_snapshot_then_requires_verified_mapping(tmp_path):
    from app.services.selection_review import confirm_stored_market_selection

    store = _store_with_snapshot(tmp_path)
    class VerifiedRegistry:
        def resolve_native_leg(self, **kwargs):
            assert kwargs["provider_id"] == "feed-a"
            assert kwargs["source_event_id"] == "event-1"
            return {
                "status": "resolved",
                "mapping_status": "verified",
                "mapping_ids": {"event": "event-map", "market": "market-map", "selection": "selection-map"},
                "canonical_leg": {
                    "canonical_event_id": "canonical-event",
                    "sport": "football",
                    "canonical_market_id": "match_result",
                    "selection_key": "home",
                    "market_period": "90min",
                    "line": None,
                },
            }
    result = confirm_stored_market_selection(
        store=store, mapping_registry=VerifiedRegistry(),
        provider_id="feed-a", source_event_id="event-1",
        source_market_id="market-1", source_selection_id="home",
        source_book_id="book-1", user_confirmed=True, now=NOW,
    )
    assert result["status"] == "ready_for_destination_offer_check"
    assert result["canonical_leg"]["canonical_event_id"] == "canonical-event"
    assert result["booking_code_generation"]["destination_booking_code"] is None


def test_confirmation_never_resolves_unconfirmed_or_stale_selection(tmp_path):
    import pytest
    from app.services.selection_review import confirm_stored_market_selection

    class UnusedRegistry:
        def resolve_native_leg(self, **kwargs):
            raise AssertionError("blocked selections must not reach mapping resolution")

    fresh_dir = tmp_path / "fresh"
    stale_dir = tmp_path / "stale"
    fresh_dir.mkdir()
    stale_dir.mkdir()
    fresh = _store_with_snapshot(fresh_dir)
    pending = confirm_stored_market_selection(
        store=fresh, mapping_registry=UnusedRegistry(),
        provider_id="feed-a", source_event_id="event-1",
        source_market_id="market-1", source_selection_id="home",
        source_book_id="book-1", user_confirmed=False, now=NOW,
    )
    assert pending["status"] == "awaiting_user_confirmation"

    stale = _store_with_snapshot(stale_dir, captured="2026-11-28T16:00:00+00:00")
    blocked = confirm_stored_market_selection(
        store=stale, mapping_registry=UnusedRegistry(),
        provider_id="feed-a", source_event_id="event-1",
        source_market_id="market-1", source_selection_id="home",
        source_book_id="book-1", user_confirmed=True, now=NOW,
    )
    assert blocked["status"] == "blocked_latest_snapshot_recheck"
    assert blocked["canonical_leg"] is None

    with pytest.raises(ValueError):
        confirm_stored_market_selection(
            store=fresh, mapping_registry=UnusedRegistry(),
            provider_id="feed-a", source_event_id="event-1",
            source_market_id="market-1", source_selection_id="home",
            source_book_id="", user_confirmed=True, now=NOW,
        )


def test_preview_rejects_future_or_malformed_snapshot_timestamps(tmp_path):
    from app.providers.base import ProviderEvent, ProviderMarket, ProviderSelection
    from app.services.market_inventory import EventMarketSnapshot
    from app.services.sqlite_store import SQLiteMarketStore
    from app.services.selection_review import preview_stored_market_selection

    for suffix, captured in [
        ("future", "2026-11-28T18:01:00+00:00"),
        ("malformed", "not-a-timestamp"),
    ]:
        store = SQLiteMarketStore(tmp_path / f"{suffix}.sqlite3")
        scan_id = f"scan-{suffix}"
        store.start_scan(scan_id, "feed-a", "2026-11-28", "prematch", "2026-11-28T18:00:00+00:00")
        store.record_event(ProviderEvent(
            "feed-a", "event-1", "football", "League", "Arsenal v Chelsea",
            "2026-11-28T20:00:00Z", "scheduled",
        ), "2026-11-28T18:00:00+00:00")
        market = ProviderMarket(
            provider="feed-a", source_event_id="event-1", source_market_id="market-1",
            name="Match Result", period="90min", line=None, status="active",
            selections=[ProviderSelection("home", "Arsenal", 1.8)],
            source_book_id="book-1", source_book_name="Example Book",
        )
        try:
            captured_dt = datetime.fromisoformat(captured)
        except ValueError:
            captured_dt = NOW
        store.record_snapshot(EventMarketSnapshot(
            "feed-a", "event-1", captured_dt, (market,),
        ), scan_id)
        if suffix == "malformed":
            # The DB accepts source timestamps as text; replace the stored value with malformed evidence.
            with store._connection() as connection:
                connection.execute(
                    "UPDATE market_snapshots SET captured_at = ? WHERE scan_id = ?",
                    (captured, scan_id),
                )
        _finish_quality_scan(store, scan_id, "feed-a", "event-1",
                             "2026-11-28T20:00:00Z", [market], "2026-11-28T18:00:00+00:00")
        preview = preview_stored_market_selection(
            store=store, provider_id="feed-a", source_event_id="event-1",
            source_market_id="market-1", source_selection_id="home",
            source_book_id="book-1", now=NOW,
        )
        assert preview["status"] == "selection_found_with_restrictions"
        assert preview["selection"]["selectable_for_next_step"] is False
        assert preview["selection"]["snapshot_freshness"] in {"future_timestamp", "unknown"}



def test_multi_leg_confirmation_returns_all_canonical_legs_or_none(tmp_path):
    from app.services.selection_review import confirm_stored_market_selections

    store = _store_with_snapshot(tmp_path)
    class VerifiedRegistry:
        def resolve_native_leg(self, **kwargs):
            selection_key = "draw" if kwargs.get("selection_name") == "Draw" else "home"
            return {
                "status": "resolved",
                "mapping_status": "verified",
                "mapping_ids": {"event": "event-map", "market": "market-map", "selection": selection_key},
                "canonical_leg": {
                    "canonical_event_id": "canonical-event",
                    "sport": "football",
                    "canonical_market_id": "match_result",
                    "selection_key": selection_key,
                    "market_period": "90min",
                    "line": None,
                },
            }
    selections = [
        {
            "provider_id": "feed-a", "source_event_id": "event-1",
            "source_book_id": "book-1", "source_market_id": "market-1",
            "source_selection_id": selection_id, "user_confirmed": True,
        }
        for selection_id in ("home", "draw")
    ]
    result = confirm_stored_market_selections(
        store=store, mapping_registry=VerifiedRegistry(), selections=selections, now=NOW,
    )
    assert result["status"] == "ready_for_destination_offer_check"
    assert len(result["canonical_legs"]) == 2
    assert [leg["selection_key"] for leg in result["canonical_legs"]] == ["home", "draw"]


def test_multi_leg_confirmation_blocks_entire_slip_when_one_selection_is_missing(tmp_path):
    from app.services.selection_review import confirm_stored_market_selections

    store = _store_with_snapshot(tmp_path)
    class UnusedRegistry:
        def resolve_native_leg(self, **kwargs):
            raise AssertionError("mapping resolution must not start for a partially reviewable slip")
    selections = [
        {
            "provider_id": "feed-a", "source_event_id": "event-1",
            "source_book_id": "book-1", "source_market_id": "market-1",
            "source_selection_id": selection_id, "user_confirmed": True,
        }
        for selection_id in ("home", "missing")
    ]
    result = confirm_stored_market_selections(
        store=store, mapping_registry=UnusedRegistry(), selections=selections, now=NOW,
    )
    assert result["status"] == "blocked_selection_review"
    assert result["canonical_legs"] is None
    assert result["legs"][0]["preview"]["status"] == "selection_review_ready"
    assert result["legs"][1]["preview"]["status"] == "selection_not_found"


def test_multi_leg_confirmation_waits_until_every_leg_is_confirmed(tmp_path):
    from app.services.selection_review import confirm_stored_market_selections

    store = _store_with_snapshot(tmp_path)
    class UnusedRegistry:
        def resolve_native_leg(self, **kwargs):
            raise AssertionError("unconfirmed slips must not reach mapping resolution")
    result = confirm_stored_market_selections(
        store=store, mapping_registry=UnusedRegistry(),
        selections=[{
            "provider_id": "feed-a", "source_event_id": "event-1",
            "source_book_id": "book-1", "source_market_id": "market-1",
            "source_selection_id": "home", "user_confirmed": False,
        }], now=NOW,
    )
    assert result["status"] == "awaiting_user_confirmation"
    assert result["canonical_legs"] is None



def test_selection_review_fails_closed_when_quality_audit_is_missing(tmp_path):
    store = _store_with_snapshot(tmp_path)
    with store._connection() as connection:
        connection.execute("UPDATE scan_runs SET report_json = ? WHERE scan_id LIKE 'scan-active-%'", ("{}",))
    result = preview_stored_market_selection(
        store=store, provider_id="feed-a", source_event_id="event-1",
        source_market_id="market-1", source_selection_id="home",
        source_book_id="book-1", now=NOW,
    )
    assert result["status"] == "blocked_market_data_quality"
    assert result["selection"] is None
    assert result["quality_audit"]["safe_for_downstream_processing"] is False


def test_selection_review_blocks_snapshot_with_quality_warnings(tmp_path):
    store = _store_with_snapshot(tmp_path)
    with store._connection() as connection:
        row = connection.execute(
            "SELECT report_json FROM scan_runs WHERE scan_id LIKE 'scan-active-%'"
        ).fetchone()
        import json
        report = json.loads(row["report_json"])
        report["data_quality_audits"][0]["status"] = "review"
        report["data_quality_audits"][0]["safe_for_downstream_processing"] = False
        connection.execute(
            "UPDATE scan_runs SET report_json = ? WHERE scan_id LIKE 'scan-active-%'",
            (json.dumps(report),),
        )
    result = preview_stored_market_selection(
        store=store, provider_id="feed-a", source_event_id="event-1",
        source_market_id="market-1", source_selection_id="home",
        source_book_id="book-1", now=NOW,
    )
    assert result["status"] == "blocked_market_data_quality"
