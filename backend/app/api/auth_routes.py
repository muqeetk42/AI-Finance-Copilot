"""Authentication API route handlers (`/auth/register`, `/auth/login`, `/auth/logout`, `/auth/me`)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status

from app.auth.dependencies import (
    clear_auth_cookies,
    get_app_settings,
    get_auth_service,
    require_authenticated_user,
    set_auth_cookies,
    verify_csrf_and_origin,
    verify_origin_only,
)
from app.auth.passwords import PasswordValidationError
from app.auth.rate_limit import AuthRateLimitError
from app.auth.service import (
    AuthenticatedUser,
    AuthInputValidationError,
    InvalidCredentialsError,
    RegistrationConflictError,
    RegistrationDisabledError,
)
from app.auth.tokens import generate_opaque_token
from app.core.config import ApplicationSettings
from app.db.session import DatabaseUnavailableError
from app.schemas.auth import (
    AuthSessionResponse,
    AuthUserResponse,
    LoginRequest,
    LogoutResponse,
    RegisterRequest,
)
from app.schemas.chat import ErrorResponse

auth_router = APIRouter(prefix="/auth", tags=["Authentication"])


def _extract_client_ip(
    request: Request,
    *,
    settings: ApplicationSettings | None = None,
) -> str:
    """Resolve client IP, honoring X-Forwarded-For ONLY when explicitly behind a trusted proxy."""
    if settings is not None and settings.trust_proxy_headers:
        forwarded_for = (request.headers.get("x-forwarded-for") or "").strip()
        if forwarded_for:
            # First non-empty hop appended by the ingress reverse proxy.
            first_hop = forwarded_for.split(",", 1)[0].strip()
            if first_hop and len(first_hop) <= 64:
                return first_hop
    if request.client is not None and request.client.host:
        return request.client.host
    return "unknown"


def _to_user_response(user: AuthenticatedUser) -> AuthUserResponse:
    """Map server-verified AuthenticatedUser into sanitized public schema."""
    return AuthUserResponse(
        id=user.id,
        email=user.email,
        display_name=user.display_name,
        created_at=user.created_at,
    )


@auth_router.post(
    "/register",
    response_model=AuthSessionResponse,
    status_code=status.HTTP_201_CREATED,
    responses={
        403: {"model": ErrorResponse, "description": "Origin check failed."},
        409: {"model": ErrorResponse, "description": "Account registration conflict."},
        422: {"model": ErrorResponse, "description": "Input validation failed."},
        429: {"model": ErrorResponse, "description": "Too many authentication attempts."},
        503: {"model": ErrorResponse, "description": "Authentication database unavailable."},
    },
    summary="Register a new individual user account and start an HttpOnly cookie session",
)
async def register_user(
    payload: RegisterRequest,
    request: Request,
    response: Response,
    _origin_verified: None = Depends(verify_origin_only),
) -> AuthSessionResponse:
    """Create a user account with Argon2id hashing and issue an HttpOnly session cookie."""
    auth_service = get_auth_service(request)
    settings = get_app_settings(request)

    try:
        session_result = await auth_service.register(
            display_name=payload.display_name,
            email=payload.email,
            password=payload.password,
            client_ip=_extract_client_ip(request, settings=settings),
        )
    except RegistrationDisabledError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=str(exc),
        ) from exc
    except AuthRateLimitError as exc:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=str(exc),
            headers={"Retry-After": str(exc.retry_after_seconds)},
        ) from exc
    except (AuthInputValidationError, PasswordValidationError) as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc
    except RegistrationConflictError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
    except DatabaseUnavailableError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Authentication database is unavailable. Please verify PostgreSQL setup.",
        ) from exc

    set_auth_cookies(
        response,
        settings=settings,
        raw_session_token=session_result.raw_session_token,
        csrf_token=session_result.csrf_token,
    )
    response.headers["Cache-Control"] = "no-store"
    return AuthSessionResponse(
        user=_to_user_response(session_result.user),
        csrf_token=session_result.csrf_token,
    )


@auth_router.post(
    "/login",
    response_model=AuthSessionResponse,
    responses={
        401: {"model": ErrorResponse, "description": "Invalid credentials."},
        403: {"model": ErrorResponse, "description": "Origin check failed."},
        422: {"model": ErrorResponse, "description": "Input validation failed."},
        429: {"model": ErrorResponse, "description": "Too many authentication attempts."},
        503: {"model": ErrorResponse, "description": "Authentication database unavailable."},
    },
    summary="Sign in with email and password to start an HttpOnly cookie session",
)
async def login_user(
    payload: LoginRequest,
    request: Request,
    response: Response,
    _origin_verified: None = Depends(verify_origin_only),
) -> AuthSessionResponse:
    """Authenticate credentials safely and return session cookies + CSRF token."""
    auth_service = get_auth_service(request)
    settings = get_app_settings(request)

    try:
        session_result = await auth_service.login(
            email=payload.email,
            password=payload.password,
            client_ip=_extract_client_ip(request, settings=settings),
        )
    except AuthRateLimitError as exc:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=str(exc),
            headers={"Retry-After": str(exc.retry_after_seconds)},
        ) from exc
    except InvalidCredentialsError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=str(exc),
        ) from exc
    except DatabaseUnavailableError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Authentication database is unavailable. Please verify PostgreSQL setup.",
        ) from exc

    set_auth_cookies(
        response,
        settings=settings,
        raw_session_token=session_result.raw_session_token,
        csrf_token=session_result.csrf_token,
    )
    response.headers["Cache-Control"] = "no-store"
    return AuthSessionResponse(
        user=_to_user_response(session_result.user),
        csrf_token=session_result.csrf_token,
    )


@auth_router.post(
    "/logout",
    response_model=LogoutResponse,
    responses={
        403: {"model": ErrorResponse, "description": "Origin or CSRF validation failed."},
        503: {"model": ErrorResponse, "description": "Authentication database unavailable."},
    },
    summary="Revoke the active server-side session and clear auth cookies",
)
async def logout_user(
    request: Request,
    response: Response,
    _csrf_verified: None = Depends(verify_csrf_and_origin),
) -> LogoutResponse:
    """Revoke the server-side session row cleanly and delete browser auth cookies."""
    auth_service = get_auth_service(request)
    settings = get_app_settings(request)
    raw_session_token = request.cookies.get(settings.auth_cookie_name)

    try:
        await auth_service.logout(raw_session_token)
    except DatabaseUnavailableError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Authentication database is unavailable. Please verify PostgreSQL setup.",
        ) from exc

    clear_auth_cookies(response, settings=settings)
    response.headers["Cache-Control"] = "no-store"
    return LogoutResponse(logged_out=True)


@auth_router.get(
    "/me",
    response_model=AuthSessionResponse,
    responses={
        401: {"model": ErrorResponse, "description": "Not authenticated or session expired/revoked."},
        503: {"model": ErrorResponse, "description": "Authentication database unavailable."},
    },
    summary="Retrieve the currently authenticated user profile and CSRF token",
)
async def get_current_user(
    request: Request,
    response: Response,
    current_user: AuthenticatedUser = Depends(require_authenticated_user),
) -> AuthSessionResponse:
    """Return public account metadata for the valid session cookie (or HTTP 401)."""
    settings = get_app_settings(request)
    existing_csrf = (request.cookies.get(settings.auth_csrf_cookie_name) or "").strip()
    active_csrf = existing_csrf or generate_opaque_token(32)
    if not existing_csrf:
        response.set_cookie(
            key=settings.auth_csrf_cookie_name,
            value=active_csrf,
            max_age=settings.auth_session_ttl_hours * 3600,
            path="/",
            httponly=False,
            secure=settings.effective_auth_cookie_secure,
            samesite=settings.auth_cookie_samesite,
        )
    response.headers["Cache-Control"] = "no-store"
    return AuthSessionResponse(
        user=_to_user_response(current_user),
        csrf_token=active_csrf,
    )
