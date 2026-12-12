"""Common LLM provider contract, message/tool models, rate-limit metadata, and errors.

Isolating all provider interfaces, tool-call data models, sanitized rate-limit
snapshots, and errors inside `backend/app/llm/` keeps FastAPI routes and
orchestration services completely independent of any single vendor SDK.
"""

from abc import ABC, abstractmethod
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Literal

# Only `user` and `assistant` turns are allowed inside client-supplied conversation history.
ConversationRole = Literal["user", "assistant"]

# Internal backend-only tool orchestration messages also allow `tool` results.
ToolConversationRole = Literal["user", "assistant", "tool"]

# Supported native function-tool selection modes for tool-enabled LLM requests.
ToolChoiceMode = Literal["auto", "none", "required"]

# Explicit role allowlists used for defense-in-depth validation inside providers.
ALLOWED_CLIENT_HISTORY_ROLES: frozenset[str] = frozenset({"user", "assistant"})
ALLOWED_INTERNAL_TOOL_ROLES: frozenset[str] = frozenset({"user", "assistant", "tool"})


@dataclass(frozen=True)
class LLMMessage:
    """Single validated prior conversation message passed to an LLM provider."""

    role: ConversationRole
    content: str


@dataclass(frozen=True)
class LLMToolCall:
    """Provider-independent representation of a single native LLM function call."""

    tool_call_id: str
    tool_name: str
    raw_arguments_json: str

    def __post_init__(self) -> None:
        if not isinstance(self.tool_call_id, str) or not self.tool_call_id.strip():
            raise ValueError("LLMToolCall requires a non-empty string tool_call_id.")
        if not isinstance(self.tool_name, str) or not self.tool_name.strip():
            raise ValueError("LLMToolCall requires a non-empty string tool_name.")
        if not isinstance(self.raw_arguments_json, str):
            raise ValueError("LLMToolCall requires raw_arguments_json to be a string.")


@dataclass(frozen=True)
class LLMToolConversationMessage:
    """Internal backend-only message used during bounded multi-round tool orchestration.

    Security Boundary:
    - Never construct `role='tool'` messages directly from untrusted client payloads.
    - Never allow `'system'` or `'developer'` roles inside message lists; the backend
      always injects the authoritative system prompt separately as message index 0.
    """

    role: ToolConversationRole
    content: str | None = None
    tool_calls: tuple[LLMToolCall, ...] = ()
    tool_call_id: str | None = None
    tool_name: str | None = None

    def __post_init__(self) -> None:
        if self.role not in ALLOWED_INTERNAL_TOOL_ROLES:
            raise ValueError(
                f"Unauthorized message role '{self.role}'. Allowed internal roles are: user, assistant, tool."
            )

        if self.role == "user":
            if not isinstance(self.content, str) or not self.content.strip():
                raise ValueError("User messages must contain non-empty text content.")
            if self.tool_calls or self.tool_call_id is not None:
                raise ValueError("User messages cannot include tool_calls or tool_call_id.")

        elif self.role == "assistant":
            has_visible_text = isinstance(self.content, str) and bool(self.content.strip())
            has_tool_calls = len(self.tool_calls) > 0
            if not has_visible_text and not has_tool_calls:
                raise ValueError(
                    "Assistant messages must contain either visible text content or at least one tool call."
                )
            if self.tool_call_id is not None:
                raise ValueError("Assistant messages cannot specify a tool_call_id.")

        elif self.role == "tool":
            if not isinstance(self.tool_call_id, str) or not self.tool_call_id.strip():
                raise ValueError("Tool result messages must include a non-empty tool_call_id.")
            if not isinstance(self.content, str) or not self.content.strip():
                raise ValueError("Tool result messages must include non-empty serialized content.")
            if self.tool_calls:
                raise ValueError("Tool result messages cannot attach outgoing tool_calls.")


@dataclass(frozen=True)
class LLMTokenUsage:
    """Normalized token accounting returned by an LLM provider."""

    input_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0


@dataclass(frozen=True)
class LLMRateLimitInfo:
    """Sanitized rate-limit telemetry extracted strictly from provider HTTP headers.

    Never captures authentication headers, request IDs tied to credentials, or
    arbitrary response headers — only normalized remaining quotas and reset times.
    """

    limit_requests: int | None = None
    remaining_requests: int | None = None
    limit_tokens: int | None = None
    remaining_tokens: int | None = None
    reset_requests: str | None = None
    reset_requests_seconds: float | None = None
    reset_tokens: str | None = None
    reset_tokens_seconds: float | None = None
    retry_after_seconds: float | None = None

    @property
    def has_any_data(self) -> bool:
        """Return True if at least one rate-limit header value was captured."""
        return any(
            value is not None
            for value in (
                self.limit_requests,
                self.remaining_requests,
                self.limit_tokens,
                self.remaining_tokens,
                self.reset_requests,
                self.reset_requests_seconds,
                self.reset_tokens,
                self.reset_tokens_seconds,
                self.retry_after_seconds,
            )
        )


@dataclass(frozen=True)
class LLMGenerationResult:
    """Normalized assistant output, optional native tool calls, and metadata.

    Backward Compatibility:
    - `tool_calls` defaults to `()` and `rate_limit_info` defaults to `None` so
      existing Phase 2.3/2.4 non-tool callers remain completely unaffected.
    - When `tool_calls` is non-empty, `content` may legitimately be `""` because
      the model chose to call one or more registered functions instead of replying
      immediately in prose.
    """

    content: str
    model_id: str
    provider: str
    is_mock: bool
    finish_reason: str
    was_truncated: bool
    latency_seconds: float
    token_usage: LLMTokenUsage
    tool_calls: tuple[LLMToolCall, ...] = ()
    rate_limit_info: LLMRateLimitInfo | None = None

    @property
    def has_tool_calls(self) -> bool:
        """Return True when the model emitted at least one structured native tool call."""
        return len(self.tool_calls) > 0


