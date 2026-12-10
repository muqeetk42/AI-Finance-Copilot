"""Offline mock LLM provider supporting both single-turn and multi-turn testing.

Used explicitly when `LLM_PROVIDER=mock` and during offline automated tests.
Never invoked as a silent fallback when a live provider such as Groq fails.
"""

from collections.abc import Sequence
import time

from app.llm.base import (
    BaseLLMProvider,
    LLMGenerationResult,
    LLMMessage,
    LLMTokenUsage,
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
        )
