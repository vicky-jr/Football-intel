import asyncio

from scripts.check_oddsrelay_access import inspect_access


class FakeOddsRelayProvider:
    provider_id = "oddsrelay-raw-ng"
    region = "ng"
    _catalogue_by_key = {"soccer_nigeria_premier": {}, "basketball_nigeria": {}}

    def __init__(self):
        self.calls = []

    async def get_regions(self):
        self.calls.append("regions")
        return {
            "version": "v2",
            "regions": [{
                "code": "ng",
                "name": "Nigeria",
                "requestable": True,
                "bookmakers": 10,
                "coverage_model": "raw",
                "matched_coverage": False,
                "exchange_available": False,
            }],
        }

    async def get_usage(self):
        self.calls.append("usage")
        return {"plan": "trial", "tokens_used": 0, "tokens_remaining": 50000}

    async def get_coverage(self):
        self.calls.append("coverage")
        return {
            "region": "ng",
            "products": {
                "raw": {
                    "bookmakers": [
                        {
                            "key": "sportybet",
                            "name": "SportyBet",
                            "sports": {
                                "soccer": {"events": 12, "last_seen": "2026-11-29T08:00:00Z"},
                                "basketball": {"events": 2, "last_seen": "2026-11-29T08:02:00Z"},
                            },
                        },
                        {
                            "key": "betway",
                            "name": "Betway",
                            "sports": {
                                "soccer": {"events": 8, "last_seen": "2026-11-29T08:01:00Z"},
                            },
                        },
                    ],
                },
            },
        }

    async def list_books(self):
        self.calls.append("books")
        return [{"key": "sportybet"}, {"key": "betway"}]

    async def list_sports(self):
        self.calls.append("sports")
        return [{"id": "Soccer", "name": "Soccer"}, {"id": "Basketball", "name": "Basketball"}]

    async def close(self):
        self.calls.append("close")


def test_oddsrelay_access_check_distinguishes_region_catalogue_from_keyed_raw_coverage():
    provider = FakeOddsRelayProvider()
    body = asyncio.run(inspect_access("ng", provider=provider))

    assert body["authenticated"] is True
    assert body["region_in_key_scope"] is True
    assert body["region_profile"]["coverage_model"] == "raw"
    assert body["region_profile"]["matched_coverage"] is False
    assert body["regional_bookmakers_discovered"] == 2
    assert [row["source_book_name"] for row in body["regional_bookmaker_directory"]] == ["sportybet", "betway"]
    assert body["priority_bookmaker_presence"]["sportybet"]["regional_directory"] == "listed"
    assert body["priority_bookmaker_presence"]["sportybet"]["keyed_raw_coverage"] == "observed"
    assert body["priority_bookmaker_presence"]["bet9ja"]["regional_directory"] == "not_listed"
    assert body["priority_bookmaker_presence"]["bet9ja"]["keyed_raw_coverage"] == "not_observed"
    assert body["catalogue_sport_groups_discovered"] == 2
    assert body["competition_keys_discovered"] == 2

    coverage = body["key_scope_raw_coverage"]
    assert coverage["raw_product_present"] is True
    assert coverage["bookmakers_in_key_scope"] == 2
    assert coverage["sports_in_key_scope"] == ["basketball", "soccer"]
    assert coverage["venue_sport_event_observations"] == 22
    assert coverage["latest_last_seen"] == "2026-11-29T08:02:00Z"

    assert body["usage"]["tokens_used"] == 0
    assert body["paid_odds_requests_made"] is False
    assert provider.calls == ["regions", "usage", "coverage", "books", "sports", "close"]


def test_oddsrelay_access_check_reports_missing_key_region_without_claiming_access():
    provider = FakeOddsRelayProvider()
    provider.region = "za"
    provider.provider_id = "oddsrelay-raw-za"
    body = asyncio.run(inspect_access("za", provider=provider))

    assert body["region_in_key_scope"] is False
    assert body["region_profile"] is None
    assert body["key_scope_raw_coverage"]["bookmakers_in_key_scope"] == 2
