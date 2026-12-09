"""Chat orchestration service connecting validated requests to the configured LLM provider.

Design principles:
- Keeps HTTP routes completely decoupled from provider SDKs and system prompts.
- Uses `create_llm_provider()` lazily so misconfigured live credentials surface cleanly
  as structured API errors on `/chat` without blocking `/health` checks or silently
  falling back to mock responses.
"""

from datetime import datetime, timezone
import logging

from app.core.config import (
    FINANCIAL_SAFETY_DISCLAIMER,
    ApplicationSettings,
    application_settings,
)
from app.core.prompts import FINANCIAL_COPILOT_SYSTEM_PROMPT
from app.llm.base import BaseLLMProvider
from app.llm.factory import create_llm_provider
from app.schemas.chat import ChatResponse, HealthResponse, TokenUsageResponse

logger = logging.getLogger("finance_copilot.service.chat")

# Clear user-facing warning attached whenever `finish_reason == "length"`.
TRUNCATION_NOTICE_TEXT: str = (
    "This response reached the maximum completion length and may be incomplete. "
    "Try asking a narrower follow-up question for any remaining details."
)


class ChatService:
    """Provider-agnostic chat orchestration service for Finance Copilot."""

    def __init__(
        self,
        *,
        settings: ApplicationSettings | None = None,
        llm_provider: BaseLLMProvider | None = None,
    ) -> None:
        self._settings: ApplicationSettings = settings or application_settings
        self._llm_provider: BaseLLMProvider | None = llm_provider

    def _get_or_create_provider(self) -> BaseLLMProvider:
        """Return the active provider, creating it strictly from config if not yet built."""
        if self._llm_provider is None:
            # Never silently fall back to MockLLMProvider if Groq config is missing/invalid.
            self._llm_provider = create_llm_provider(self._settings)
        return self._llm_provider

    def get_health_status(self) -> HealthResponse:
        """Report server status and whether a live LLM provider is ready."""
        if self._llm_provider is not None:
            active_provider = self._llm_provider.provider_name
            active_model = self._llm_provider.model_id
            live_llm_ready = not self._llm_provider.is_mock
        else:
            active_provider = self._settings.llm_provider
            if active_provider == "groq":
                active_model = self._settings.groq_model or None
                live_llm_ready = bool(
                    self._settings.has_valid_groq_api_key and self._settings.groq_model
                )
            elif active_provider == "mock":
                active_model = "mock-offline-v1"
                live_llm_ready = False
            else:
                active_model = None
                live_llm_ready = False

        return HealthResponse(
            status="ok",
            service=self._settings.application_name,
            phase=self._settings.current_phase,
            llm_connected=live_llm_ready,
            llm_provider=active_provider,
            model=active_model,
        )

    async def generate_chat_response(self, user_message: str) -> ChatResponse:
        """Generate a validated ChatResponse via the configured LLM provider."""
        provider = self._get_or_create_provider()

        generation_result = await provider.generate_response(
            user_message=user_message,
            system_prompt=FINANCIAL_COPILOT_SYSTEM_PROMPT,
        )

        # Log concise, non-sensitive telemetry (never log API keys or internal reasoning).
        logger.info(
            "Chat completion succeeded | provider=%s model=%s is_mock=%s "
            "latency=%.3fs tokens=%d/%d/%d finish_reason=%s truncated=%s",
            generation_result.provider,
            generation_result.model_id,
            generation_result.is_mock,
            generation_result.latency_seconds,
            generation_result.token_usage.input_tokens,
            generation_result.token_usage.completion_tokens,
            generation_result.token_usage.total_tokens,
            generation_result.finish_reason,
            generation_result.was_truncated,
        )

        truncation_notice = (
            TRUNCATION_NOTICE_TEXT if generation_result.was_truncated else None
        )

        return ChatResponse(
            reply=generation_result.content,
            is_mock=generation_result.is_mock,
            disclaimer=FINANCIAL_SAFETY_DISCLAIMER,
            timestamp=datetime.now(timezone.utc),
            provider=generation_result.provider,
            model=generation_result.model_id,
            finish_reason=generation_result.finish_reason,
            was_truncated=generation_result.was_truncated,
            truncation_notice=truncation_notice,
            latency_seconds=generation_result.latency_seconds,
            usage=TokenUsageResponse(
                input_tokens=generation_result.token_usage.input_tokens,
                completion_tokens=generation_result.token_usage.completion_tokens,
                total_tokens=generation_result.token_usage.total_tokens,
            ),
        )

    async def close(self) -> None:
        """Release underlying async provider HTTP resources cleanly on shutdown."""
        if self._llm_provider is not None:
            await self._llm_provider.close()
