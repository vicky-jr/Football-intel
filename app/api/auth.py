"""Account registration, sign-in, sign-out and session introspection."""
from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, HTTPException, Request, Response

from app.security import (
    AUTH_REQUIRED,
    COOKIE_SECURE,
    CSRF_COOKIE_NAME,
    REGISTRATION_ENABLED,
    SESSION_COOKIE_NAME,
)
from app.services.auth_store import (
    AccountAlreadyExistsError,
    AuthStore,
)

DB_PATH = os.getenv("FOOTBALL_INTEL_DB_PATH", "data/football_intel.sqlite3")
auth_store = AuthStore(DB_PATH)
router = APIRouter(prefix="/api/v1/auth", tags=["authentication"])
SESSION_MAX_AGE_SECONDS = auth_store.session_hours * 60 * 60


def _remote_address(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def _set_session_cookies(response: Response, session: dict[str, Any]) -> None:
    response.set_cookie(
        SESSION_COOKIE_NAME,
        session["session_token"],
        max_age=SESSION_MAX_AGE_SECONDS,
        path="/",
        secure=COOKIE_SECURE,
        httponly=True,
        samesite="strict",
    )
    response.set_cookie(
        CSRF_COOKIE_NAME,
        session["csrf_token"],
        max_age=SESSION_MAX_AGE_SECONDS,
        expires=SESSION_MAX_AGE_SECONDS,
        path="/",
        secure=COOKIE_SECURE,
        httponly=False,
        samesite="strict",
    )


def _clear_session_cookies(response: Response) -> None:
    response.delete_cookie(
        SESSION_COOKIE_NAME, path="/", secure=COOKIE_SECURE,
        httponly=True, samesite="strict",
    )
    response.delete_cookie(
        CSRF_COOKIE_NAME, path="/", secure=COOKIE_SECURE,
        httponly=False, samesite="strict",
    )


def _rate_key(request: Request, identifier: str, action: str) -> str:
    return auth_store.rate_key(f"{action}:{identifier}", _remote_address(request))


@router.get("/config")
def auth_configuration():
    return {
        "authentication_required": AUTH_REQUIRED,
        "registration_enabled": REGISTRATION_ENABLED,
        "session_hours": auth_store.session_hours,
        "password_minimum_length": 12,
    }


@router.post("/register")
def register_account(payload: dict[str, Any], request: Request, response: Response):
    if not REGISTRATION_ENABLED:
        raise HTTPException(status_code=403, detail="self_registration_disabled")
    rate_key = _rate_key(request, "registration", "register")
    if auth_store.is_rate_limited(rate_key):
        raise HTTPException(status_code=429, detail="too_many_registration_attempts")
    try:
        email = auth_store.normalize_email(payload.get("email"))
        password = payload.get("password")
        display_name = payload.get("display_name", "")
        user = auth_store.register_user(email, password, display_name)
        session = auth_store.create_session(user["user_id"])
        auth_store.clear_attempts(rate_key)
        _set_session_cookies(response, session)
        return {"status": "registered", "user": user, "expires_at": session["expires_at"]}
    except AccountAlreadyExistsError as exc:
        auth_store.record_failed_attempt(rate_key)
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except (TypeError, ValueError) as exc:
        auth_store.record_failed_attempt(rate_key)
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/login")
def login_account(payload: dict[str, Any], request: Request, response: Response):
    email = payload.get("email")
    password = payload.get("password")
    try:
        normalized = auth_store.normalize_email(email)
    except ValueError:
        normalized = str(email or "").strip().casefold()[:254]
    account_rate_key = _rate_key(request, normalized, "login-account")
    address_rate_key = _rate_key(request, "all-accounts", "login-address")
    if auth_store.is_rate_limited(account_rate_key) or auth_store.is_rate_limited(address_rate_key):
        auth_store.record_security_event(
            auth_store.user_id_for_email(normalized), "login_rate_limited"
        )
        raise HTTPException(status_code=429, detail="too_many_login_attempts")
    user = auth_store.authenticate_password(email, password)
    if user is None:
        auth_store.record_failed_attempt(account_rate_key)
        auth_store.record_failed_attempt(address_rate_key)
        auth_store.record_security_event(
            auth_store.user_id_for_email(normalized), "login_failed"
        )
        raise HTTPException(status_code=401, detail="invalid_email_or_password")
    auth_store.record_security_event(user["user_id"], "login_succeeded")
    auth_store.clear_attempts(account_rate_key)
    auth_store.clear_attempts(address_rate_key)
    session = auth_store.create_session(user["user_id"])
    _set_session_cookies(response, session)
    return {"status": "authenticated", "user": user, "expires_at": session["expires_at"]}


@router.get("/me")
def current_account(request: Request):
    user = getattr(request.state, "user", None)
    if not user:
        raise HTTPException(status_code=401, detail="authentication_required")
    return {"authenticated": True, "user": user}


@router.get("/sessions")
def active_sessions(request: Request):
    """List active sessions belonging to the authenticated account only."""
    user = getattr(request.state, "user", None)
    session = getattr(request.state, "auth_session", None)
    if not user or not session:
        raise HTTPException(status_code=401, detail="authentication_required")
    sessions = auth_store.list_active_sessions(
        user["user_id"],
        current_session_id=session["session_id"],
    )
    return {"sessions": sessions, "active_count": len(sessions)}


@router.post("/sessions/{session_id}/revoke")
def revoke_other_session(session_id: str, request: Request):
    """Revoke another active session owned by the current account."""
    user = getattr(request.state, "user", None)
    current_session = getattr(request.state, "auth_session", None)
    if not user or not current_session:
        raise HTTPException(status_code=401, detail="authentication_required")
    if session_id == current_session["session_id"]:
        raise HTTPException(
            status_code=409,
            detail="use_sign_out_to_end_the_current_session",
        )
    if not auth_store.revoke_session_by_id(user["user_id"], session_id):
        raise HTTPException(status_code=404, detail="active_session_not_found")
    return {"status": "session_revoked", "session_id": session_id}


@router.get("/security-events")
def account_security_events(request: Request, limit: int = 50):
    """Return recent security events belonging only to the signed-in account."""
    user = getattr(request.state, "user", None)
    if not user:
        raise HTTPException(status_code=401, detail="authentication_required")
    if not 1 <= limit <= 100:
        raise HTTPException(status_code=422, detail="limit_must_be_between_1_and_100")
    events = auth_store.list_security_events(user["user_id"], limit=limit)
    return {
        "events": events,
        "count": len(events),
        "retention_days": 180,
        "note": "Only account security events are shown; anonymous failed sign-ins cannot be attributed to an account.",
    }


@router.get("/data-export")
def export_account_data(request: Request):
    """Download the signed-in account's private records without credential material."""
    user = getattr(request.state, "user", None)
    session = getattr(request.state, "auth_session", None)
    if not isinstance(user, dict) or not user.get("user_id") or not session:
        raise HTTPException(status_code=401, detail="authentication_required")

    # Import at request time to avoid coupling the authentication module to
    # feature-router initialisation. These stores all use the shared app DB.
    from app.api.features import (
        alert_store,
        risk_ledger,
        submission_store,
        workspace_store,
        prediction_ledger_for_owner,
        delete_prediction_ledger_for_owner,
    )

    user_id = str(user["user_id"])
    exported_at = datetime.now(timezone.utc).isoformat()
    prediction_ledger = prediction_ledger_for_owner(user_id)
    prediction_ledger_records = []
    offset = 0
    while True:
        batch = prediction_ledger.list_forecasts(limit=1000, offset=offset)
        prediction_ledger_records.extend(batch)
        if len(batch) < 1000:
            break
        offset += len(batch)
    data = {
        "format": "football-intel-account-export",
        "format_version": 1,
        "exported_at": exported_at,
        "account": {
            "email": user.get("email"),
            "display_name": user.get("display_name"),
            "created_at": user.get("created_at"),
        },
        "data": {
            "bet_slip_submissions": submission_store.export_all(user_id),
            "prediction_ledger": prediction_ledger_records,
            "analyst_workspace": workspace_store.export_owner_data(user_id),
            "risk_ledger": risk_ledger.export_user_data(user_id),
            "market_alerts": alert_store.export_owner_data(user_id),
            "security_events": auth_store.export_security_events(user_id),
        },
        "not_included": {
            "passwords_and_password_hashes": "never exported",
            "session_and_csrf_tokens": "never exported",
            "provider_api_keys": "never exported",
            "original_uploaded_images": "not retained by the intake service",
            "ai_review_packets_and_results": "not persisted by the AI Research Council",
            "shared_provider_snapshots_and_bookmaker_reference_data": (
                "shared platform data, not private account-owned records"
            ),
        },
        "retention": {
            "bet_slip_submissions": f"Unexpired records only; configured retention is {submission_store.retention_days} days.",
            "security_events": "Up to 180 days.",
        },
    }
    content = json.dumps(data, ensure_ascii=False, indent=2, default=str)
    filename = "football-intel-account-export.json"
    return Response(
        content=content,
        media_type="application/json",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.delete("/account")
def delete_account(payload: dict[str, Any], request: Request, response: Response):
    """Permanently delete the authenticated account after password re-authentication."""
    user = getattr(request.state, "user", None)
    session = getattr(request.state, "auth_session", None)
    if not isinstance(user, dict) or not user.get("user_id") or not session:
        raise HTTPException(status_code=401, detail="authentication_required")

    if payload.get("confirmation") != "DELETE MY ACCOUNT":
        raise HTTPException(status_code=422, detail="type_DELETE_MY_ACCOUNT_to_confirm")
    password = payload.get("password")
    if not isinstance(password, str) or not password:
        raise HTTPException(status_code=422, detail="current_password_required")

    user_id = str(user["user_id"])
    delete_rate_key = _rate_key(request, user_id, "account-delete")
    if auth_store.is_rate_limited(delete_rate_key):
        raise HTTPException(status_code=429, detail="too_many_account_deletion_attempts")

    from app.api.features import delete_prediction_ledger_for_owner

    deleted_records = auth_store.delete_account(user_id, password)
    if deleted_records is None:
        auth_store.record_failed_attempt(delete_rate_key)
        raise HTTPException(status_code=403, detail="password_confirmation_failed")

    auth_store.clear_attempts(delete_rate_key)
    try:
        deleted_records["prediction_ledger_files"] = int(delete_prediction_ledger_for_owner(user_id))
    except OSError as exc:
        raise HTTPException(status_code=500, detail="account_deleted_prediction_ledger_cleanup_failed") from exc
    _clear_session_cookies(response)
    return {
        "status": "account_deleted",
        "deleted_records": deleted_records,
        "message": "The account and its known private account-owned records have been deleted.",
    }


@router.post("/logout")
def logout_account(request: Request, response: Response):
    token = request.cookies.get(SESSION_COOKIE_NAME)
    auth_store.revoke_session(token, event_type="signed_out")
    _clear_session_cookies(response)
    return {"status": "signed_out"}
