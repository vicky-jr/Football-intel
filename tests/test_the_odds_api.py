import asyncio
from urllib.parse import parse_qs

import httpx
import pytest

from app.providers.the_odds_api import (
    TheOddsAPIClient,
    TheOddsAPIProvider,
)


def test_the_odds_api_catalogue_and_odds_response_preserve_bookmakers_markets_and_quota():
    requests = []
    event = {
        "id": "odds-event-1",
        "sport_key": "soccer_epl",
        "sport_title": "EPL",
        "commence_time": "2026-12-01T19:00:00Z",
        "home_team": "Arsenal",
        "away_team": "Chelsea",
        "bookmakers": [
            {
                "key": "pinnacle",
                "title": "Pinnacle",
                "last_update": "2026-11-29T09:00:00Z",
                "markets": [
                    {
                        "key": "h2h",
                        "last_update": "2026-11-29T09:00:00Z",
                        "outcomes": [
                            {"name": "Arsenal", "price": 1.9, "sid": "out-home"},
                            {"name": "Chelsea", "price": 4.0, "sid": "out-away"},
                            {"name": "Draw", "price": 3.4, "sid": "out-draw"},
                        ],
                    },
                    {
                        "key": "spreads",
                        "last_update": "2026-11-29T08:59:00Z",
                        "outcomes": [
                            {"name": "Arsenal", "price": 2.05, "point": -0.5},
                            {"name": "Chelsea", "price": 1.82, "point": 0.5},
                        ],
                    },
                ],
            },
            {
                "key": "betfair_ex_eu",
                "title": "Betfair Exchange",
                "last_update": "2026-11-29T08:58:00Z",
                "markets": [
                    {
                        "key": "h2h",
                        "last_update": "2026-11-29T08:58:00Z",
                        "outcomes": [
                            {"name": "Arsenal", "price": 1.95},
                            {"name": "Chelsea", "price": 4.1},
                            {"name": "Draw", "price": 3.5},
                        ],
                    }
                ],
            },
        ],
    }

    def handler(request):
        requests.append(request)
        assert request.headers["x-api-key"] == "the-odds-test-key"
        assert "the-odds-test-key" not in str(request.url)
        params = parse_qs(request.url.query.decode())
        if request.url.path == "/v4/sports/":
            assert params["all"] == ["true"]
            return httpx.Response(
                200,
                headers={"x-requests-remaining": "497", "x-requests-used": "3", "x-requests-last": "0"},
                json=[
                    {
                        "key": "soccer_epl",
                        "group": "Soccer",
                        "title": "EPL",
                        "description": "English Premier League",
                        "active": True,
                        "has_outrights": False,
                    },
                    {
                        "key": "basketball_nba",
                        "group": "Basketball",
                        "title": "NBA",
                        "active": True,
                        "has_outrights": False,
                    },
                ],
                request=request,
            )
        if request.url.path == "/v4/sports/soccer_epl/odds/":
            assert params["regions"] == ["eu,uk"]
            assert params["markets"] == ["h2h,spreads"]
            assert params["oddsFormat"] == ["decimal"]
            assert params["dateFormat"] == ["iso"]
            assert params["commenceTimeFrom"] == ["2026-12-01T00:00:00Z"]
            assert params["commenceTimeTo"] == ["2026-12-01T23:59:59Z"]
            assert params["includeSids"] == ["true"]
            assert params["includeBetLimits"] == ["true"]
            return httpx.Response(
                200,
                headers={"x-requests-remaining": "493", "x-requests-used": "7", "x-requests-last": "4"},
                json=[event],
                request=request,
            )
        raise AssertionError(f"unexpected request {request.url}")

    async def run():
        client = TheOddsAPIClient(
            api_key="the-odds-test-key",
            transport=httpx.MockTransport(handler),
        )
        provider = TheOddsAPIProvider(
            client=client,
            regions="eu,uk",
            markets="h2h,spreads",
        )
        try:
            sports = await provider.list_sports()
            competitions = await provider.list_competitions("soccer_epl")
            events = await provider.list_events("soccer_epl", "2026-12-01")
            markets = await provider.get_event_markets(events[0], "featured:h2h,spreads;regions:eu,uk")
            result = (
                provider.estimated_credits_per_sport_scan,
                dict(provider.client.last_response_metadata),
                dict(provider.observed_books),
                sports,
                competitions,
                events,
                markets,
            )
            return result
        finally:
            await provider.close()

    estimate, quota, observed_books, sports, competitions, events, markets = asyncio.run(run())
    assert estimate == 4
    assert quota["requests_remaining"] == 493
    assert len(sports) == 2
    assert [item["id"] for item in competitions] == ["soccer_epl"]
    assert len(events) == 1
    assert events[0].name == "Arsenal v Chelsea"
    assert events[0].sport == "Soccer"
    assert events[0].competition == "EPL"
    assert events[0].status == "scheduled"
    assert events[0].raw["regions_requested"] == ["eu", "uk"]
    assert len(markets) == 3
    assert {item.source_book_id for item in markets} == {"pinnacle", "betfair_ex_eu"}
    assert observed_books["pinnacle"]["name"] == "Pinnacle"

    h2h = next(market for market in markets if market.source_market_id == "h2h"
               and market.source_book_id == "pinnacle")
    assert [item.odds_decimal for item in h2h.selections] == [1.9, 4.0, 3.4]
    assert h2h.selections[0].source_selection_id == "out-home"

    spreads = next(market for market in markets if market.source_market_id == "spreads")
    assert spreads.line is None
    assert [item.raw["point"] for item in spreads.selections] == [-0.5, 0.5]
    assert spreads.raw["market"]["key"] == "spreads"
    assert len(requests) == 2
    assert requests[0].url.path == "/v4/sports/"
    assert requests[1].url.path == "/v4/sports/soccer_epl/odds/"


