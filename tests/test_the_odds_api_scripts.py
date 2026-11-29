import asyncio

from scripts.check_the_odds_api_access import inspect_access


class FakeTheOddsAPIClient:
    last_response_metadata = {
        "requests_remaining": 500,
        "requests_used": 0,
        "requests_last": 0,
        "quota_reset": None,
    }

    def __init__(self):
        self.catalogue_calls = 0
        self.odds_calls = 0
        self.closed = False

    async def list_sports(self, *, include_inactive=False):
        self.catalogue_calls += 1
        assert include_inactive is True
        return [
            {"key": "soccer_epl", "group": "Soccer", "title": "EPL"},
            {"key": "basketball_nba", "group": "Basketball", "title": "NBA"},
        ]

    async def get_odds(self, *args, **kwargs):
        self.odds_calls += 1
        raise AssertionError("access check must never call odds")

    async def close(self):
        self.closed = True


def test_access_check_uses_free_sports_catalogue_only():
    client = FakeTheOddsAPIClient()
    result = asyncio.run(inspect_access(client=client))

    assert result["authenticated"] is True
    assert result["sports_discovered"] == 2
    assert result["sport_groups"] == ["Basketball", "Soccer"]
    assert result["quota_metadata"]["requests_remaining"] == 500
    assert result["odds_requests_made"] is False
    assert result["quota_cost_of_this_check"] == 0
    assert result["nigeria_region_available"] is False
    assert client.catalogue_calls == 1
    assert client.odds_calls == 0
    assert client.closed is True


def test_collector_quotes_without_fetching_odds_and_refuses_unconfirmed_quota():
    from scripts.collect_the_odds_api import run

    class FakeProvider:
        provider_id = "the-odds-api-v4"
        regions = ("eu", "uk")
        markets = ("h2h", "spreads")
        estimated_credits_per_sport_scan = 4
        observed_books = {}
        client = type("Client", (), {
            "last_response_metadata": {"requests_remaining": 100}
        })()

        def __init__(self):
            self.sports_calls = 0
            self.closed = False

        async def list_sports(self):
            self.sports_calls += 1
            return [{"id": "soccer_epl", "name": "EPL"}]

        async def close(self):
            self.closed = True

    provider = FakeProvider()
    preview = asyncio.run(run(
        "soccer_epl", "2099-01-01", provider=provider
    ))
    assert preview["estimated_credits"] == 4
    assert preview["regions"] == ["eu", "uk"]
    assert preview["featured_markets"] == ["h2h", "spreads"]
    assert preview["odds_request_executed"] is False
    assert provider.sports_calls == 1
    assert provider.closed is True

    provider = FakeProvider()
    try:
        asyncio.run(run(
            "soccer_epl", "2099-01-01",
            execute_odds_scan=True,
            confirm_quota_use=False,
            provider=provider,
        ))
    except ValueError as exc:
        assert "confirm-quota-use" in str(exc)
    else:
        raise AssertionError("execution without explicit consent should be blocked")


def test_collector_enforces_credit_ceiling_and_unknown_quota_without_odds_call():
    from scripts.collect_the_odds_api import run

    class FakeProvider:
        provider_id = "the-odds-api-v4"
        regions = ("eu", "uk")
        markets = ("h2h", "spreads")
        estimated_credits_per_sport_scan = 4
        observed_books = {}

        def __init__(self, remaining):
            self.client = type("Client", (), {
                "last_response_metadata": {"requests_remaining": remaining}
            })()
            self.closed = False

        async def list_sports(self):
            return [{"id": "soccer_epl", "name": "EPL"}]

        async def close(self):
            self.closed = True

    low_cap = FakeProvider(100)
    try:
        asyncio.run(run(
            "soccer_epl", "2099-01-01",
            execute_odds_scan=True,
            confirm_quota_use=True,
            max_estimated_credits=3,
            provider=low_cap,
        ))
    except ValueError as exc:
        assert "exceeds the explicit per-run ceiling" in str(exc)
    else:
        raise AssertionError("credit ceiling must block an expensive scan")
    assert low_cap.closed is True

    unknown_quota = FakeProvider(None)
    try:
        asyncio.run(run(
            "soccer_epl", "2099-01-01",
            execute_odds_scan=True,
            confirm_quota_use=True,
            max_estimated_credits=4,
            provider=unknown_quota,
        ))
    except ValueError as exc:
        assert "remaining quota is unknown" in str(exc) or "x-requests-remaining" in str(exc)
    else:
        raise AssertionError("unknown remaining quota must block an odds request")
    assert unknown_quota.closed is True


def test_collector_refuses_past_date_because_free_route_has_no_historical_odds():
    from datetime import datetime, timezone
    from scripts.collect_the_odds_api import run

    yesterday = (datetime.now(timezone.utc).date()).replace(day=1)
    with __import__("pytest").raises(ValueError, match="historical"):
        asyncio.run(run("soccer_epl", "2000-01-01"))
