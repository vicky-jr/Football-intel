from app.api.features import audit_provider_market_batch


def test_market_batch_quality_endpoint_returns_audit():
    result = audit_provider_market_batch({
        "provider_id": "test-provider",
        "event": {
            "source_event_id": "event-1",
            "sport": "football",
            "name": "Home v Away",
            "start_time": "2026-12-01T18:00:00Z",
        },
        "markets": [{
            "source_market_id": "market-1",
            "name": "Match winner",
            "selections": [
                {"source_selection_id": "home", "name": "Home", "odds_decimal": 2.0},
                {"source_selection_id": "away", "name": "Away", "odds_decimal": 3.0},
            ],
        }],
    })
    assert result["status"] == "pass"
    assert result["provider_id"] == "test-provider"


def test_market_batch_quality_endpoint_rejects_oversized_batch():
    try:
        audit_provider_market_batch({
            "provider_id": "p",
            "event": {"source_event_id": "e"},
            "markets": [{}] * 501,
        })
    except Exception as exc:
        assert getattr(exc, "status_code", None) == 422
    else:
        raise AssertionError("expected HTTP 422")
