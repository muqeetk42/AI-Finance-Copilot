"""Pydantic data models defining the Phase 1 OpenAPI contract.

Strict input and output validation protects downstream services from malformed
requests and guarantees predictable JSON shapes for the Next.js frontend.
"""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator


class HealthResponse(BaseModel):
    """Response payload returned by `GET /health` to confirm server readiness."""

    status: Literal["ok"] = Field(
        default="ok",
        description="Indicates that the FastAPI server is reachable and healthy.",
    )
    service: str = Field(
        ...,
        description="Human-readable name of the backend service.",
    )
    phase: str = Field(
        ...,
        description="Current development phase of Finance Copilot.",
    )
    llm_connected: bool = Field(
        default=False,
        description="False in Phase 1 because responses use a deterministic mock pipeline.",
    )


class ChatRequest(BaseModel):
    """Validated user prompt sent from the frontend to `POST /chat`."""

    message: str = Field(
        ...,
        min_length=1,
        max_length=2000,
        description="The user's financial question or message (1 to 2,000 characters).",
        examples=["How does an emergency fund work?"],
    )

    @field_validator("message")
    @classmethod
    def validate_non_blank_message(cls, raw_message: str) -> str:
        """Strip outer whitespace and reject empty or whitespace-only messages."""
        cleaned_message = raw_message.strip()
        if not cleaned_message:
            raise ValueError("Message cannot be empty or contain only whitespace.")
        return cleaned_message


class ChatResponse(BaseModel):
    """Structured response payload returned by `POST /chat`."""

    reply: str = Field(
        ...,
        description="Clearly labeled Phase 1 mock assistant message (not real financial advice).",
    )
    is_mock: bool = Field(
        default=True,
        description="Explicit flag confirming this reply was generated without a live LLM.",
    )
    disclaimer: str = Field(
        ...,
        description="Mandatory financial safety disclaimer shown alongside responses.",
    )
    timestamp: datetime = Field(
        ...,
        description="UTC timestamp when the backend created the response.",
    )


class ErrorResponse(BaseModel):
    """Standardized error payload returned when validation or server errors occur."""

    error: str = Field(
        ...,
        description="Short machine- or user-readable error summary.",
    )
    detail: str = Field(
        ...,
        description="Specific explanation of what went wrong and how to fix the request.",
    )
