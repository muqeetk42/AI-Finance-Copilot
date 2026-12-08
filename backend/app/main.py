"""Main FastAPI application entry point for Finance Copilot.

Configures CORS middleware for local Next.js communication, registers modular API
routes, exposes FastAPI's generated OpenAPI contract, and attaches structured
JSON error handlers for predictable client-side error handling.
"""

import logging

from fastapi import FastAPI, HTTPException, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api.routes import api_router
from app.core.config import application_settings
from app.schemas.chat import ErrorResponse

# Configure standard module-level logger so unexpected backend errors are visible in logs.
logger = logging.getLogger("finance_copilot")


def create_application() -> FastAPI:
    """Instantiate and configure the FastAPI application."""
    fastapi_app = FastAPI(
        title=application_settings.application_name,
        version=application_settings.application_version,
        description=(
            "Phase 1 backend API for Finance Copilot. Provides health verification "
            "and a clearly labeled mock chat pipeline prior to LLM integration."
        ),
    )

    # Enable CORS for local Next.js development origins (`http://localhost:3000` by default).
    fastapi_app.add_middleware(
        CORSMiddleware,
        allow_origins=application_settings.allowed_cors_origins,
        allow_credentials=False,
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["Content-Type", "Accept"],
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
        logger.exception("Unhandled error while processing request: %s", unexpected_exception)
        error_payload = ErrorResponse(
            error="Internal Server Error",
            detail="An unexpected server error occurred. Please try again shortly.",
        )
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content=error_payload.model_dump(),
        )

    # Register the modular route handlers (`/health` and `/chat`).
    fastapi_app.include_router(api_router)

    return fastapi_app


# Expose the ASGI app instance for `uvicorn app.main:app --reload`.
app = create_application()
