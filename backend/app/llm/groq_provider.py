"""Asynchronous Groq SDK provider adapter for Finance Copilot (Phase 2.3).

Uses `groq.AsyncGroq` so upstream inference awaits I/O without blocking FastAPI's
event loop, enforces zero automatic retries to protect free-tier quotas, hides
internal reasoning tokens, detects empty/truncated replies explicitly, and maps
all SDK errors into sanitized `LLMProviderError` subclasses.
"""

import logging
import time
from typing import Any

import groq
from groq import AsyncGroq

from app.core.config import INVALID_API_KEY_PLACEHOLDERS
from app.llm.base import (
    BaseLLMProvider,
    LLMAuthenticationError,
    LLMEmptyResponseError,
    LLMGenerationResult,
    LLMModelUnavailableError,
    LLMNetworkError,
    LLMRateLimitError,
    LLMTimeoutError,
    LLMTokenUsage,
    LLMUnexpectedError,
)

# Log only sanitized operational error classes — never API keys or raw headers.
logger = logging.getLogger("finance_copilot.llm.groq")


class GroqLLMProvider(BaseLLMProvider):
    """Groq-hosted open-weight LLM adapter (`openai/gpt-oss-120b` by default)."""

    def __init__(
        self,
        *,
        api_key: str,
        model_id: str,
        reasoning_effort: str = "low",
        include_reasoning: bool = False,
        max_completion_tokens: int = 1536,
        timeout_seconds: float = 25.0,
        max_retries: int = 0,
        async_client: Any | None = None,
    ) -> None:
        cleaned_api_key = api_key.strip()
        if (
            not cleaned_api_key
            or cleaned_api_key.lower() in INVALID_API_KEY_PLACEHOLDERS
        ):
            raise LLMAuthenticationError(
                "Groq API credentials are missing or not configured on the backend. "
                "Please set a valid GROQ_API_KEY in backend/.env."
            )

        cleaned_model_id = model_id.strip()
        if not cleaned_model_id:
            raise LLMModelUnavailableError(
                "No Groq model ID is configured. Please set GROQ_MODEL in backend/.env."
            )

        self._model_id: str = cleaned_model_id
        self._reasoning_effort: str = reasoning_effort
        self._include_reasoning: bool = include_reasoning
        self._max_completion_tokens: int = max_completion_tokens
        self._timeout_seconds: float = timeout_seconds
        self._max_retries: int = max_retries
        self._owns_client: bool = async_client is None

        # Use an injected mock client during offline tests, or initialize AsyncGroq live.
        self._client: Any = (
            async_client
            if async_client is not None
            else AsyncGroq(
                api_key=cleaned_api_key,
                timeout=self._timeout_seconds,
                max_retries=self._max_retries,
            )
        )

    @property
    def provider_name(self) -> str:
        return "groq"

    @property
    def model_id(self) -> str:
        return self._model_id

    @property
    def is_mock(self) -> bool:
        return False

    async def generate_response(
        self,
        user_message: str,
        system_prompt: str,
    ) -> LLMGenerationResult:
        """Send a single async chat completion request to Groq without automatic retries."""
        request_start_time = time.perf_counter()

        try:
            completion_response = await self._client.chat.completions.create(
                model=self._model_id,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_message},
                ],
                reasoning_effort=self._reasoning_effort,
                include_reasoning=self._include_reasoning,
                max_completion_tokens=self._max_completion_tokens,
            )
        except (groq.AuthenticationError, groq.PermissionDeniedError):
            logger.warning("Groq authentication or permission error occurred.")
            raise LLMAuthenticationError(
                "The backend could not authenticate with the AI provider. "
                "Please verify your GROQ_API_KEY configuration."
            ) from None
        except groq.RateLimitError:
            logger.warning("Groq rate limit reached.")
            raise LLMRateLimitError(
                "The AI service rate limit has been reached. "
                "Please wait a moment and try your question again."
            ) from None
        except groq.APITimeoutError:
            logger.warning(
                "Groq request timed out after %.1f seconds.", self._timeout_seconds
            )
            raise LLMTimeoutError(
                "The AI service took too long to respond. "
                "Please try again or ask a shorter question."
            ) from None
        except groq.APIConnectionError:
            logger.warning("Network connection failure while contacting Groq API.")
            raise LLMNetworkError(
                "Unable to reach the upstream AI service due to a network error. "
                "Please check your internet connection and try again."
            ) from None
        except (groq.NotFoundError, groq.InternalServerError):
            logger.warning(
                "Configured Groq model '%s' is unavailable or returned server error.",
                self._model_id,
            )
            raise LLMModelUnavailableError(
                "The configured AI model is currently unavailable. "
                "Please try again later or verify GROQ_MODEL."
            ) from None
        except groq.BadRequestError as bad_request_error:
            # Inspect status/code safely in logs without exposing raw provider payload to clients.
            logger.warning(
                "Groq rejected request parameters for model '%s' (status=%s).",
                self._model_id,
                getattr(bad_request_error, "status_code", "400"),
            )
            raise LLMModelUnavailableError(
                "The AI provider rejected the request configuration for the selected model. "
                "Please verify GROQ_MODEL and model parameters."
            ) from None
        except (groq.APIStatusError, groq.GroqError) as api_error:
            logger.warning(
                "Unexpected Groq SDK error (type=%s, status=%s).",
                type(api_error).__name__,
                getattr(api_error, "status_code", "unknown"),
            )
            raise LLMUnexpectedError(
                "The AI service encountered an unexpected error while generating a reply. "
                "Please try again shortly."
            ) from None
        except Exception as unexpected_error:
            logger.warning(
                "Unhandled exception inside GroqLLMProvider (type=%s).",
                type(unexpected_error).__name__,
            )
            raise LLMUnexpectedError(
                "An unexpected AI provider error occurred. Please try again shortly."
            ) from None

        elapsed_seconds = round(time.perf_counter() - request_start_time, 3)

        # Extract strictly visible `message.content` (never read internal reasoning).
        choices = getattr(completion_response, "choices", None) or []
        first_choice = choices[0] if choices else None
        finish_reason = (
            str(getattr(first_choice, "finish_reason", None) or "unknown")
            if first_choice is not None
            else "unknown"
        )
        raw_message = getattr(first_choice, "message", None) if first_choice else None
        raw_content = getattr(raw_message, "content", None) if raw_message else None
        visible_content = raw_content.strip() if isinstance(raw_content, str) else ""

        # Explicitly treat blank/missing visible content as a provider error.
        if not visible_content:
            logger.warning(
                "Groq returned empty visible content (finish_reason=%s).",
                finish_reason,
            )
            raise LLMEmptyResponseError(
                "The AI model returned an empty response. Please try rephrasing your question."
            )

        was_truncated = finish_reason == "length"
        served_model_id = (
            getattr(completion_response, "model", None) or self._model_id
        )

        # Capture token accounting metrics when reported by Groq.
        usage_payload = getattr(completion_response, "usage", None)
        token_usage = LLMTokenUsage(
            input_tokens=int(getattr(usage_payload, "prompt_tokens", 0) or 0),
            completion_tokens=int(getattr(usage_payload, "completion_tokens", 0) or 0),
            total_tokens=int(getattr(usage_payload, "total_tokens", 0) or 0),
        )

        return LLMGenerationResult(
            content=visible_content,
            model_id=str(served_model_id),
            provider=self.provider_name,
            is_mock=False,
            finish_reason=finish_reason,
            was_truncated=was_truncated,
            latency_seconds=elapsed_seconds,
            token_usage=token_usage,
        )

    async def close(self) -> None:
        """Close the underlying AsyncGroq HTTP client pool cleanly on app shutdown."""
        if self._owns_client and hasattr(self._client, "close"):
            await self._client.close()
