import pytest

from app.services.market_data_quality import audit_market_batch


def valid_event():
    return {
        "source_event_id": "event-1",
        "sport": "football",
        "name": "Home v Away",
        "start_time": "2026-12-01T18:00:00Z",
    }


def valid_markets():
    return [{
        "source_market_id": "market-1",
        "name": "Match winner",
        "selections": [
            {"source_selection_id": "home", "name": "Home", "odds_decimal": 2.1},
            {"source_selection_id": "away", "name": "Away", "odds_decimal": 3.2},
        ],
    }]


def test_clean_batch_passes_structural_audit():
    result = audit_market_batch(
        provider_id="provider-a", event=valid_event(), markets=valid_markets()
    )
    assert result["status"] == "pass"
    assert result["safe_for_downstream_processing"] is True
    assert result["finding_counts"] == {"error": 0, "warning": 0}


def test_missing_source_ids_are_warnings_not_silently_invented():
    event = valid_event()
    event["source_event_id"] = None
    market = valid_markets()
    market[0]["source_market_id"] = None
    market[0]["selections"][0]["source_selection_id"] = None
    result = audit_market_batch(provider_id="p", event=event, markets=market)
    assert result["status"] == "fail"
    assert "event_id_missing" in {f["code"] for f in result["findings"]}
    assert "market_id_missing" in {f["code"] for f in result["findings"]}
    assert "selection_id_missing" in {f["code"] for f in result["findings"]}


@pytest.mark.parametrize("odds", [True, 1.0, 0.9, float("nan"), float("inf"), "2.0"])
def test_invalid_odds_are_rejected(odds):
    market = valid_markets()
    market[0]["selections"][0]["odds_decimal"] = odds
    result = audit_market_batch(provider_id="p", event=valid_event(), markets=market)
    assert result["status"] == "fail"
    assert "odds_invalid" in {f["code"] for f in result["findings"]}


def test_duplicate_selection_ids_within_one_market_are_flagged():
    markets = valid_markets()
    markets[0]["selections"].append({
        "source_selection_id": "home", "name": "Duplicate Home", "odds_decimal": 2.2,
    })
    result = audit_market_batch(provider_id="p", event=valid_event(), markets=markets)
    codes = {f["code"] for f in result["findings"]}
    assert "duplicate_market_id" not in codes
    assert "duplicate_selection_id" in codes


def test_missing_source_price_and_empty_market_require_review():
    markets = valid_markets()
    markets[0]["selections"][0]["odds_decimal"] = None
    markets.append({
        "source_market_id": "market-empty",
        "name": "Corners",
        "selections": [],
    })
    result = audit_market_batch(provider_id="p", event=valid_event(), markets=markets)
    assert result["status"] == "review"
    assert result["safe_for_downstream_processing"] is False
    codes = {f["code"] for f in result["findings"]}
    assert {"odds_missing", "selections_empty"} <= codes


def test_naive_event_time_is_an_error():
    event = valid_event()
    event["start_time"] = "2026-12-01T18:00:00"
    result = audit_market_batch(provider_id="p", event=event, markets=valid_markets())
    assert "event_start_invalid" in {f["code"] for f in result["findings"]}


def test_invalid_request_shapes_are_rejected():
    with pytest.raises(ValueError):
        audit_market_batch(provider_id="", event=valid_event(), markets=valid_markets())
    with pytest.raises(ValueError):
        audit_market_batch(provider_id="p", event=[], markets=valid_markets())
    with pytest.raises(ValueError):
        audit_market_batch(provider_id="p", event=valid_event(), markets={})



def test_same_market_id_across_bookmakers_is_not_a_false_duplicate():
    markets = valid_markets()
    second_book_observation = {
        **valid_markets()[0],
        "source_book_id": "other-book",
        "selections": [
            {"source_selection_id": "home", "name": "Home", "odds_decimal": 2.0},
            {"source_selection_id": "away", "name": "Away", "odds_decimal": 3.0},
        ],
    }
    markets.append(second_book_observation)
    result = audit_market_batch(provider_id="p", event=valid_event(), markets=markets)
    assert result["status"] == "pass"
    assert result["finding_counts"] == {"error": 0, "warning": 0}



def test_stored_snapshot_quality_requires_originating_scan_and_event_audit():
    from app.services.market_data_quality import stored_snapshot_quality

    snapshot = {"scan_id": "scan-1"}
    class Store:
        def scan_history(self, limit=500):
            return [{
                "scan_id": "scan-1",
                "report": {
                    "data_quality_audits": [{
                        "source_event_id": "event-1",
                        "status": "pass",
                        "safe_for_downstream_processing": True,
                        "finding_counts": {"error": 0, "warning": 0},
                        "findings": [],
                    }]
                },
            }]
    result = stored_snapshot_quality(Store(), snapshot, "event-1")
    assert result["safe_for_downstream_processing"] is True
    assert result["status"] == "pass"
    assert stored_snapshot_quality(Store(), snapshot, "other-event")["status"] == "event_audit_not_found"


def test_stored_snapshot_quality_fails_closed_without_scan_or_audit():
    from app.services.market_data_quality import stored_snapshot_quality

    class Store:
        def scan_history(self, limit=500):
            return []
    result = stored_snapshot_quality(Store(), {"scan_id": "missing"}, "event-1")
    assert result["safe_for_downstream_processing"] is False
    assert result["status"] == "originating_scan_not_found"
    assert stored_snapshot_quality(Store(), {}, "event-1")["status"] == "missing_audit"



def test_stored_snapshot_quality_prefers_exact_scan_lookup():
    from app.services.market_data_quality import stored_snapshot_quality

    class Store:
        def scan_by_id(self, scan_id):
            assert scan_id == "older-scan"
            return {
                "scan_id": scan_id,
                "report": {
                    "data_quality_audits": [{
                        "source_event_id": "event-1",
                        "status": "pass",
                        "safe_for_downstream_processing": True,
                        "finding_counts": {"error": 0, "warning": 0},
                        "findings": [],
                    }]
                },
            }

        def scan_history(self, limit=500):
            raise AssertionError("exact lookup should avoid bounded history")

    result = stored_snapshot_quality(Store(), {"scan_id": "older-scan"}, "event-1")
    assert result["status"] == "pass"
    assert result["safe_for_downstream_processing"] is True


@pytest.mark.parametrize(
    ("target", "field", "value", "finding"),
    [
        ("event", "source_event_id", ["event-1"], "event_id_invalid"),
        ("event", "sport", 42, "sport_invalid"),
        ("event", "name", True, "event_name_invalid"),
        ("market", "source_market_id", {"id": "m1"}, "market_id_invalid"),
        ("market", "name", ["Match winner"], "market_name_invalid"),
        ("selection", "source_selection_id", 7, "selection_id_invalid"),
        ("selection", "name", False, "selection_name_invalid"),
    ],
)
def test_identity_and_label_fields_reject_non_string_values(target, field, value, finding):
    event = valid_event()
    markets = valid_markets()
    if target == "event":
        event[field] = value
    elif target == "market":
        markets[0][field] = value
    else:
        markets[0]["selections"][0][field] = value

    result = audit_market_batch(provider_id="p", event=event, markets=markets)
    assert result["status"] == "fail"
    assert result["safe_for_downstream_processing"] is False
    assert finding in {item["code"] for item in result["findings"]}
