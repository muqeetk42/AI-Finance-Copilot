"""Pydantic data models defining the Finance Copilot OpenAPI contract (Phase 2.4).

Extends `ChatRequest` backward-compatibly with optional `history` containing only
`user` and `assistant` roles, enforcing strict individual message, array length,
and total request size limits at the API boundary.
"""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator

# API boundary limits protecting the server from oversized or abusive payloads.
MAX_USER_MESSAGE_CHARS: int = 2000
MAX_ASSISTANT_HISTORY_MESSAGE_CHARS: int = 6000
MAX_HISTORY_ITEMS_ACCEPTED: int = 20
MAX_TOTAL_REQUEST_CHARS: int = 20000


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
        description="True when a live LLM provider (such as Groq) is configured with valid credentials.",
    )
    llm_provider: str = Field(
        default="mock",
        description="Configured LLM provider identifier ('groq' or 'mock').",
    )
    model: str | None = Field(
        default=None,
        description="Configured model identifier served by the active provider.",
    )


class ConversationHistoryMessage(BaseModel):
    """Single validated prior conversation message supplied by the frontend.

    Strictly accepts only `user` and `assistant` roles — client-supplied `system`,
    `developer`, and `tool` roles are rejected with HTTP 422 so clients can never
    override the backend-controlled financial system prompt.
    """

    role: Literal["user", "assistant"] = Field(
        ...,
        description="Speaker role in prior conversation history ('user' or 'assistant' only).",
    )
    content: str = Field(
        ...,
        min_length=1,
        max_length=MAX_ASSISTANT_HISTORY_MESSAGE_CHARS,
        description="Non-empty message text from a prior completed turn.",
    )

    @field_validator("content")
    @classmethod
    def validate_non_blank_history_content(cls, raw_content: str) -> str:
        """Strip outer whitespace and reject blank history messages."""
        cleaned_content = raw_content.strip()
        if not cleaned_content:
            raise ValueError("History message content cannot be empty or whitespace.")
        return cleaned_content

    @model_validator(mode="after")
    def enforce_role_specific_length(self) -> "ConversationHistoryMessage":
        """Apply the same 2,000-character ceiling to prior user messages as `ChatRequest.message`."""
        if self.role == "user" and len(self.content) > MAX_USER_MESSAGE_CHARS:
            raise ValueError(
                f"User messages in history cannot exceed {MAX_USER_MESSAGE_CHARS} characters."
            )
        return self


class ChatRequest(BaseModel):
    """Validated user prompt and optional prior conversation history sent to `POST /chat`."""

    message: str = Field(
        ...,
        min_length=1,
        max_length=MAX_USER_MESSAGE_CHARS,
        description="The latest user financial question (1 to 2,000 characters).",
        examples=["Based on those expenses, what would a six-month emergency fund target be?"],
    )
    history: list[ConversationHistoryMessage] = Field(
        default_factory=list,
        max_length=MAX_HISTORY_ITEMS_ACCEPTED,
        description=(
            "Optional chronological list of prior completed `user` and `assistant` messages "
            "(maximum 20 items accepted at API boundary; trimmed to configured context window)."
        ),
    )

    @field_validator("message")
    @classmethod
    def validate_non_blank_message(cls, raw_message: str) -> str:
        """Strip outer whitespace and reject empty or whitespace-only messages."""
        cleaned_message = raw_message.strip()
        if not cleaned_message:
            raise ValueError("Message cannot be empty or contain only whitespace.")
        return cleaned_message

    @model_validator(mode="after")
    def validate_total_request_size(self) -> "ChatRequest":
        """Reject requests whose combined message and history length exceeds the safety cap."""
        total_character_count = len(self.message) + sum(
            len(history_item.content) for history_item in self.history
        )
        if total_character_count > MAX_TOTAL_REQUEST_CHARS:
            raise ValueError(
                f"Total conversation payload ({total_character_count} characters) exceeds "
                f"the maximum allowed limit of {MAX_TOTAL_REQUEST_CHARS} characters."
            )
        return self


class TokenUsageResponse(BaseModel):
    """Token consumption metrics reported by the LLM provider for a single turn."""

    input_tokens: int = Field(
        default=0,
        ge=0,
        description="Number of prompt/input tokens processed by the model.",
    )
    completion_tokens: int = Field(
        default=0,
        ge=0,
        description="Number of completion tokens generated by the model.",
    )
    total_tokens: int = Field(
        default=0,
        ge=0,
        description="Total tokens billed/counted for this request.",
    )


class ChatResponse(BaseModel):
    """Structured response payload returned by `POST /chat`."""

    reply: str = Field(
        ...,
        description="Final assistant message text (never contains internal reasoning).",
    )
    is_mock: bool = Field(
        default=False,
        description="True only when served by the offline mock provider; False for live AI replies.",
    )
    disclaimer: str = Field(
        ...,
        description="Mandatory financial safety disclaimer shown alongside responses.",
    )
    timestamp: datetime = Field(
        ...,
        description="UTC timestamp when the backend created the response.",
    )
    provider: str = Field(
        default="mock",
        description="LLM provider that generated this response ('groq' or 'mock').",
    )
    model: str | None = Field(
        default=None,
        description="Model identifier that produced the reply.",
    )
    finish_reason: str | None = Field(
        default=None,
        description="Provider finish reason (for example: 'stop' or 'length').",
    )
    was_truncated: bool = Field(
        default=False,
        description="True if the model reached its completion token limit before finishing.",
    )
    truncation_notice: str | None = Field(
        default=None,
        description="User-facing notice displayed when `was_truncated` is True.",
    )
    latency_seconds: float | None = Field(
        default=None,
        ge=0.0,
        description="Round-trip provider generation time in seconds.",
    )
    usage: TokenUsageResponse | None = Field(
        default=None,
        description="Token consumption breakdown for this completion.",
    )
    context_messages_used: int = Field(
        default=0,
        ge=0,
        description="Number of prior conversation messages retained within the context window.",
    )


class ErrorResponse(BaseModel):
    """Standardized error payload returned when validation or provider errors occur."""

    error: str = Field(
        ...,
        description="Short machine- or user-readable error summary.",
    )
    detail: str = Field(
        ...,
        description="Clean, sanitized explanation of what went wrong without leaking secrets.",
    )
