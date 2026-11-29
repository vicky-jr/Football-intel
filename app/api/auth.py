"""Account registration, sign-in, sign-out and session introspection."""
from __future__ import annotations

import os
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


@router.post("/logout")
def logout_account(request: Request, response: Response):
    token = request.cookies.get(SESSION_COOKIE_NAME)
    auth_store.revoke_session(token, event_type="signed_out")
    _clear_session_cookies(response)
    return {"status": "signed_out"}
