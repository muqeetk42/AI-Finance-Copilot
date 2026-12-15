"""FastAPI route handlers for health verification and multi-turn chat interactions.

Routes remain strictly thin and provider-agnostic: they validate incoming payloads
with Pydantic, coordinate PostgreSQL conversation/profile loading outside open inference
transactions via `execute_authenticated_chat_turn`, and return typed schemas.
"""

from fastapi import APIRouter, Depends, Request

from app.api.chat_execution import (
    execute_authenticated_chat_turn,
    get_chat_service,
    get_conversation_service,
    get_profile_service,
    get_settings,
)
from app.auth.dependencies import require_authenticated_user, verify_csrf_and_origin
from app.auth.service import AuthenticatedUser
from app.schemas.chat import ChatRequest, ChatResponse, ErrorResponse, HealthResponse

# Modular router mounted by `app/main.py`.
api_router = APIRouter()


@api_router.get(
    "/health",
    response_model=HealthResponse,
    summary="Verify backend server status and configured LLM readiness",
    tags=["System"],
)
async def get_health_status(request: Request) -> HealthResponse:
    """Return server readiness and active provider metadata without calling external APIs."""
    chat_service = get_chat_service(request)
    return chat_service.get_health_status()


@api_router.post(
    "/chat",
    response_model=ChatResponse,
    responses={
        401: {"model": ErrorResponse, "description": "Authentication required or session expired."},
        403: {"model": ErrorResponse, "description": "Origin or CSRF verification failed."},
        404: {"model": ErrorResponse, "description": "Owned conversation not found."},
        422: {"model": ErrorResponse, "description": "Request validation failed."},
        429: {"model": ErrorResponse, "description": "Upstream AI rate limit reached."},
        502: {"model": ErrorResponse, "description": "Upstream AI returned an empty or unexpected response."},
        503: {"model": ErrorResponse, "description": "AI or database service unavailable."},
        504: {"model": ErrorResponse, "description": "Upstream AI request timed out."},
        500: {"model": ErrorResponse, "description": "Unexpected internal server error."},
    },
    summary="Send a financial education question (authenticated session required)",
    tags=["Chat"],
)
async def post_chat_message(
    chat_request: ChatRequest,
    request: Request,
    current_user: AuthenticatedUser = Depends(require_authenticated_user),
    _csrf_verified: None = Depends(verify_csrf_and_origin),
) -> ChatResponse:
    """Authenticate via server-side session, enforce CSRF, and delegate safely to ChatService."""
    # Server resolves user identity strictly from the validated session (`current_user.id`).
    # User emails, hashes, and cookies are NEVER forwarded to ChatService or the LLM provider.
    return await execute_authenticated_chat_turn(
        user_id=current_user.id,
        user_message=chat_request.message,
        fallback_client_history=chat_request.history,
        conversation_id=chat_request.conversation_id,
        client_request_id=chat_request.client_request_id,
        chat_service=get_chat_service(request),
        profile_service=get_profile_service(request),
        conversation_service=get_conversation_service(request),
        settings=get_settings(request),
    )
