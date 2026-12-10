"""Chat orchestration service connecting validated multi-turn requests to the LLM provider.

Design principles:
- Keeps HTTP routes completely decoupled from provider SDKs, context windowing,
  and system prompts.
- Enforces configurable turn count (`llm_max_history_turns`) and total context
  character (`llm_max_context_chars`) limits while preserving chronological order
  and preventing duplication of the latest user message.
- Uses `create_llm_provider()` lazily without ever silently falling back to mock.
"""

from collections.abc import Sequence
from datetime import datetime, timezone
import logging

from app.core.config import (
    FINANCIAL_SAFETY_DISCLAIMER,
    ApplicationSettings,
    application_settings,
)
from app.core.prompts import FINANCIAL_COPILOT_SYSTEM_PROMPT
from app.llm.base import BaseLLMProvider, LLMMessage
from app.llm.factory import create_llm_provider
from app.schemas.chat import (
    ChatResponse,
    ConversationHistoryMessage,
    HealthResponse,
    TokenUsageResponse,
)

logger = logging.getLogger("finance_copilot.service.chat")

# Clear user-facing warning attached whenever `finish_reason == "length"`.
TRUNCATION_NOTICE_TEXT: str = (
    "This response reached the maximum completion length and may be incomplete. "
    "Try asking a narrower follow-up question for any remaining details."
)


class ChatService:
    """Provider-agnostic multi-turn chat orchestration service for Finance Copilot."""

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

    def prepare_context_history(
        self,
        *,
        user_message: str,
        raw_history: Sequence[ConversationHistoryMessage],
    ) -> list[LLMMessage]:
        """Trim, deduplicate, and sanitize prior conversation history in chronological order.

        Steps:
        1. Normalize and keep only `user` and `assistant` messages with non-empty text.
        2. Avoid duplicating the latest user prompt if the client included it at the tail.
        3. Walk backwards from newest to oldest, retaining messages only while both
           `llm_max_history_messages` (2 per turn) and `llm_max_context_chars` budgets allow.
        4. Reverse retained messages back into strict chronological order (oldest -> newest).
        """
        max_history_messages = self._settings.llm_max_history_messages
        max_context_chars = self._settings.llm_max_context_chars

        if max_history_messages <= 0 or not raw_history:
            return []

        # Step 1: Convert validated schema items to immutable `LLMMessage` objects.
        cleaned_history: list[LLMMessage] = []
        for item in raw_history:
            if item.role not in ("user", "assistant"):
                continue
            cleaned_text = item.content.strip()
            if cleaned_text:
                cleaned_history.append(LLMMessage(role=item.role, content=cleaned_text))

        # Step 2: Deduplicate if the final history entry repeats the latest user message.
        cleaned_latest_user_message = user_message.strip()
        while (
            cleaned_history
            and cleaned_history[-1].role == "user"
            and cleaned_history[-1].content == cleaned_latest_user_message
        ):
            cleaned_history.pop()

        # Step 3: Enforce turn count and total character ceiling, dropping oldest items first.
        remaining_char_budget = max(0, max_context_chars - len(cleaned_latest_user_message))
        retained_newest_first: list[LLMMessage] = []
        accumulated_chars = 0

        for candidate_message in reversed(cleaned_history):
            if len(retained_newest_first) >= max_history_messages:
                break
            candidate_length = len(candidate_message.content)
            if accumulated_chars + candidate_length > remaining_char_budget:
                # Stop adding older context once the total character cap would be exceeded.
                break
            retained_newest_first.append(candidate_message)
            accumulated_chars += candidate_length

        # Step 4: Restore strict chronological order (oldest retained -> newest retained).
        retained_newest_first.reverse()
        return retained_newest_first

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

    async def generate_chat_response(
        self,
        user_message: str,
        conversation_history: Sequence[ConversationHistoryMessage] = (),
    ) -> ChatResponse:
        """Generate a validated ChatResponse using bounded multi-turn context."""
        provider = self._get_or_create_provider()

        prepared_history = self.prepare_context_history(
            user_message=user_message,
            raw_history=conversation_history,
        )

        generation_result = await provider.generate_response(
            user_message=user_message,
            system_prompt=FINANCIAL_COPILOT_SYSTEM_PROMPT,
            conversation_history=prepared_history,
        )

        # Log concise, non-sensitive telemetry including context message count and token growth.
        logger.info(
            "Chat completion succeeded | provider=%s model=%s is_mock=%s "
            "context_messages=%d latency=%.3fs tokens=%d/%d/%d finish_reason=%s truncated=%s",
            generation_result.provider,
            generation_result.model_id,
            generation_result.is_mock,
            len(prepared_history),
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
            context_messages_used=len(prepared_history),
        )

    async def close(self) -> None:
        """Release underlying async provider HTTP resources cleanly on shutdown."""
        if self._llm_provider is not None:
            await self._llm_provider.close()
