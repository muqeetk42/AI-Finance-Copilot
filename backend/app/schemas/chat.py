"""Pydantic data models defining the Finance Copilot OpenAPI contract (Phase 3.4B).

Backward-compatibly extends `HealthResponse` and `ChatResponse` with structured
deterministic financial calculation outputs, provenance flags, deterministic
fallback summaries, partial/total tool failure records, inference request counts,
and sanitized rate-limit snapshots while preserving every Phase 2.4 request and
response field unchanged.
"""

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.services.tool_orchestrator import RateLimitSnapshot
from app.tools.models import ToolErrorDetail, ToolExecutionStatus

# API boundary limits protecting the server from oversized or abusive payloads.
MAX_USER_MESSAGE_CHARS: int = 2000
MAX_ASSISTANT_HISTORY_MESSAGE_CHARS: int = 6000
MAX_HISTORY_ITEMS_ACCEPTED: int = 20
MAX_TOTAL_REQUEST_CHARS: int = 20000

# Explicit lifecycle labels distinguishing AI prose from deterministic fallback or failures.
ExplanationStatus = Literal[
    "ai_generated",
    "ai_truncated",
    "deterministic_fallback",
    "mock",
    "failed",
]

ExplanationSource = Literal[
    "llm",
    "deterministic_formatter",
    "mock",
    "none",
]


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
    financial_tools_enabled: bool = Field(
        default=True,
        description="True when native deterministic financial calculators are enabled for /chat.",
    )


class ConversationHistoryMessage(BaseModel):
    """Single validated prior conversation message supplied by the frontend.

    Strictly accepts only `user` and `assistant` roles — client-supplied `system`,
    `developer`, `tool`, and `function` roles are rejected with HTTP 422 so clients
    can never spoof calculator outputs or override the backend financial system prompt.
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
        examples=[
            "What is the monthly payment and theoretical total interest on a $15,000 loan at 8% for 36 months?"
        ],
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
    """Aggregate token consumption metrics reported by the LLM provider for a chat turn."""

    input_tokens: int = Field(
        default=0,
        ge=0,
        description="Aggregate prompt/input tokens processed across inference calls for this turn.",
    )
    completion_tokens: int = Field(
        default=0,
        ge=0,
        description="Aggregate completion tokens generated across inference calls for this turn.",
    )
    total_tokens: int = Field(
        default=0,
        ge=0,
        description="Aggregate total tokens consumed for this turn.",
    )


class ChatCalculationItem(BaseModel):
    """Structured deterministic calculator execution record serialized with exact Decimal strings."""

    model_config = ConfigDict(extra="forbid")

    tool_call_id: str = Field(
        ...,
        description="Exact provider tool_call_id linking this execution to the native tool call.",
    )
    tool_name: str = Field(
        ...,
        description="Registered calculator name (e.g., 'calculate_loan_emi').",
    )
    status: ToolExecutionStatus = Field(
        ...,
        description="Execution status returned by ToolDispatcher ('success' or 'error').",
    )
    source: Literal["deterministic_calculator"] = Field(
        default="deterministic_calculator",
        description="Explicit provenance marker separating deterministic math from AI prose.",
    )
    validated_inputs: dict[str, Any] | None = Field(
        default=None,
        description="Validated calculator input parameters with Decimal values as exact strings.",
    )
    result: dict[str, Any] | None = Field(
        default=None,
        description="Deterministic calculator outputs with Decimal values as exact strings.",
    )
    assumptions: list[str] = Field(
        default_factory=list,
        description="Explicit mathematical and domain assumptions applied by the calculator.",
    )
    rounding_convention: str | None = Field(
        default=None,
        description="Documented internal precision and monetary rounding convention.",
    )
    error: ToolErrorDetail | None = Field(
        default=None,
        description="Sanitized structured error details populated only when status == 'error'.",
    )


class ChatResponse(BaseModel):
    """Structured, backward-compatible response payload returned by `POST /chat`."""

    # --- Phase 1 / 2.3 / 2.4 Core Fields (preserved verbatim) ---
    reply: str = Field(
        ...,
        description=(
            "Primary display text for the turn (AI explanation when available, deterministic "
            "formatter summary on Round-2 fallback, or sanitized notice on tool failure)."
        ),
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
        description="Aggregate round-trip LLM latency in seconds across inference calls.",
    )
    usage: TokenUsageResponse | None = Field(
        default=None,
        description="Aggregate token consumption breakdown for this turn.",
    )
    context_messages_used: int = Field(
        default=0,
        ge=0,
        description="Number of prior conversation messages retained within the context window.",
    )

    # --- Phase 3.4B Backward-Compatible Financial Tool & Provenance Fields ---
    tools_enabled: bool = Field(
        default=False,
        description="True when native financial tool orchestration was active for this request.",
    )
    orchestration_status: str = Field(
        default="completed_direct",
        description=(
            "Lifecycle status of the turn ('completed_direct', 'completed_with_tools', "
            "'partial_explanation_failed', 'failed', or 'tools_disabled')."
        ),
    )
    calculations: list[ChatCalculationItem] = Field(
        default_factory=list,
        description=(
            "Successful deterministic calculator results (source='deterministic_calculator') "
            "with exact Decimal strings, strictly separated from AI prose."
        ),
    )
    failed_tool_calls: list[ChatCalculationItem] = Field(
        default_factory=list,
        description="Sanitized structured records for any failed calculator calls in this turn.",
    )
    explanation_status: ExplanationStatus = Field(
        default="ai_generated",
        description="Provenance and completion status of the explanation text.",
    )
    explanation_source: ExplanationSource = Field(
        default="llm",
        description="Origin of the explanation text ('llm', 'deterministic_formatter', 'mock', or 'none').",
    )
    explanation_notice: str | None = Field(
        default=None,
        description="Optional user-facing notice for deterministic fallback, partial failures, or tool errors.",
    )
    explanation_is_verified: Literal[False] = Field(
        default=False,
        description="Always False: AI-generated prose is never marked verified merely because a calculator ran.",
    )
    inputs_are_verified: Literal[False] = Field(
        default=False,
        description="Always False: extracted inputs are schema-validated only, not independently verified.",
    )
    deterministic_summary: str | None = Field(
        default=None,
        description=(
            "Deterministic Python-formatted calculator summary attached when a calculator "
            "succeeded but the AI explanation failed, was truncated, or lacked quota."
        ),
    )
    inference_request_count: int = Field(
        default=1,
        ge=0,
        description="Total number of LLM inference requests executed for this turn (capped at 2).",
    )
    tool_rounds_executed: int = Field(
        default=0,
        ge=0,
        description="Number of local calculator dispatch rounds executed (0 or 1).",
    )
    rate_limit_info: RateLimitSnapshot | None = Field(
        default=None,
        description="Latest sanitized provider rate-limit header snapshot when available.",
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
