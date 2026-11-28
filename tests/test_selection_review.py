from datetime import datetime, timezone

from app.providers.base import ProviderEvent, ProviderMarket, ProviderSelection
from app.services.fixture_discovery import search_stored_fixture_candidates
from app.services.market_inventory import EventMarketSnapshot
from app.services.sqlite_store import SQLiteMarketStore
from app.services.selection_review import preview_stored_market_selection


NOW = datetime(2026, 11, 28, 18, 0, tzinfo=timezone.utc)


def _store_with_snapshot(tmp_path, *, market_status="active", captured="2026-11-28T17:55:00+00:00"):
    store = SQLiteMarketStore(tmp_path / "review.sqlite3")
    store.start_scan(f"scan-{market_status}-{captured}", "feed-a", "2026-11-28", "prematch", captured)
    event = ProviderEvent("feed-a", "event-1", "football", "Premier League",
                          "Arsenal v Chelsea", "2026-11-28T20:00:00Z", "scheduled")
    store.record_event(event, captured)
    market = ProviderMarket(
        provider="feed-a", source_event_id="event-1", source_market_id="market-1",
        name="Match Result", period="90min", line=None, status=market_status,
        selections=[ProviderSelection("home", "Arsenal", 1.8)],
        source_book_id="book-1", source_book_name="Example Book",
    )
    store.record_snapshot(EventMarketSnapshot(
        "feed-a", "event-1",
        datetime.fromisoformat(captured.replace("Z", "+00:00")), (market,),
    ), f"scan-{market_status}-{captured}")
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
