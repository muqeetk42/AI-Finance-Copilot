"""FastAPI route handlers for health checks and chat interaction.

This layer stays intentionally thin: it validates HTTP payloads via Pydantic,
delegates logic to `app.services.chat_service`, and returns typed responses.
"""

from fastapi import APIRouter

from app.core.config import application_settings
from app.schemas.chat import ChatRequest, ChatResponse, ErrorResponse, HealthResponse
from app.services.chat_service import generate_mock_chat_response

# Group core endpoints on a dedicated router so `main.py` stays clean and modular.
api_router = APIRouter()


@api_router.get(
    "/health",
    response_model=HealthResponse,
    summary="Verify backend server status",
    tags=["System"],
)
def get_health_status() -> HealthResponse:
    """Return current server readiness and Phase 1 operational metadata."""
    return HealthResponse(
        status="ok",
        service=application_settings.application_name,
        phase=application_settings.current_phase,
        llm_connected=False,
    )


@api_router.post(
    "/chat",
    response_model=ChatResponse,
    responses={
        422: {"model": ErrorResponse, "description": "Request validation failed."},
        500: {"model": ErrorResponse, "description": "Unexpected internal server error."},
    },
    summary="Send a message to Finance Copilot (Phase 1 mock response)",
    tags=["Chat"],
)
def post_chat_message(chat_request: ChatRequest) -> ChatResponse:
    """Accept a validated user message and return a clearly labeled mock reply."""
    return generate_mock_chat_response(user_message=chat_request.message)
