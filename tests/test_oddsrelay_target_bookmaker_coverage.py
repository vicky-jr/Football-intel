from scripts.check_oddsrelay_access import _raw_coverage_summary


def test_raw_coverage_reports_sportybet_and_bet9ja_when_present():
    summary = _raw_coverage_summary({
        "products": {
            "raw": {
                "bookmakers": [
                    {"key": "sportybet_ng", "title": "SportyBet", "sports": {}},
                    {"key": "bet9ja", "title": "Bet9ja", "sports": {}},
                ]
            }
        }
    })

    presence = summary["requested_bookmaker_presence"]
    assert presence["sportybet"]["status"] == "observed_in_key_scope"
    assert presence["sportybet"]["matches"][0]["source_book_id"] == "sportybet_ng"
    assert presence["bet9ja"]["status"] == "observed_in_key_scope"
    assert presence["bet9ja"]["matches"][0]["source_book_name"] == "Bet9ja"


def test_raw_coverage_does_not_claim_unobserved_bookmakers_are_unsupported():
    summary = _raw_coverage_summary({
        "products": {"raw": {"bookmakers": [
            {"key": "footballcom_ng", "title": "Football.com NG", "sports": {}}
        ]}}
    })

    presence = summary["requested_bookmaker_presence"]
    assert presence["sportybet"]["status"] == "not_observed_in_key_scope"
    assert "does not prove" in presence["sportybet"]["interpretation"]
    assert presence["bet9ja"]["status"] == "not_observed_in_key_scope"


def test_raw_coverage_handles_missing_raw_product():
    summary = _raw_coverage_summary({"products": {}})
    assert summary["raw_product_present"] is False
    assert "requested_bookmaker_presence" not in summary
