import asyncio
from urllib.parse import parse_qs

import httpx
import pytest

from app.providers.oddsrelay import OddsRelayClient, OddsRelayRawProvider


def _envelope(data, next_cursor=None):
    return {"meta": {"next_cursor": next_cursor}, "data": data}


def test_oddsrelay_discovers_catalogue_and_preserves_all_bookmaker_market_rows():
    requests = []

    event = {
        "id": "or_evt_match_1",
        "sport_key": "soccer_nigeria_premier",
        "sport_title": "Nigeria Premier League",
        "competition_key": "soccer_nigeria_premier",
        "previous_ids": [],
        "commence_time": "2026-11-29T15:00:00Z",
        "home_team": "Kano Pillars",
        "away_team": "Enyimba",
        "bookmakers": [
            {
                "key": "sportybet",
                "title": "SportyBet",
                "region": "ng",
                "last_update": "2026-11-29T14:59:30Z",
                "markets": [
                    {
                        "key": "h2h",
                        "last_update": "2026-11-29T14:59:30Z",
                        "outcomes": [
                            {"name": "Kano Pillars", "price": 1.85, "side": "home"},
                            {"name": "Enyimba", "price": 4.1, "side": "away"},
                            {"name": "Draw", "price": 3.2, "side": "draw"},
                        ],
                    },
                    {
                        "key": "handicap",
                        "last_update": "2026-11-29T14:58:00Z",
                        "outcomes": [
                            {"name": "Home -1.5", "price": 2.1, "side": "home", "point": -1.5},
                            {"name": "Away +1.5", "price": 1.7, "side": "away", "point": 1.5},
                        ],
                    },
                ],
            },
            {
                "key": "betway",
                "title": "Betway",
                "region": "ng",
                "last_update": "2026-11-29T14:59:00Z",
                "markets": [
                    {
                        "key": "h2h",
                        "last_update": "2026-11-29T14:59:00Z",
                        "outcomes": [
                            {"name": "Kano Pillars", "price": 1.9, "side": "home"},
                            {"name": "Enyimba", "price": 4.0, "side": "away"},
                            {"name": "Draw", "price": 3.15, "side": "draw"},
                        ],
                    }
                ],
            },
        ],
    }

    def handler(request):
        requests.append(request)
        assert request.headers["authorization"] == "Bearer oddsrelay-test-key"
        assert "oddsrelay-test-key" not in str(request.url)
        params = parse_qs(request.url.query.decode())
        if request.url.path == "/v2/bookmakers":
            assert params["region"] == ["ng"]
            return httpx.Response(200, json=_envelope([
                {"key": "sportybet", "name": "SportyBet", "regions": ["ng"], "is_exchange": False},
                {"key": "betway", "name": "Betway", "regions": ["ng"], "is_exchange": False},
            ]), request=request)
        if request.url.path == "/v2/sports":
            assert params["region"] == ["ng"]
            if params.get("cursor") == ["catalogue-next"]:
                return httpx.Response(200, json=_envelope([
                    {"key": "soccer_nigeria_premier", "group": "Soccer",
                     "title": "Nigeria Premier League", "regions": ["ng"], "markets": []},
                ]), request=request)
            return httpx.Response(200, json=_envelope([
                {"key": "soccer_africa", "group": "Soccer",
                 "title": "African Football", "regions": ["ng"], "markets": []},
            ], "catalogue-next"), request=request)
        if request.url.path == "/v2/coverage":
            assert params["region"] == ["ng"]
            return httpx.Response(200, json={"regions": [{"code": "ng"}]}, request=request)
        if request.url.path == "/v2/odds/raw":
            assert params["region"] == ["ng"]
            assert params["sports"] == ["soccer_nigeria_premier"]
            assert params["commenceTimeFrom"] == ["2026-11-29T00:00:00Z"]
            assert params["commenceTimeTo"] == ["2026-11-29T23:59:59Z"]
            assert params["inPlay"] == ["include"]
            assert request.headers["accept-encoding"] == "gzip"
            if params.get("cursor") == ["raw-next"]:
                return httpx.Response(200, json=_envelope([]), request=request)
            return httpx.Response(200, json=_envelope([event], "raw-next"), request=request)
        raise AssertionError(f"unexpected URL: {request.url}")

    async def run():
        transport = httpx.MockTransport(handler)
        client = OddsRelayClient(
            api_key="oddsrelay-test-key",
            base_url="https://api.oddsrelay.test",
            transport=transport,
        )
        provider = OddsRelayRawProvider(client=client, region="ng")
        try:
            books = await provider.list_books()
            sports = await provider.list_sports()
            competitions = await provider.list_competitions("Soccer")
            events = await provider.list_events("soccer_nigeria_premier", "2026-11-29")
            markets = await provider.get_event_markets(events[0], "raw")
            return books, sports, competitions, events, markets
        finally:
            await provider.close()

    books, sports, competitions, events, markets = asyncio.run(run())

    assert [item["id"] for item in books] == ["sportybet", "betway"]
    assert [item["name"] for item in books] == ["SportyBet", "Betway"]
    assert sports == [{"id": "Soccer", "name": "Soccer", "source": "oddsrelay"}]
    assert [item["id"] for item in competitions] == [
        "soccer_africa", "soccer_nigeria_premier"
    ]
    assert len(events) == 1
    assert events[0].name == "Kano Pillars v Enyimba"
    assert events[0].source_event_id == "or_evt_match_1"
    assert len(markets) == 3  # two markets at SportyBet, one at Betway
    assert {item.source_book_id for item in markets} == {"sportybet", "betway"}
    home_market = next(
        item for item in markets
        if item.source_book_id == "sportybet" and item.source_market_id == "h2h"
    )
    assert [selection.odds_decimal for selection in home_market.selections] == [
        1.85, 4.1, 3.2
    ]
    handicap = next(item for item in markets if item.source_market_id == "handicap")
    assert handicap.line is None  # opposing signed handicap points stay per-selection
    assert [selection.raw["point"] for selection in handicap.selections] == [-1.5, 1.5]
    assert handicap.raw["market"]["key"] == "handicap"
    assert len([item for item in requests if item.url.path == "/v2/odds/raw"]) == 2


