"""Common LLM provider contract, message/response models, and typed error hierarchy.

Isolating all provider interfaces and errors inside `backend/app/llm/` keeps
FastAPI routes and orchestration services independent of any single vendor SDK.
"""

from abc import ABC, abstractmethod
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

# Only `user` and `assistant` turns are allowed inside conversation history.
ConversationRole = Literal["user", "assistant"]


@dataclass(frozen=True)
class LLMMessage:
    """Single validated prior conversation message passed to an LLM provider."""

    role: ConversationRole
    content: str


@dataclass(frozen=True)
class LLMTokenUsage:
    """Normalized token accounting returned by an LLM provider."""

    input_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0


@dataclass(frozen=True)
class LLMGenerationResult:
    """Normalized assistant output and metadata returned by any LLM provider."""

    content: str
    model_id: str
    provider: str
    is_mock: bool
    finish_reason: str
    was_truncated: bool
    latency_seconds: float
    token_usage: LLMTokenUsage


class LLMProviderError(Exception):
    """Base exception for safe, structured LLM provider failures.

    Each subclass carries an explicit HTTP status code, short error title, and
    sanitized user-facing message so internal stack traces and credentials never
    leak across the API boundary.
    """

    def __init__(
        self,
        public_message: str,
        *,
        http_status_code: int = 502,
        error_title: str = "AI Provider Error",
    ) -> None:
        super().__init__(public_message)
        self.public_message: str = public_message
        self.http_status_code: int = http_status_code
        self.error_title: str = error_title


class LLMConfigurationError(LLMProviderError):
    """Raised when LLM provider configuration is invalid or unsupported."""

    def __init__(self, public_message: str) -> None:
        super().__init__(
            public_message=public_message,
            http_status_code=503,
            error_title="LLM Configuration Error",
        )


class LLMAuthenticationError(LLMProviderError):
    """Raised when provider API credentials are missing, placeholder, or rejected."""

    def __init__(self, public_message: str) -> None:
        super().__init__(
            public_message=public_message,
            http_status_code=503,
            error_title="AI Service Authentication Error",
        )


class LLMRateLimitError(LLMProviderError):
    """Raised when the upstream AI provider rejects a request due to rate/quota limits."""

    def __init__(self, public_message: str) -> None:
        super().__init__(
            public_message=public_message,
            http_status_code=429,
            error_title="AI Rate Limit Exceeded",
        )


class LLMTimeoutError(LLMProviderError):
    """Raised when the upstream AI provider does not respond within the configured timeout."""

    def __init__(self, public_message: str) -> None:
        super().__init__(
            public_message=public_message,
            http_status_code=504,
            error_title="AI Request Timeout",
        )


class LLMNetworkError(LLMProviderError):
    """Raised when the backend cannot establish a network connection to the AI provider."""

    def __init__(self, public_message: str) -> None:
        super().__init__(
            public_message=public_message,
            http_status_code=503,
            error_title="AI Service Network Error",
        )


class LLMModelUnavailableError(LLMProviderError):
    """Raised when the configured model is missing, invalid, or temporarily unavailable."""

    def __init__(self, public_message: str) -> None:
        super().__init__(
            public_message=public_message,
            http_status_code=503,
            error_title="AI Model Unavailable",
        )


class LLMEmptyResponseError(LLMProviderError):
    """Raised when the AI provider completes a request without returning visible text."""

    def __init__(self, public_message: str) -> None:
        super().__init__(
            public_message=public_message,
            http_status_code=502,
            error_title="Empty AI Response",
        )


class LLMUnexpectedError(LLMProviderError):
    """Raised for unhandled provider errors without exposing raw SDK internals."""

    def __init__(self, public_message: str) -> None:
        super().__init__(
            public_message=public_message,
            http_status_code=502,
            error_title="AI Provider Error",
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
        """Generate an assistant reply using the backend system prompt and prior context."""

    async def close(self) -> None:
        """Optional hook to release async HTTP pools cleanly during server shutdown."""
        return None
