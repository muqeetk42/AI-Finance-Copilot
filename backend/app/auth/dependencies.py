"""FastAPI dependencies and cookie helpers for session authentication and CSRF defense."""

from __future__ import annotations

from fastapi import HTTPException, Request, Response, status

from app.auth.csrf import (
    CSRFValidationError,
    validate_double_submit_csrf,
    validate_state_changing_origin,
)
from app.auth.service import AuthenticatedUser, AuthService, SessionInvalidError
from app.core.config import ApplicationSettings
from app.db.session import DatabaseUnavailableError


def get_auth_service(request: Request) -> AuthService:
    """Resolve the application-scoped AuthService instance."""
    return request.app.state.auth_service


def get_app_settings(request: Request) -> ApplicationSettings:
    """Resolve the application-scoped ApplicationSettings instance."""
    return request.app.state.settings


def set_auth_cookies(
    response: Response,
    *,
    settings: ApplicationSettings,
    raw_session_token: str,
    csrf_token: str,
) -> None:
    """Attach `HttpOnly` session cookie and readable CSRF double-submit cookie cleanly."""
    max_age_seconds = settings.auth_session_ttl_hours * 3600
    cookie_secure = settings.effective_auth_cookie_secure

    # Session cookie: strictly HttpOnly so JavaScript/XSS cannot read the session secret.
    response.set_cookie(
        key=settings.auth_cookie_name,
        value=raw_session_token,
        max_age=max_age_seconds,
        path="/",
        httponly=True,
        secure=cookie_secure,
        samesite=settings.auth_cookie_samesite,
    )
    # CSRF cookie: non-HttpOnly double-submit partner checked against `X-CSRF-Token` header.
    response.set_cookie(
        key=settings.auth_csrf_cookie_name,
        value=csrf_token,
        max_age=max_age_seconds,
        path="/",
        httponly=False,
        secure=cookie_secure,
        samesite=settings.auth_cookie_samesite,
    )


def clear_auth_cookies(response: Response, *, settings: ApplicationSettings) -> None:
    """Expire both the HttpOnly session cookie and CSRF partner cookie on logout."""
    cookie_secure = settings.effective_auth_cookie_secure
    response.delete_cookie(
        key=settings.auth_cookie_name,
        path="/",
        httponly=True,
        secure=cookie_secure,
        samesite=settings.auth_cookie_samesite,
    )
    response.delete_cookie(
        key=settings.auth_csrf_cookie_name,
        path="/",
        httponly=False,
        secure=cookie_secure,
        samesite=settings.auth_cookie_samesite,
    )


async def verify_origin_only(request: Request) -> None:
    """Verify Origin/Referer/Sec-Fetch-Site for state-changing auth bootstrap endpoints."""
    settings = get_app_settings(request)
    try:
        validate_state_changing_origin(request, settings)
    except CSRFValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=str(exc),
        ) from exc


async def verify_csrf_and_origin(request: Request) -> None:
    """Enforce BOTH origin validation AND double-submit CSRF token match."""
    settings = get_app_settings(request)
    try:
        validate_state_changing_origin(request, settings)
        validate_double_submit_csrf(request, settings)
    except CSRFValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=str(exc),
        ) from exc


async def require_authenticated_user(request: Request) -> AuthenticatedUser:
    """Resolve authenticated identity strictly from the server-validated HttpOnly session cookie."""
    settings = get_app_settings(request)
    auth_service = get_auth_service(request)
    raw_session_token = request.cookies.get(settings.auth_cookie_name)

    try:
        return await auth_service.get_authenticated_user(raw_session_token)
    except SessionInvalidError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=str(exc),
        ) from exc
    except DatabaseUnavailableError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Authentication database is unavailable. Please verify PostgreSQL setup.",
        ) from exc
