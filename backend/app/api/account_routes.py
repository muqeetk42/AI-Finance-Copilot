"""Authenticated privacy & account lifecycle routes (`GET /account/export`, `POST /account/delete`)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status

from app.api.auth_routes import _extract_client_ip
from app.auth.dependencies import (
    clear_auth_cookies,
    get_app_settings,
    require_authenticated_user,
    verify_csrf_and_origin,
)
from app.auth.rate_limit import AuthRateLimitError
from app.auth.service import (
    AuthenticatedUser,
    AuthInputValidationError,
    InvalidCredentialsError,
)
from app.db.session import DatabaseUnavailableError
from app.schemas.account import (
    AccountDataExportResponse,
    AccountDeleteRequest,
    AccountDeleteResponse,
)
from app.schemas.chat import ErrorResponse
from app.services.account_service import AccountService

account_router = APIRouter(prefix="/account", tags=["Account & Privacy"])


def get_account_service(request: Request) -> AccountService:
    """Resolve the application-scoped AccountService instance."""
    return request.app.state.account_service


@account_router.get(
    "/export",
    response_model=AccountDataExportResponse,
    responses={
        401: {"model": ErrorResponse, "description": "Authentication required."},
        503: {"model": ErrorResponse, "description": "Database service unavailable."},
    },
    summary="Export the signed-in user's profile, financial goals, and saved conversations as JSON",
)
async def export_my_account_data(
    request: Request,
    response: Response,
    current_user: AuthenticatedUser = Depends(require_authenticated_user),
) -> AccountDataExportResponse:
    """Return strictly owned user data without password hashes or session token digests."""
    account_service = get_account_service(request)
    try:
        export_payload = await account_service.export_user_data(current_user)
    except DatabaseUnavailableError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Database service is unavailable. Please verify PostgreSQL connectivity.",
        ) from exc

    response.headers["Cache-Control"] = "no-store"
    response.headers["Content-Disposition"] = (
        'attachment; filename="finance-copilot-account-export.json"'
    )
    return export_payload


@account_router.post(
    "/delete",
    response_model=AccountDeleteResponse,
    responses={
        401: {"model": ErrorResponse, "description": "Not authenticated or password verification failed."},
        403: {"model": ErrorResponse, "description": "Origin or CSRF validation failed."},
        422: {"model": ErrorResponse, "description": "Explicit confirmation phrase missing or invalid."},
        429: {"model": ErrorResponse, "description": "Too many verification attempts."},
        503: {"model": ErrorResponse, "description": "Database service unavailable."},
    },
    summary="Permanently delete the signed-in user account after password reauthentication",
)
async def delete_my_account(
    payload: AccountDeleteRequest,
    request: Request,
    response: Response,
    current_user: AuthenticatedUser = Depends(require_authenticated_user),
    _csrf_verified: None = Depends(verify_csrf_and_origin),
) -> AccountDeleteResponse:
    """Reauthenticate password, verify explicit confirmation, cascade-delete records, and clear cookies."""
    account_service = get_account_service(request)
    settings = get_app_settings(request)

    try:
        deletion_result = await account_service.delete_user_account(
            current_user=current_user,
            password=payload.password,
            confirmation_text=payload.confirmation_text,
            client_ip=_extract_client_ip(request, settings=settings),
        )
    except AuthRateLimitError as exc:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=str(exc),
            headers={"Retry-After": str(exc.retry_after_seconds)},
        ) from exc
    except AuthInputValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc
    except InvalidCredentialsError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=str(exc),
        ) from exc
    except DatabaseUnavailableError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Database service is unavailable. Please verify PostgreSQL connectivity.",
        ) from exc

    clear_auth_cookies(response, settings=settings)
    response.headers["Cache-Control"] = "no-store"
    return deletion_result
