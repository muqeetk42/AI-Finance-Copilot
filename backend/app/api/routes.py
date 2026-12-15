"""FastAPI route handlers for health verification and multi-turn chat interactions.

Routes remain strictly thin and provider-agnostic: they validate incoming payloads
with Pydantic, delegate to `request.app.state.chat_service`, and return typed schemas.
"""

from fastapi import APIRouter, Depends, Request

from app.auth.dependencies import require_authenticated_user, verify_csrf_and_origin
from app.auth.service import AuthenticatedUser
from app.schemas.chat import ChatRequest, ChatResponse, ErrorResponse, HealthResponse
from app.services.chat_service import ChatService

# Modular router mounted by `app/main.py`.
api_router = APIRouter()


def _get_chat_service(request: Request) -> ChatService:
    """Retrieve the application-scoped ChatService instance cleanly."""
    return request.app.state.chat_service


@api_router.get(
    "/health",
    response_model=HealthResponse,
    summary="Verify backend server status and configured LLM readiness",
    tags=["System"],
)
async def get_health_status(request: Request) -> HealthResponse:
    """Return server readiness and active provider metadata without calling external APIs."""
    chat_service = _get_chat_service(request)
    return chat_service.get_health_status()


@api_router.post(
    "/chat",
    response_model=ChatResponse,
    responses={
        401: {"model": ErrorResponse, "description": "Authentication required or session expired."},
        403: {"model": ErrorResponse, "description": "Origin or CSRF verification failed."},
        422: {"model": ErrorResponse, "description": "Request validation failed."},
        429: {"model": ErrorResponse, "description": "Upstream AI rate limit reached."},
        502: {"model": ErrorResponse, "description": "Upstream AI returned an empty or unexpected response."},
        503: {"model": ErrorResponse, "description": "AI or authentication database service unavailable."},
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
    _ = current_user.id
    chat_service = _get_chat_service(request)
    return await chat_service.generate_chat_response(
        user_message=chat_request.message,
        conversation_history=chat_request.history,
    )