def test_the_odds_api_catalogue_is_free_and_does_not_include_odds_requests():
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(
            200,
            headers={"x-requests-remaining": "500", "x-requests-used": "0", "x-requests-last": "0"},
            json=[{"key": "basketball_nba", "group": "Basketball", "title": "NBA"}],
            request=request,
        )

    async def run():
        client = TheOddsAPIClient(
            api_key="test-key",
            transport=httpx.MockTransport(handler),
        )
        try:
            rows = await client.list_sports()
            return rows, dict(client.last_response_metadata)
        finally:
            await client.close()

    rows, metadata = asyncio.run(run())
    assert rows[0]["key"] == "basketball_nba"
    assert metadata["requests_remaining"] == 500
    assert metadata["requests_last"] == 0
    assert len(calls) == 1
    assert calls[0].url.path == "/v4/sports"


def test_the_odds_api_rejects_missing_keys_unsafe_sport_keys_and_invalid_scope(monkeypatch):
    monkeypatch.delenv("THE_ODDS_API_KEY", raising=False)
    with pytest.raises(RuntimeError, match="THE_ODDS_API_KEY"):
        TheOddsAPIClient()

    for unsafe_base in (
        "http://api.the-odds-api.com",
        "https://attacker.example",
        "https://api.the-odds-api.com:8443",
        "https://user:password@api.the-odds-api.com",
        "https://api.the-odds-api.com/alternate-root",
    ):
        with pytest.raises(ValueError, match="official api.the-odds-api.com host"):
            TheOddsAPIClient(api_key="must-not-be-sent", base_url=unsafe_base)

    client = TheOddsAPIClient(
        api_key="test-key",
        transport=httpx.MockTransport(lambda request: httpx.Response(200, json=[])),
    )
    try:
        with pytest.raises(ValueError, match="sport key"):
            asyncio.run(client.get_odds(
                "../admin", regions=("eu",), markets=("h2h",),
                commence_from="2026-12-01T00:00:00Z",
                commence_to="2026-12-01T23:59:59Z",
            ))
    finally:
        asyncio.run(client.close())

    with pytest.raises(ValueError, match="unsupported bookmaker region"):
        TheOddsAPIProvider(client=object(), regions="ng", markets="h2h")
    with pytest.raises(ValueError, match="unsupported featured market"):
        TheOddsAPIProvider(client=object(), regions="eu", markets="player_points")


def test_the_odds_api_validates_sports_schema_and_dates():
    def handler(request):
        return httpx.Response(200, json={"not": "an array"}, request=request)

    async def run():
        client = TheOddsAPIClient(
            api_key="test-key",
            transport=httpx.MockTransport(handler),
        )
        try:
            with pytest.raises(ValueError, match="sports response"):
                await client.list_sports()
        finally:
            await client.close()

    asyncio.run(run())

    with pytest.raises(ValueError, match="YYYY-MM-DD"):
        asyncio.run(TheOddsAPIProvider(client=object()).list_events("soccer_epl", "not-a-date"))


def test_the_odds_api_current_odds_marks_past_commencement_as_in_play_not_completed():
    def handler(request):
        if request.url.path == "/v4/sports/":
            return httpx.Response(200, json=[
                {"key": "soccer_epl", "group": "Soccer", "title": "EPL"}
            ], request=request)
        if request.url.path == "/v4/sports/soccer_epl/odds/":
            return httpx.Response(200, json=[{
                "id": "live-event",
                "sport_key": "soccer_epl",
                "sport_title": "EPL",
                "commence_time": "2026-11-28T12:00:00Z",
                "home_team": "Team A",
                "away_team": "Team B",
                "bookmakers": [],
            }], request=request)
        raise AssertionError(f"unexpected request: {request.url}")

    async def run():
        client = TheOddsAPIClient(
            api_key="test-key",
            transport=httpx.MockTransport(handler),
        )
        provider = TheOddsAPIProvider(client=client)
        try:
            events = await provider.list_events("soccer_epl", "2026-11-28")
            return events
        finally:
            await provider.close()

    events = asyncio.run(run())
    assert len(events) == 1
    assert events[0].status == "in_play"
    assert events[0].status != "completed"
