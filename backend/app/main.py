"""Main FastAPI application entry point for Finance Copilot (Phase 2.3).

Configures local CORS middleware, attaches the application-scoped ChatService
with async lifespan cleanup, mounts thin API routes, exposes FastAPI's generated
OpenAPI contract, and translates validation/provider errors into clean JSON.
"""

from contextlib import asynccontextmanager
import logging
import math
from typing import AsyncIterator

from fastapi import FastAPI, HTTPException, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api.routes import api_router
from app.core.config import ApplicationSettings, application_settings
from app.llm.base import LLMProviderError
from app.schemas.chat import ErrorResponse
from app.services.chat_service import ChatService

# Configure concise structured logging for operational visibility (never logs secrets).
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
)
logger = logging.getLogger("finance_copilot")


def create_application(
    *,
    settings: ApplicationSettings | None = None,
    chat_service: ChatService | None = None,
) -> FastAPI:
    """Instantiate and configure the FastAPI ASGI application.

    Accepting optional `settings` and `chat_service` enables clean offline tests
    using `MockLLMProvider` or mocked Groq clients without mutating global state.
    """
    active_settings = settings or application_settings
    active_chat_service = chat_service or ChatService(settings=active_settings)

    @asynccontextmanager
    async def application_lifespan(app_instance: FastAPI) -> AsyncIterator[None]:
        """Manage startup wiring and clean shutdown of async provider HTTP pools."""
        app_instance.state.chat_service = active_chat_service
        try:
            yield
        finally:
            await active_chat_service.close()

    fastapi_app = FastAPI(
        title=active_settings.application_name,
        version=active_settings.application_version,
        description=(
            "Phase 4.5 backend API for Finance Copilot. Combines stateless multi-turn "
            "conversation context, swappable open-weight LLM integration (Groq or offline "
            "mock), bounded native tool calling over five deterministic Python financial "
            "calculators, optional deterministic financial query routing, and metadata-first "
            "local BM25 RAG with backend-validated citations and strict governance policies."
        ),
        lifespan=application_lifespan,
    )

    # Also attach immediately so direct ASGI/TestClient calls without lifespan context still resolve.
    fastapi_app.state.chat_service = active_chat_service

    # Enable CORS for trusted local Next.js origins, exposing Retry-After for 429 guidance (FC-016).
    fastapi_app.add_middleware(
        CORSMiddleware,
        allow_origins=active_settings.allowed_cors_origins,
        allow_credentials=False,
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["Content-Type", "Accept"],
        expose_headers=["Retry-After"],
    )

    @fastapi_app.exception_handler(LLMProviderError)
    async def handle_llm_provider_error(
        _request: Request,
        provider_error: LLMProviderError,
    ) -> JSONResponse:
        """Return sanitized JSON errors for all upstream AI and configuration failures.

        Preserves standard RFC integer `Retry-After` headers on HTTP 429 responses when
        upstream rate-limit metadata supplies retry or quota-reset timing (FC-016).
        """
        error_payload = ErrorResponse(
            error=provider_error.error_title,
            detail=provider_error.public_message,
        )
        headers: dict[str, str] = {}
        if provider_error.http_status_code == 429 and provider_error.rate_limit_info is not None:
            rl = provider_error.rate_limit_info
            wait_seconds: float | None = None
            for candidate in (
                rl.retry_after_seconds,
                rl.reset_requests_seconds,
                rl.reset_tokens_seconds,
            ):
                if candidate is not None and math.isfinite(candidate) and candidate > 0:
                    wait_seconds = candidate
                    break
            if wait_seconds is not None:
                headers["Retry-After"] = str(max(1, math.ceil(wait_seconds)))

        return JSONResponse(
            status_code=provider_error.http_status_code,
            content=error_payload.model_dump(),
            headers=headers or None,
        )

    @fastapi_app.exception_handler(RequestValidationError)
    async def handle_validation_error(
        _request: Request,
        validation_exception: RequestValidationError,
    ) -> JSONResponse:
        """Convert Pydantic validation errors into a clean, user-friendly JSON payload."""
        validation_errors = validation_exception.errors()
        first_error_message = (
            validation_errors[0].get("msg", "Invalid request payload.")
            if validation_errors
            else "Invalid request payload."
        )
        error_payload = ErrorResponse(
            error="Validation Error",
            detail=first_error_message,
        )
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            content=error_payload.model_dump(),
        )

    @fastapi_app.exception_handler(HTTPException)
    async def handle_http_exception(
        _request: Request,
        http_exception: HTTPException,
    ) -> JSONResponse:
        """Format explicit FastAPI HTTPExceptions using the shared ErrorResponse schema."""
        error_payload = ErrorResponse(
            error="Request Error",
            detail=str(http_exception.detail),
        )
        return JSONResponse(
            status_code=http_exception.status_code,
            content=error_payload.model_dump(),
        )

    @fastapi_app.exception_handler(Exception)
    async def handle_unexpected_exception(
        _request: Request,
        unexpected_exception: Exception,
    ) -> JSONResponse:
        """Catch unhandled server exceptions without leaking internal stack traces to clients."""
        logger.exception(
            "Unhandled server exception (type=%s)", type(unexpected_exception).__name__
        )
        error_payload = ErrorResponse(
            error="Internal Server Error",
            detail="An unexpected server error occurred. Please try again shortly.",
        )
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content=error_payload.model_dump(),
        )

    # Register modular route handlers (`/health` and `/chat`).
    fastapi_app.include_router(api_router)

    return fastapi_app


# Expose the ASGI app instance for `uvicorn app.main:app --reload`.
app = create_application()
