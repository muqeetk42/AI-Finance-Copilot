"""Offline mock LLM provider supporting standard chat and tool-enabled testing.

Used explicitly when `LLM_PROVIDER=mock` and during offline automated tests.
Never invoked as a silent fallback when a live provider such as Groq fails.
"""

from collections.abc import Sequence
import time
from typing import Any

from app.llm.base import (
    ALLOWED_INTERNAL_TOOL_ROLES,
    BaseLLMProvider,
    LLMConfigurationError,
    LLMGenerationResult,
    LLMMessage,
    LLMTokenUsage,
    LLMToolConversationMessage,
    ToolChoiceMode,
)


class MockLLMProvider(BaseLLMProvider):
    """Deterministic offline provider returning clearly labeled mock replies."""

    def __init__(self, model_name: str = "mock-offline-v1") -> None:
        self._model_id: str = model_name

    @property
    def provider_name(self) -> str:
        return "mock"

    @property
    def model_id(self) -> str:
        return self._model_id

    @property
    def is_mock(self) -> bool:
        return True

    async def generate_response(
        self,
        user_message: str,
        system_prompt: str,
        conversation_history: Sequence[LLMMessage] = (),
    ) -> LLMGenerationResult:
        """Return a clearly labeled offline mock reply reflecting included context count."""
        # Retain `system_prompt` in the interface signature for parity across providers.
        _ = system_prompt
        request_start_time = time.perf_counter()

        history_count = len(conversation_history)
        context_summary_line = (
            f"Conversation context included: {history_count} prior message(s).\n\n"
            if history_count > 0
            else ""
        )

        mock_reply_text = (
            "[MOCK RESPONSE — Offline Mock Provider]\n\n"
            f'Your message was received by the FastAPI backend: "{user_message}"\n\n'
            f"{context_summary_line}"
            "LLM_PROVIDER is currently set to 'mock'. No live AI model or financial "
            "calculator was called for this reply, and it must not be used as financial advice."
        )

        elapsed_seconds = round(time.perf_counter() - request_start_time, 6)

        return LLMGenerationResult(
            content=mock_reply_text,
            model_id=self._model_id,
            provider=self.provider_name,
            is_mock=True,
            finish_reason="stop",
            was_truncated=False,
            latency_seconds=elapsed_seconds,
            token_usage=LLMTokenUsage(
                input_tokens=0,
                completion_tokens=0,
                total_tokens=0,
            ),
            tool_calls=(),
        )

    async def generate_with_tools(
        self,
        *,
        system_prompt: str,
        messages: Sequence[LLMToolConversationMessage],
        tools: Sequence[dict[str, Any]] = (),
        tool_choice: ToolChoiceMode | None = "auto",
    ) -> LLMGenerationResult:
        """Return a deterministic offline mock reply without making live network calls."""
        _ = (system_prompt, tool_choice)
        request_start_time = time.perf_counter()

        if not messages:
            raise LLMConfigurationError(
                "Tool-enabled mock request must include at least one conversation message."
            )

        for message in messages:
            if message.role not in ALLOWED_INTERNAL_TOOL_ROLES:
                raise LLMConfigurationError(
                    "Tool orchestration conversation contains an unauthorized message role."
                )

        tool_result_count = sum(1 for msg in messages if msg.role == "tool")
        prior_conversation_count = max(
            0, sum(1 for msg in messages if msg.role in ("user", "assistant")) - 1
        )
        latest_user_message = next(
            (msg.content for msg in reversed(messages) if msg.role == "user" and msg.content),
            "",
        )
        context_summary_line = (
            f"Conversation context included: {prior_conversation_count} prior message(s).\n\n"
            if prior_conversation_count > 0
            else ""
        )

        mock_reply_text = (
            "[MOCK RESPONSE — Offline Tool-Aware Mock Provider]\n\n"
            f'Your message was received by the FastAPI backend: "{latest_user_message}"\n\n'
            f"{context_summary_line}"
            f"Available function tools: {len(tools)} | Tool results received: {tool_result_count}.\n\n"
            "LLM_PROVIDER is set to 'mock'. No live AI model was invoked, and this reply "
            "must not be used as financial advice."
        )

        elapsed_seconds = round(time.perf_counter() - request_start_time, 6)

        return LLMGenerationResult(
            content=mock_reply_text,
            model_id=self._model_id,
            provider=self.provider_name,
            is_mock=True,
            finish_reason="stop",
            was_truncated=False,
            latency_seconds=elapsed_seconds,
            token_usage=LLMTokenUsage(
                input_tokens=0,
                completion_tokens=0,
                total_tokens=0,
            ),
            tool_calls=(),
        )
