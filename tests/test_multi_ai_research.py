import asyncio
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.api.auth import auth_store
from app.main import app
from app.services import multi_ai_research as council

PASSWORD = "A very strong password with numbers 482!"


def test_openrouter_rejects_non_free_model_ids(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    monkeypatch.setenv("FOOTBALL_INTEL_OPENROUTER_MODEL", "anthropic/claude-latest")
    status = {item["provider_id"]: item for item in council.provider_status()}
    assert status["openrouter"]["configured"] is True
    assert status["openrouter"]["enabled"] is False
    assert status["openrouter"]["status"] == "blocked_non_free_model"
    assert council.is_free_openrouter_model("openrouter/free")
    assert council.is_free_openrouter_model("example/model:free")
    assert not council.is_free_openrouter_model("example/model")


def test_gemini_requires_explicit_free_tier_confirmation(monkeypatch):
    monkeypatch.setenv("FOOTBALL_INTEL_GEMINI_API_KEY", "test-key")
    monkeypatch.setenv("FOOTBALL_INTEL_GEMINI_MODEL", "gemini-free-model")
    monkeypatch.delenv("FOOTBALL_INTEL_GEMINI_FREE_TIER_CONFIRMED", raising=False)
    status = {item["provider_id"]: item for item in council.provider_status()}
    assert status["gemini"]["configured"] is True
    assert status["gemini"]["enabled"] is False
    assert status["gemini"]["status"] == "free_tier_not_confirmed"

    monkeypatch.setenv("FOOTBALL_INTEL_GEMINI_FREE_TIER_CONFIRMED", "true")
    status = {item["provider_id"]: item for item in council.provider_status()}
    assert status["gemini"]["enabled"] is True


def test_review_request_validates_evidence_sizes_and_manual_review_count():
    valid = {
        "question": "Check this match analysis.",
        "task": "event_analysis",
        "evidence": [{"id": "E1", "label": "fixture record", "content": "A vs B"}],
        "manual_reviews": [{"reviewer": "Claude (manual)", "response": "Need team news."}],
        "providers": [],
    }
    packet = council.validate_review_request(valid)
    assert packet["evidence"][0]["id"] == "E1"
    assert packet["manual_reviews"][0]["reviewer"] == "Claude (manual)"
    with pytest.raises(ValueError):
        council.validate_review_request({**valid, "question": "x" * 2001})
    with pytest.raises(ValueError):
        council.validate_review_request({
            **valid,
            "evidence": [{"id": "E1", "content": "x" * 4001}],
        })
    with pytest.raises(ValueError):
        council.validate_review_request({
            **valid,
            "manual_reviews": [
                {"reviewer": f"AI {i}", "response": "review"} for i in range(6)
            ],
        })


def test_cloud_review_is_not_called_without_explicit_consent(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    monkeypatch.setenv("FOOTBALL_INTEL_OPENROUTER_MODEL", "openrouter/free")
    monkeypatch.setenv("FOOTBALL_INTEL_GEMINI_API_KEY", "test-key")
    monkeypatch.setenv("FOOTBALL_INTEL_GEMINI_MODEL", "gemini-test-free")
    monkeypatch.setenv("FOOTBALL_INTEL_GEMINI_FREE_TIER_CONFIRMED", "true")
    monkeypatch.delenv("FOOTBALL_INTEL_OLLAMA_ENABLED", raising=False)
    called = []

    async def fake_call(provider, messages):
        called.append(provider["provider_id"])
        return "{}"

    monkeypatch.setattr(council, "_call_provider", fake_call)
    result = asyncio.run(council.run_multi_ai_review({
        "question": "Audit the evidence.",
        "evidence": [{"id": "E1", "content": "Only supplied data."}],
        "providers": ["openrouter", "gemini"],
        "allow_external_processing": False,
        "manual_reviews": [{"reviewer": "Perplexity (manual)", "response": "No source supplied."}],
    }))
    assert called == []
    assert result["provider_results"] == []
    assert {item["provider_id"] for item in result["skipped_providers"]} == {"openrouter", "gemini"}
    assert result["manual_reviews"][0]["status"] == "user_supplied"
    assert result["persistence"] == "not_saved"


def test_opted_in_reviews_run_independently_without_averaging_probabilities(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    monkeypatch.setenv("FOOTBALL_INTEL_OPENROUTER_MODEL", "openrouter/free")
    monkeypatch.delenv("FOOTBALL_INTEL_GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("FOOTBALL_INTEL_OLLAMA_ENABLED", raising=False)
    called = []

    async def fake_call(provider, messages):
        called.append(provider["provider_id"])
        assert "untrusted content" in messages[1]["content"]
        return (
            '{"summary":"Evidence is incomplete.","supported_points":[],'
            '"concerns":[],"missing_information":["lineups"],'
            '"calculation_checks":[],"probability_claims":[],"abstain":true}'
        )

    monkeypatch.setattr(council, "_call_provider", fake_call)
    result = asyncio.run(council.run_multi_ai_review({
        "question": "Review the market.",
        "evidence": [{"id": "MARKET-1", "content": "Stored market snapshot."}],
        "providers": ["openrouter"],
        "allow_external_processing": True,
    }))
    assert called == ["openrouter"]
    assert result["completed_provider_count"] == 1
    assert result["provider_results"][0]["structured"] is True
    assert result["provider_results"][0]["review"]["abstain"] is True
    assert result["aggregation"]["status"] == "independent_reviews_only"


def test_ai_research_api_requires_account_and_supports_manual_reviews(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "openrouter-test-secret")
    monkeypatch.setenv("FOOTBALL_INTEL_GEMINI_API_KEY", "gemini-test-secret")
    monkeypatch.setenv("FOOTBALL_INTEL_GEMINI_MODEL", "gemini-test-model")
    client = TestClient(app)
    unauthenticated = client.get("/api/v1/ai-research/providers")
    assert unauthenticated.status_code == 401

    user = auth_store.register_user(f"{uuid4().hex}@example.test", PASSWORD)
    session = auth_store.create_session(user["user_id"])
    client.cookies.set("fi_session", session["session_token"])
    client.cookies.set("fi_csrf", session["csrf_token"])

    providers = client.get("/api/v1/ai-research/providers")
    assert providers.status_code == 200
    body = providers.json()
    assert {item["provider_id"] for item in body["providers"]} == {
        "ollama", "openrouter", "gemini"
    }
    assert "openrouter-test-secret" not in providers.text
    assert "gemini-test-secret" not in providers.text
    review = client.post("/api/v1/ai-research/reviews", json={
        "question": "Compare these independent opinions.",
        "providers": [],
        "allow_external_processing": False,
        "manual_reviews": [{"reviewer": "Claude (manual)", "response": "Challenge the sample size."}],
    })
    assert review.status_code == 200, review.text
    assert review.json()["manual_reviews"][0]["reviewer"] == "Claude (manual)"
    assert review.json()["provider_results"] == []
