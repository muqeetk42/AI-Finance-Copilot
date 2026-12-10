"""FastAPI route handlers for health verification and multi-turn chat interactions.

Routes remain strictly thin and provider-agnostic: they validate incoming payloads
with Pydantic, delegate to `request.app.state.chat_service`, and return typed schemas.
"""

from fastapi import APIRouter, Request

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
        422: {"model": ErrorResponse, "description": "Request validation failed."},
        429: {"model": ErrorResponse, "description": "Upstream AI rate limit reached."},
        502: {"model": ErrorResponse, "description": "Upstream AI returned an empty or unexpected response."},
        503: {"model": ErrorResponse, "description": "AI service configuration, auth, model, or network failure."},
        504: {"model": ErrorResponse, "description": "Upstream AI request timed out."},
        500: {"model": ErrorResponse, "description": "Unexpected internal server error."},
    },
    summary="Send a financial education question (with optional conversation history)",
    tags=["Chat"],
)
async def post_chat_message(
    chat_request: ChatRequest,
    request: Request,
) -> ChatResponse:
    """Accept a validated user message plus optional history and return a response via ChatService."""
    chat_service = _get_chat_service(request)
    return await chat_service.generate_chat_response(
        user_message=chat_request.message,
        conversation_history=chat_request.history,
    )
