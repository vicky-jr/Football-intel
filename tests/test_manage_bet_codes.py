import json

import httpx
import pytest

from app.services.manage_bet_codes import ManageBetCodesClient, ManageBetCodesError


def response(payload, status=200):
    return httpx.Response(status, json=payload)


def test_complete_conversion_returns_destination_code_and_sanitised_metadata():
    requests = []
    def handler(request):
        requests.append(request)
        return response({
            "success": True,
            "source": {"key": "sportybet", "code": "PRIVATE-SOURCE"},
            "target": {"key": "bet9ja", "code": "3KX7Q2M"},
            "counts": {"original": 4, "converted": 4, "unmappable": 0},
            "odds": {"source": "8.1", "target": "7.9"},
            "partial": False,
            "verified": True,
            "billing": {"action": "convert", "price": 2, "credits_used": 4},
        })
    client = ManageBetCodesClient(
        "mbc_live_test_secret",
        transport=httpx.MockTransport(handler),
    )
    result = client.convert(
        source_code="PRIVATE-SOURCE", source_bookmaker="SportyBet",
        destination_bookmaker="Bet9ja", idempotency_key="test-request-001",
    )
    assert result["status"] == "external_conversion_complete"
    assert result["destination_booking_code"] == "3KX7Q2M"
    assert result["counts"] == {"original": 4, "converted": 4, "unmappable": 0}
    assert result["provider_loadback_verified"] is True
    assert result["billing"]["price"] == 2
    assert "PRIVATE-SOURCE" not in json.dumps(result)
    assert "mbc_live_test_secret" not in json.dumps(result)
    assert requests[0].url == "https://api.managebetcodes.app/v1/convert"
    assert requests[0].headers["X-API-Key"] == "mbc_live_test_secret"
    assert requests[0].headers["Idempotency-Key"] == "test-request-001"
    assert json.loads(requests[0].content) == {
        "code": "PRIVATE-SOURCE", "from": "sportybet", "to": "bet9ja"
    }


@pytest.mark.parametrize(
    ("partial", "verified", "counts", "expected"),
    [
        (True, True, {"original": 4, "converted": 3, "unmappable": 1}, "external_conversion_partial"),
        (False, False, {"original": 4, "converted": 4, "unmappable": 0}, "external_conversion_unverified"),
        (False, True, {"original": 4, "converted": 3, "unmappable": 0}, "external_conversion_partial"),
    ],
)
def test_partial_or_unverified_conversion_never_exposes_destination_code(
    partial, verified, counts, expected
):
    client = ManageBetCodesClient(
        "key",
        transport=httpx.MockTransport(lambda request: response({
            "success": True, "target": {"key": "bet9ja", "code": "MUST-NOT-RETURN"},
            "counts": counts, "partial": partial, "verified": verified,
            "billing": {"price": 2},
        })),
    )
    result = client.convert(
        source_code="SOURCE", source_bookmaker="sportybet",
        destination_bookmaker="bet9ja",
    )
    assert result["status"] == expected
    assert result["destination_booking_code"] is None
    assert "MUST-NOT-RETURN" not in json.dumps(result)


def test_provider_errors_are_sanitised_and_source_code_is_not_echoed():
    secret_code = "PRIVATE-SOURCE-CODE"
    client = ManageBetCodesClient(
        "secret-key",
        transport=httpx.MockTransport(lambda request: response({
            "error": {"code": "invalid_code", "message": secret_code}
        }, status=422)),
    )
    with pytest.raises(ManageBetCodesError) as error:
        client.convert(
            source_code=secret_code, source_bookmaker="sportybet",
            destination_bookmaker="bet9ja",
        )
    assert error.value.code == "invalid_code"
    assert secret_code not in str(error.value)
    assert "secret-key" not in str(error.value)


@pytest.mark.parametrize("kwargs", [
    {"source_code": "", "source_bookmaker": "sportybet", "destination_bookmaker": "bet9ja"},
    {"source_code": "abc", "source_bookmaker": "../other", "destination_bookmaker": "bet9ja"},
    {"source_code": "abc", "source_bookmaker": "sportybet", "destination_bookmaker": "sportybet"},
    {"source_code": "bad" + chr(10) + "code", "source_bookmaker": "sportybet", "destination_bookmaker": "bet9ja"},
])
def test_invalid_conversion_inputs_are_rejected(kwargs):
    client = ManageBetCodesClient(
        "key", transport=httpx.MockTransport(lambda request: response({}))
    )
    with pytest.raises(ValueError):
        client.convert(**kwargs)


def test_invalid_json_and_transport_failure_are_sanitised():
    client = ManageBetCodesClient(
        "key",
        transport=httpx.MockTransport(lambda request: httpx.Response(200, text="not-json")),
    )
    with pytest.raises(ManageBetCodesError) as error:
        client.convert(source_code="X", source_bookmaker="sportybet", destination_bookmaker="bet9ja")
    assert error.value.code == "invalid_provider_response"

    def failure(request):
        raise httpx.ConnectError("secret source code should not appear")
    client = ManageBetCodesClient("key", transport=httpx.MockTransport(failure))
    with pytest.raises(ManageBetCodesError) as error:
        client.convert(source_code="X", source_bookmaker="sportybet", destination_bookmaker="bet9ja")
    assert error.value.code == "provider_unavailable"
    assert "secret source code" not in str(error.value)