def test_oddsrelay_quotes_are_free_and_do_not_fetch_raw_data():
    calls = []

    def handler(request):
        calls.append(request)
        assert request.url.path == "/v2/odds/raw"
        params = parse_qs(request.url.query.decode())
        assert params["quote"] == ["true"]
        assert params["cursor"] == ["resume-page-2"]
        return httpx.Response(
            200, json={"cost": 37, "remaining": 50000, "rate_card": "test"},
            request=request,
        )

    async def run():
        client = OddsRelayClient(
            api_key="test-key",
            base_url="https://api.oddsrelay.test",
            transport=httpx.MockTransport(handler),
        )
        provider = OddsRelayRawProvider(client=client, region="ng")
        try:
            return await provider.quote_raw(
                "soccer_nigeria_premier", "2026-11-29", cursor="resume-page-2"
            )
        finally:
            await provider.close()

    quote = asyncio.run(run())
    assert quote["cost"] == 37
    assert len(calls) == 1


def test_oddsrelay_raw_cursor_cycle_is_rejected():
    def handler(request):
        return httpx.Response(
            200,
            json=_envelope([{"id": "one"}], "same-cursor"),
            request=request,
        )

    async def run():
        client = OddsRelayClient(
            api_key="test-key",
            base_url="https://api.oddsrelay.test",
            transport=httpx.MockTransport(handler),
        )
        try:
            with pytest.raises(RuntimeError, match="repeated cursor"):
                await client.list_pages("v2/odds/raw", {"region": "ng"}, max_pages=5)
        finally:
            await client.close()

    asyncio.run(run())


def test_oddsrelay_requires_server_key_and_rejects_unsafe_paths(monkeypatch):
    monkeypatch.delenv("ODDSRELAY_API_KEY", raising=False)
    with pytest.raises(RuntimeError, match="ODDSRELAY_API_KEY"):
        OddsRelayClient()

    client = OddsRelayClient(
        api_key="test-key",
        base_url="https://api.oddsrelay.test",
        transport=httpx.MockTransport(lambda request: httpx.Response(200, json={})),
    )
    try:
        with pytest.raises(ValueError, match="relative"):
            asyncio.run(client.get_json("https://attacker.test/feed"))
    finally:
        asyncio.run(client.close())


def test_oddsrelay_provider_rejects_invalid_date_or_page_configuration():
    with pytest.raises(ValueError, match="page_size"):
        OddsRelayRawProvider(
            client=object(), region="ng", page_size=251
        )



def test_oddsrelay_raw_page_cap_returns_data_and_explicit_resume_cursor():
    event = {
        "id": "or_evt_page_1",
        "sport_key": "soccer_nigeria_premier",
        "sport_title": "Nigeria Premier League",
        "competition_key": "soccer_nigeria_premier",
        "previous_ids": [],
        "commence_time": "2026-11-29T12:00:00Z",
        "home_team": "Team A",
        "away_team": "Team B",
        "bookmakers": [],
    }

    def handler(request):
        params = parse_qs(request.url.query.decode())
        if request.url.path == "/v2/odds/raw":
            if "cursor" in params:
                assert params["cursor"] == ["next-page"]
                next_event = {**event, "id": "or_evt_page_2"}
                return httpx.Response(
                    200, json=_envelope([next_event]), request=request
                )
            return httpx.Response(
                200, json=_envelope([event], "next-page"), request=request
            )
        raise AssertionError(f"unexpected URL: {request.url}")

    async def run():
        client = OddsRelayClient(
            api_key="test-key",
            base_url="https://api.oddsrelay.test",
            transport=httpx.MockTransport(handler),
        )
        provider = OddsRelayRawProvider(
            client=client, region="ng", max_pages=1
        )
        try:
            events = await provider.list_events(
                "soccer_nigeria_premier", "2026-11-29"
            )
            assert len(events) == 1
            assert provider.last_raw_pagination_complete is False
            assert provider.last_raw_next_cursor == "next-page"
            # The next invocation can quote and collect exactly this page.
            resumed = OddsRelayRawProvider(
                client=client, region="ng", max_pages=1,
                page_cursor=provider.last_raw_next_cursor
            )
            resumed_events = await resumed.list_events(
                "soccer_nigeria_premier", "2026-11-29"
            )
            assert [item.source_event_id for item in resumed_events] == ["or_evt_page_2"]
            assert resumed.last_raw_pagination_complete is True
        finally:
            await client.close()

    asyncio.run(run())


def test_oddsrelay_coverage_lookup_is_region_specific():
    seen = []

    def handler(request):
        seen.append(request)
        params = parse_qs(request.url.query.decode())
        assert params["region"] == ["ng"]
        return httpx.Response(
            200, json={"region": "ng", "bookmakers": []}, request=request
        )

    async def run():
        client = OddsRelayClient(
            api_key="test-key",
            base_url="https://api.oddsrelay.test",
            transport=httpx.MockTransport(handler),
        )
        provider = OddsRelayRawProvider(client=client, region="ng")
        try:
            body = await provider.get_coverage()
            assert body["region"] == "ng"
        finally:
            await provider.close()

    asyncio.run(run())
