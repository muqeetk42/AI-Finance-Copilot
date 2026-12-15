"""FastAPI endpoints for user-owned persistent conversations and messages (Phase 6.2)."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status

from app.api.chat_execution import (
    execute_authenticated_chat_turn,
    get_chat_service,
    get_conversation_service,
    get_profile_service,
    get_settings,
)
from app.auth.dependencies import require_authenticated_user, verify_csrf_and_origin
from app.auth.service import AuthenticatedUser
from app.db.session import DatabaseUnavailableError
from app.schemas.chat import ChatResponse, ErrorResponse
from app.schemas.conversations import (
    ConversationCreateRequest,
    ConversationDetailResponse,
    ConversationListResponse,
    ConversationMessageCreateRequest,
    ConversationRenameRequest,
    ConversationSummaryResponse,
)
from app.services.profile_service import ResourceNotFoundError

conversation_router = APIRouter(prefix="/conversations", tags=["Conversations"])


def _translate_conversation_error(exc: Exception) -> HTTPException:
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


@conversation_router.get(
    "",
    response_model=ConversationListResponse,
    responses={
        401: {"model": ErrorResponse},
        503: {"model": ErrorResponse},
    },
    summary="List persistent conversations owned by the signed-in user",
)
async def list_conversations(
    request: Request,
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    current_user: AuthenticatedUser = Depends(require_authenticated_user),
) -> ConversationListResponse:
    """List user-owned conversations sorted by latest update."""
    service = get_conversation_service(request)
    try:
        items = await service.list_conversations(current_user.id, limit=limit, offset=offset)
        return ConversationListResponse(conversations=items)
    except Exception as exc:
        raise _translate_conversation_error(exc) from exc


@conversation_router.post(
    "",
    response_model=ConversationSummaryResponse,
    status_code=status.HTTP_201_CREATED,
    responses={
        401: {"model": ErrorResponse},
        403: {"model": ErrorResponse},
        422: {"model": ErrorResponse},
        503: {"model": ErrorResponse},
    },
    summary="Create a new persistent conversation owned by the signed-in user",
)
async def create_conversation(
    payload: ConversationCreateRequest,
    request: Request,
    current_user: AuthenticatedUser = Depends(require_authenticated_user),
    _csrf_verified: None = Depends(verify_csrf_and_origin),
) -> ConversationSummaryResponse:
    """Create an empty conversation record owned by `current_user.id`."""
    service = get_conversation_service(request)
    try:
        return await service.create_conversation(current_user.id, title=payload.title)
    except Exception as exc:
        raise _translate_conversation_error(exc) from exc


@conversation_router.get(
    "/{conversation_id}",
    response_model=ConversationDetailResponse,
    responses={
        401: {"model": ErrorResponse},
        404: {"model": ErrorResponse},
        503: {"model": ErrorResponse},
    },
    summary="Open an owned conversation and retrieve bounded persisted messages",
)
async def get_conversation(
    conversation_id: uuid.UUID,
    request: Request,
    limit: int = Query(default=50, ge=1, le=100),
    before_sequence: int | None = Query(default=None, ge=1),
    current_user: AuthenticatedUser = Depends(require_authenticated_user),
) -> ConversationDetailResponse:
    """Load bounded message history and restoration metadata for an owned conversation."""
    service = get_conversation_service(request)
    try:
        return await service.get_conversation_detail(
            current_user.id,
            conversation_id,
            limit=limit,
            before_sequence=before_sequence,
        )
    except Exception as exc:
        raise _translate_conversation_error(exc) from exc


@conversation_router.patch(
    "/{conversation_id}",
    response_model=ConversationSummaryResponse,
    responses={
        401: {"model": ErrorResponse},
        403: {"model": ErrorResponse},
        404: {"model": ErrorResponse},
        422: {"model": ErrorResponse},
        503: {"model": ErrorResponse},
    },
    summary="Rename an owned conversation",
)
async def rename_conversation(
    conversation_id: uuid.UUID,
    payload: ConversationRenameRequest,
    request: Request,
    current_user: AuthenticatedUser = Depends(require_authenticated_user),
    _csrf_verified: None = Depends(verify_csrf_and_origin),
) -> ConversationSummaryResponse:
    """Rename a conversation owned by `current_user.id`."""
    service = get_conversation_service(request)
    try:
        return await service.rename_conversation(
            current_user.id,
            conversation_id,
            title=payload.title,
        )
    except Exception as exc:
        raise _translate_conversation_error(exc) from exc


@conversation_router.delete(
    "/{conversation_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses={
        401: {"model": ErrorResponse},
        403: {"model": ErrorResponse},
        404: {"model": ErrorResponse},
        503: {"model": ErrorResponse},
    },
    summary="Delete an owned conversation and all its messages",
)
async def delete_conversation(
    conversation_id: uuid.UUID,
    request: Request,
    current_user: AuthenticatedUser = Depends(require_authenticated_user),
    _csrf_verified: None = Depends(verify_csrf_and_origin),
) -> Response:
    """Delete an owned conversation safely."""
    service = get_conversation_service(request)
    try:
        await service.delete_conversation(current_user.id, conversation_id)
        return Response(status_code=status.HTTP_204_NO_CONTENT)
    except Exception as exc:
        raise _translate_conversation_error(exc) from exc


@conversation_router.post(
    "/{conversation_id}/messages",
    response_model=ChatResponse,
    responses={
        401: {"model": ErrorResponse},
        403: {"model": ErrorResponse},
        404: {"model": ErrorResponse},
        422: {"model": ErrorResponse},
        429: {"model": ErrorResponse},
        502: {"model": ErrorResponse},
        503: {"model": ErrorResponse},
        504: {"model": ErrorResponse},
    },
    summary="Submit a message to an owned persistent conversation",
)
async def post_conversation_message(
    conversation_id: uuid.UUID,
    payload: ConversationMessageCreateRequest,
    request: Request,
    current_user: AuthenticatedUser = Depends(require_authenticated_user),
    _csrf_verified: None = Depends(verify_csrf_and_origin),
) -> ChatResponse:
    """Run AI inference with authoritative persisted history and save the completed exchange."""
    return await execute_authenticated_chat_turn(
        user_id=current_user.id,
        user_message=payload.message,
        fallback_client_history=[],
        conversation_id=conversation_id,
        client_request_id=payload.client_request_id,
        chat_service=get_chat_service(request),
        profile_service=get_profile_service(request),
        conversation_service=get_conversation_service(request),
        settings=get_settings(request),
    )
