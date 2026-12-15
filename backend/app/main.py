"""Main FastAPI application entry point for Finance Copilot (Phase 2.3).

Configures local CORS middleware, attaches the application-scoped ChatService
with async lifespan cleanup, mounts thin API routes, exposes FastAPI's generated
OpenAPI contract, and translates validation/provider errors into clean JSON.
"""

from contextlib import asynccontextmanager
import copy
import logging
import math
from typing import AsyncIterator

from fastapi import FastAPI, HTTPException, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api.auth_routes import auth_router
from app.api.conversation_routes import conversation_router
from app.api.profile_routes import profile_router
from app.api.routes import api_router
from app.auth.repository import AuthRepository, PostgresAuthRepository
from app.auth.service import AuthService
from app.core.config import ApplicationSettings, application_settings
from app.db.session import DatabaseManager
from app.llm.base import LLMProviderError
from app.schemas.chat import ErrorResponse
from app.services.chat_service import ChatService
from app.services.conversation_service import ConversationService
from app.services.dashboard_service import DashboardService
from app.services.profile_service import ProfileService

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
    database_manager: DatabaseManager | None = None,
    auth_repository: AuthRepository | None = None,
    auth_service: AuthService | None = None,
    profile_service: ProfileService | None = None,
    conversation_service: ConversationService | None = None,
    dashboard_service: DashboardService | None = None,
) -> FastAPI:
    """Instantiate and configure the FastAPI ASGI application.

    Accepting optional `settings`, `chat_service`, `auth_repository`, and service
    overrides enables isolated offline tests without falling back silently to SQLite
    or mock storage in production when PostgreSQL is unavailable.
    """
    active_settings = settings or application_settings
    active_chat_service = chat_service or ChatService(settings=active_settings)
    active_db_manager = database_manager or DatabaseManager(settings=active_settings)

    # When offline tests inject an in-memory auth repository without an isolated
    # test `database_manager`, prevent profile/conversation services from touching `.env` DBs.
    if auth_repository is not None and database_manager is None:
        offline_settings = copy.copy(active_settings)
        offline_settings.database_url = ""
        persistence_db_manager = DatabaseManager(settings=offline_settings)
    else:
        persistence_db_manager = active_db_manager

    active_auth_repository: AuthRepository = auth_repository or PostgresAuthRepository(
        active_db_manager
    )
    active_auth_service = auth_service or AuthService(
        repository=active_auth_repository,
        settings=active_settings,
    )
    active_profile_service = profile_service or ProfileService(persistence_db_manager)
    active_conversation_service = conversation_service or ConversationService(
        persistence_db_manager
    )
    active_dashboard_service = dashboard_service or DashboardService(
        profile_service=active_profile_service,
        conversation_service=active_conversation_service,
    )

    @asynccontextmanager
    async def application_lifespan(app_instance: FastAPI) -> AsyncIterator[None]:
        """Manage startup wiring and clean shutdown of async provider & DB pools."""
        app_instance.state.settings = active_settings
        app_instance.state.chat_service = active_chat_service
        app_instance.state.database_manager = active_db_manager
        app_instance.state.auth_service = active_auth_service
        app_instance.state.profile_service = active_profile_service
        app_instance.state.conversation_service = active_conversation_service
        app_instance.state.dashboard_service = active_dashboard_service
        try:
            yield
        finally:
            await active_chat_service.close()
            await persistence_db_manager.dispose()
            await active_db_manager.dispose()

    fastapi_app = FastAPI(
        title=active_settings.application_name,
        version=active_settings.application_version,
        description=(
            "Phase 6.3 backend API for Finance Copilot. Combines PostgreSQL-backed user "
            "accounts, deterministic financial dashboard summaries, financial profiles, financial goals, "
            "and persistent conversations with scoped personalization, HttpOnly cookie authentication, "
            "swappable open-weight LLM integration (Groq or offline mock), bounded native tool calling "
            "over five deterministic Python financial calculators, deterministic financial query routing, "
            "and local BM25 RAG."
        ),
        lifespan=application_lifespan,
    )

    # Also attach immediately so direct ASGI/TestClient calls without lifespan context still resolve.
    fastapi_app.state.settings = active_settings
    fastapi_app.state.chat_service = active_chat_service
    fastapi_app.state.database_manager = active_db_manager
    fastapi_app.state.auth_service = active_auth_service
    fastapi_app.state.profile_service = active_profile_service
    fastapi_app.state.conversation_service = active_conversation_service
    fastapi_app.state.dashboard_service = active_dashboard_service

    # Enable credentialed CORS strictly for explicit trusted origins, permitting `X-CSRF-Token`
    # and exposing `Retry-After` for login/AI rate-limit feedback.
    fastapi_app.add_middleware(
        CORSMiddleware,
        allow_origins=active_settings.allowed_cors_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Content-Type", "Accept", "X-CSRF-Token"],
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
        """Format explicit FastAPI HTTPExceptions using ErrorResponse and preserve headers."""
        status_titles = {
            401: "Authentication Required",
            403: "Security Policy Rejected",
            404: "Not Found",
            409: "Conflict",
            429: "Rate Limit Exceeded",
            503: "Service Unavailable",
        }
        error_payload = ErrorResponse(
            error=status_titles.get(http_exception.status_code, "Request Error"),
            detail=str(http_exception.detail),
        )
        return JSONResponse(
            status_code=http_exception.status_code,
            content=error_payload.model_dump(),
            headers=http_exception.headers,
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

    # Register modular route handlers (`/health`, `/chat`, `/auth/*`, `/profile`, `/goals`, `/conversations`).
    fastapi_app.include_router(api_router)
    fastapi_app.include_router(auth_router)
    fastapi_app.include_router(profile_router)
    fastapi_app.include_router(conversation_router)

    return fastapi_app


# Expose the ASGI app instance for `uvicorn app.main:app --reload`.
app = create_application()