class LLMProviderError(Exception):
    """Base exception for safe, structured LLM provider failures.

    Each subclass carries an explicit HTTP status code, short error title,
    machine-readable error code, sanitized user-facing message, and optional
    sanitized rate-limit header metadata so internal stack traces and credentials
    never leak across API or orchestration boundaries.
    """

    def __init__(
        self,
        public_message: str,
        *,
        http_status_code: int = 502,
        error_title: str = "AI Provider Error",
        error_code: str = "provider_error",
        rate_limit_info: LLMRateLimitInfo | None = None,
    ) -> None:
        super().__init__(public_message)
        self.public_message: str = public_message
        self.http_status_code: int = http_status_code
        self.error_title: str = error_title
        self.error_code: str = error_code
        self.rate_limit_info: LLMRateLimitInfo | None = rate_limit_info


class LLMConfigurationError(LLMProviderError):
    """Raised when LLM provider configuration or message/tool policy is invalid."""

    def __init__(self, public_message: str) -> None:
        super().__init__(
            public_message=public_message,
            http_status_code=503,
            error_title="LLM Configuration Error",
            error_code="configuration_error",
        )


class LLMAuthenticationError(LLMProviderError):
    """Raised when provider API credentials are missing, placeholder, or rejected."""

    def __init__(self, public_message: str) -> None:
        super().__init__(
            public_message=public_message,
            http_status_code=503,
            error_title="AI Service Authentication Error",
            error_code="authentication_error",
        )


class LLMRateLimitError(LLMProviderError):
    """Raised when the upstream AI provider rejects a request due to rate/quota limits."""

    def __init__(
        self,
        public_message: str,
        *,
        rate_limit_info: LLMRateLimitInfo | None = None,
    ) -> None:
        super().__init__(
            public_message=public_message,
            http_status_code=429,
            error_title="AI Rate Limit Exceeded",
            error_code="rate_limit_exceeded",
            rate_limit_info=rate_limit_info,
        )


class LLMTimeoutError(LLMProviderError):
    """Raised when the upstream AI provider does not respond within the configured timeout."""

    def __init__(self, public_message: str) -> None:
        super().__init__(
            public_message=public_message,
            http_status_code=504,
            error_title="AI Request Timeout",
            error_code="request_timeout",
        )


class LLMNetworkError(LLMProviderError):
    """Raised when the backend cannot establish a network connection to the AI provider."""

    def __init__(self, public_message: str) -> None:
        super().__init__(
            public_message=public_message,
            http_status_code=503,
            error_title="AI Service Network Error",
            error_code="network_error",
        )


class LLMModelUnavailableError(LLMProviderError):
    """Raised when the configured model is missing, invalid, or temporarily unavailable."""

    def __init__(self, public_message: str) -> None:
        super().__init__(
            public_message=public_message,
            http_status_code=503,
            error_title="AI Model Unavailable",
            error_code="model_unavailable",
        )


class LLMEmptyResponseError(LLMProviderError):
    """Raised when the AI provider completes a request without visible text or tool calls."""

    def __init__(self, public_message: str) -> None:
        super().__init__(
            public_message=public_message,
            http_status_code=502,
            error_title="Empty AI Response",
            error_code="empty_response",
        )


class LLMToolCallError(LLMProviderError):
    """Raised when native tool calling fails due to schema rejection or malformed payloads."""

    def __init__(
        self,
        public_message: str,
        *,
        error_code: str = "tool_call_error",
    ) -> None:
        super().__init__(
            public_message=public_message,
            http_status_code=502,
            error_title="AI Tool Call Error",
            error_code=error_code,
        )


class LLMUnexpectedError(LLMProviderError):
    """Raised for unhandled provider errors without exposing raw SDK internals."""

    def __init__(self, public_message: str) -> None:
        super().__init__(
            public_message=public_message,
            http_status_code=502,
            error_title="AI Provider Error",
            error_code="unexpected_error",
        )


class BaseLLMProvider(ABC):
    """Abstract interface implemented by every swappable Finance Copilot LLM provider."""

    @property
    @abstractmethod
    def provider_name(self) -> str:
        """Short lowercase provider identifier (for example: 'groq' or 'mock')."""

    @property
    @abstractmethod
    def model_id(self) -> str:
        """Configured model identifier served by this provider."""

    @property
    @abstractmethod
    def is_mock(self) -> bool:
        """True only for offline mock providers; False for real LLM providers."""

    @abstractmethod
    async def generate_response(
        self,
        user_message: str,
        system_prompt: str,
        conversation_history: Sequence[LLMMessage] = (),
    ) -> LLMGenerationResult:
        """Generate a standard assistant reply without native tool calling."""

    @abstractmethod
    async def generate_with_tools(
        self,
        *,
        system_prompt: str,
        messages: Sequence[LLMToolConversationMessage],
        tools: Sequence[dict[str, Any]] = (),
        tool_choice: ToolChoiceMode | None = "auto",
    ) -> LLMGenerationResult:
        """Generate an assistant reply or structured native tool call(s) using function schemas."""

    async def close(self) -> None:
        """Optional hook to release async HTTP pools cleanly during server shutdown."""
        return None
