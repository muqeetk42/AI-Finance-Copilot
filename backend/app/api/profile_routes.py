"""FastAPI endpoints for user-owned financial profiles, onboarding state, and goals (Phase 6.2)."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status

from app.api.chat_execution import get_dashboard_service, get_profile_service
from app.auth.dependencies import require_authenticated_user, verify_csrf_and_origin
from app.auth.service import AuthenticatedUser
from app.db.session import DatabaseUnavailableError
from app.schemas.chat import ErrorResponse
from app.schemas.dashboard import DashboardSummaryResponse
from app.schemas.profile import (
    FinancialGoalCreateRequest,
    FinancialGoalListResponse,
    FinancialGoalResponse,
    FinancialGoalUpdateRequest,
    FinancialProfileResponse,
    FinancialProfileUpdateRequest,
)
from app.services.profile_service import ResourceNotFoundError

profile_router = APIRouter(tags=["Financial Profile & Goals"])


def _translate_profile_error(exc: Exception) -> HTTPException:
    if isinstance(exc, ResourceNotFoundError):
        return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    if isinstance(exc, ValueError):
        return HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc))
    if isinstance(exc, DatabaseUnavailableError):
        return HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Database service is unavailable. Please verify PostgreSQL setup.",
        )
    raise exc


@profile_router.get(
    "/dashboard",
    response_model=DashboardSummaryResponse,
    responses={
        401: {"model": ErrorResponse},
        503: {"model": ErrorResponse},
    },
    summary="Read the signed-in user's deterministic financial dashboard overview, goals, and recent conversations",
)
async def get_my_dashboard(
    request: Request,
    current_user: AuthenticatedUser = Depends(require_authenticated_user),
) -> DashboardSummaryResponse:
    """Aggregate exact Decimal cash-flow metrics, goal progress, and recent threads for `current_user.id`."""
    service = get_dashboard_service(request)
    try:
        return await service.get_dashboard_summary(current_user.id)
    except Exception as exc:
        raise _translate_profile_error(exc) from exc


@profile_router.get(
    "/profile",
    response_model=FinancialProfileResponse,
    responses={
        401: {"model": ErrorResponse},
        503: {"model": ErrorResponse},
    },
    summary="Read the signed-in user's financial profile and personalization settings",
)
async def get_my_profile(
    request: Request,
    current_user: AuthenticatedUser = Depends(require_authenticated_user),
) -> FinancialProfileResponse:
    """Return only the authenticated user's profile; omitted values remain null (unknown)."""
    service = get_profile_service(request)
    try:
        return await service.get_profile(current_user.id)
    except Exception as exc:
        raise _translate_profile_error(exc) from exc


@profile_router.put(
    "/profile",
    response_model=FinancialProfileResponse,
    responses={
        401: {"model": ErrorResponse},
        403: {"model": ErrorResponse},
        422: {"model": ErrorResponse},
        503: {"model": ErrorResponse},
    },
    summary="Update or initialize the signed-in user's financial profile and consent",
)
async def update_my_profile(
    payload: FinancialProfileUpdateRequest,
    request: Request,
    current_user: AuthenticatedUser = Depends(require_authenticated_user),
    _csrf_verified: None = Depends(verify_csrf_and_origin),
) -> FinancialProfileResponse:
    """Validate and persist exact monetary Decimals, currency rules, and personalization opt-in."""
    service = get_profile_service(request)
    try:
        return await service.upsert_profile(current_user.id, payload)
    except Exception as exc:
        raise _translate_profile_error(exc) from exc


@profile_router.delete(
    "/profile",
    response_model=FinancialProfileResponse,
    responses={
        401: {"model": ErrorResponse},
        403: {"model": ErrorResponse},
        503: {"model": ErrorResponse},
    },
    summary="Clear saved financial profile values and disable personalization",
)
async def clear_my_profile(
    request: Request,
    current_user: AuthenticatedUser = Depends(require_authenticated_user),
    _csrf_verified: None = Depends(verify_csrf_and_origin),
) -> FinancialProfileResponse:
    """Erase all stored financial profile values and revoke personalization consent."""
    service = get_profile_service(request)
    try:
        return await service.clear_profile(current_user.id)
    except Exception as exc:
        raise _translate_profile_error(exc) from exc


@profile_router.get(
    "/goals",
    response_model=FinancialGoalListResponse,
    responses={
        401: {"model": ErrorResponse},
        503: {"model": ErrorResponse},
    },
    summary="List financial goals owned by the signed-in user",
)
async def list_my_goals(
    request: Request,
    current_user: AuthenticatedUser = Depends(require_authenticated_user),
) -> FinancialGoalListResponse:
    """Return all financial goals owned by the authenticated user."""
    service = get_profile_service(request)
    try:
        goals = await service.list_goals(current_user.id)
        return FinancialGoalListResponse(goals=goals)
    except Exception as exc:
        raise _translate_profile_error(exc) from exc


@profile_router.post(
    "/goals",
    response_model=FinancialGoalResponse,
    status_code=status.HTTP_201_CREATED,
    responses={
        401: {"model": ErrorResponse},
        403: {"model": ErrorResponse},
        422: {"model": ErrorResponse},
        503: {"model": ErrorResponse},
    },
    summary="Create a new financial goal for the signed-in user",
)
async def create_my_goal(
    payload: FinancialGoalCreateRequest,
    request: Request,
    current_user: AuthenticatedUser = Depends(require_authenticated_user),
    _csrf_verified: None = Depends(verify_csrf_and_origin),
) -> FinancialGoalResponse:
    """Validate and persist a new owned financial goal."""
    service = get_profile_service(request)
    try:
        return await service.create_goal(current_user.id, payload)
    except Exception as exc:
        raise _translate_profile_error(exc) from exc


@profile_router.patch(
    "/goals/{goal_id}",
    response_model=FinancialGoalResponse,
    responses={
        401: {"model": ErrorResponse},
        403: {"model": ErrorResponse},
        404: {"model": ErrorResponse},
        422: {"model": ErrorResponse},
        503: {"model": ErrorResponse},
    },
    summary="Update one financial goal owned by the signed-in user",
)
async def update_my_goal(
    goal_id: uuid.UUID,
    payload: FinancialGoalUpdateRequest,
    request: Request,
    current_user: AuthenticatedUser = Depends(require_authenticated_user),
    _csrf_verified: None = Depends(verify_csrf_and_origin),
) -> FinancialGoalResponse:
    """Update an owned goal while rejecting nonexistent or foreign UUIDs with 404."""
    service = get_profile_service(request)
    try:
        return await service.update_goal(current_user.id, goal_id, payload)
    except Exception as exc:
        raise _translate_profile_error(exc) from exc


@profile_router.delete(
    "/goals/{goal_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses={
        401: {"model": ErrorResponse},
        403: {"model": ErrorResponse},
        404: {"model": ErrorResponse},
        503: {"model": ErrorResponse},
    },
    summary="Delete a financial goal owned by the signed-in user",
)
async def delete_my_goal(
    goal_id: uuid.UUID,
    request: Request,
    current_user: AuthenticatedUser = Depends(require_authenticated_user),
    _csrf_verified: None = Depends(verify_csrf_and_origin),
) -> Response:
    """Delete an owned goal strictly filtered by server-verified user identity."""
    service = get_profile_service(request)
    try:
        await service.delete_goal(current_user.id, goal_id)
        return Response(status_code=status.HTTP_204_NO_CONTENT)
    except Exception as exc:
        raise _translate_profile_error(exc) from exc
