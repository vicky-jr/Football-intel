"""Account-scoped API for the opt-in free-tier AI research council."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request

from app.services.multi_ai_research import (
    provider_status,
    run_multi_ai_review,
    validate_review_request,
)

router = APIRouter(prefix="/api/v1/ai-research", tags=["AI research council"])


def _authenticated_owner(request: Request) -> str:
    user = getattr(request.state, "user", None)
    if not isinstance(user, dict) or not user.get("user_id"):
        raise HTTPException(status_code=401, detail="authentication_required")
    return str(user["user_id"])


@router.get("/providers")
def list_ai_research_providers(request: Request):
    """List free-capable providers without exposing API keys or secret values."""
    _authenticated_owner(request)
    return {
        "providers": provider_status(),
        "privacy": {
            "cloud_calls_require_explicit_consent": True,
            "local_ollama_calls_stay_on_the_configured_server": True,
            "review_packets_are_not_saved_by_this_endpoint": True,
        },
    }


@router.post("/reviews")
async def run_ai_research_review(payload: dict[str, Any], request: Request):
    """Run explicitly requested independent reviews over the supplied evidence packet."""
    _authenticated_owner(request)
    try:
        validate_review_request(payload)
        return await run_multi_ai_review(payload)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
