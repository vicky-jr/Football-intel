"""Authentication policy and CSRF-enforcing ASGI middleware."""
from __future__ import annotations

import os
from typing import Any

from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request


def _env_bool(name: str, default: bool = False) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().casefold() in {"1", "true", "yes", "on"}


FOOTBALL_INTEL_ENV = os.getenv("FOOTBALL_INTEL_ENV", "development").strip().casefold()
AUTH_REQUIRED = _env_bool("FOOTBALL_INTEL_REQUIRE_AUTH", FOOTBALL_INTEL_ENV == "production")
REGISTRATION_ENABLED = _env_bool("FOOTBALL_INTEL_REGISTRATION_ENABLED", not AUTH_REQUIRED)
COOKIE_SECURE = _env_bool("FOOTBALL_INTEL_COOKIE_SECURE", AUTH_REQUIRED)
SESSION_COOKIE_NAME = "fi_session"
CSRF_COOKIE_NAME = "fi_csrf"

_PUBLIC_PATHS = {
    "/",
    "/health",
    "/app",
    "/docs",
    "/redoc",
    "/openapi.json",
    "/api/v1/auth/config",
    "/api/v1/auth/register",
    "/api/v1/auth/login",
}


def _is_public_path(path: str) -> bool:
    return path in _PUBLIC_PATHS or path.startswith("/static/")


class AuthenticationMiddleware(BaseHTTPMiddleware):
    """Require a valid session in production mode and enforce double-submit CSRF."""

    def __init__(self, app: Any, *, auth_store: Any, auth_required: bool) -> None:
        super().__init__(app)
        self.auth_store = auth_store
        self.auth_required = auth_required

    async def dispatch(self, request: Request, call_next):
        path = request.url.path
        token = request.cookies.get(SESSION_COOKIE_NAME)
        session = self.auth_store.session_for_token(token)
        if session is not None:
            request.state.user = session["user"]
            request.state.auth_session = session

        if self.auth_required and not _is_public_path(path) and session is None:
            return JSONResponse(
                {"detail": "authentication_required"},
                status_code=401,
                headers={"Cache-Control": "no-store"},
            )

        if (
            self.auth_required
            and session is not None
            and request.method.upper() in {"POST", "PUT", "PATCH", "DELETE"}
            and path not in {"/api/v1/auth/login", "/api/v1/auth/register"}
        ):
            csrf_cookie = request.cookies.get(CSRF_COOKIE_NAME)
            csrf_header = request.headers.get("X-CSRF-Token")
            if not self.auth_store.verify_csrf(session, csrf_cookie, csrf_header):
                self.auth_store.record_security_event(
                    session["user"]["user_id"],
                    "csrf_validation_failed",
                    session_id=session["session_id"],
                )
                return JSONResponse(
                    {"detail": "csrf_validation_failed"},
                    status_code=403,
                    headers={"Cache-Control": "no-store"},
                )

        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        if path.startswith("/api/v1/auth/"):
            response.headers["Cache-Control"] = "no-store"
        return response
