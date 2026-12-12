"""Chat orchestration service connecting validated multi-turn requests to the LLM and tools.

Design principles (Phase 3.4B):
- Keeps HTTP routes completely decoupled from provider SDKs, tool registries,
  context windowing, and system prompts.
- Integrates `FinancialToolOrchestrator` behind the configurable
  `ENABLE_FINANCIAL_TOOLS` feature flag (enabled by default in local development)
  without duplicating any orchestration logic or calculator math.
- Enforces configurable turn count (`llm_max_history_turns`) and total context
  character (`llm_max_context_chars`) limits while preserving chronological order
  and preventing duplication of the latest user message.
- Re-raises Round-1 upstream provider errors (rate limits, timeouts, auth,
  network, model unavailable, empty responses) as typed `LLMProviderError`
  subclasses so `/chat` returns exact HTTP 429/502/503/504 responses, while
  preserving deterministic calculator outputs + deterministic fallback summaries
  whenever Round-2 explanation fails after a calculator succeeds.
- Never silently falls back from Groq to mock.
"""

from collections.abc import Sequence
from datetime import datetime, timezone
import logging

from app.core.config import (
    FINANCIAL_SAFETY_DISCLAIMER,
    ApplicationSettings,
    application_settings,
)
from app.core.prompts import (
    FINANCIAL_COPILOT_SYSTEM_PROMPT,
    FINANCIAL_COPILOT_TOOL_SYSTEM_PROMPT,
)
from app.llm.base import (
    BaseLLMProvider,
    LLMAuthenticationError,
    LLMConfigurationError,
    LLMEmptyResponseError,
    LLMMessage,
    LLMModelUnavailableError,
    LLMNetworkError,
    LLMProviderError,
    LLMRateLimitError,
    LLMTimeoutError,
    LLMToolCallError,
    LLMUnexpectedError,
)
from app.llm.factory import create_llm_provider
from app.schemas.chat import (
    ChatCalculationItem,
    ChatResponse,
    ConversationHistoryMessage,
    ExplanationSource,
    ExplanationStatus,
    HealthResponse,
    TokenUsageResponse,
)
from app.services.tool_orchestrator import (
    ExecutedToolCallRecord,
    FinancialToolOrchestrator,
    OrchestrationErrorDetail,
    OrchestrationStatus,
    ToolOrchestrationResult,
)
from app.tools.dispatcher import ToolDispatcher
from app.tools.models import ToolExecutionStatus
from app.tools.registry import ToolRegistry

logger = logging.getLogger("finance_copilot.service.chat")

# Clear user-facing warning attached whenever `finish_reason == "length"`.
TRUNCATION_NOTICE_TEXT: str = (
    "This response reached the maximum completion length and may be incomplete. "
    "Try asking a narrower follow-up question for any remaining details."
)


def _to_chat_calculation_item(record: ExecutedToolCallRecord) -> ChatCalculationItem:
    """Convert an orchestrator tool-call record into the public API calculation schema."""
    execution = record.execution
    return ChatCalculationItem(
        tool_call_id=record.tool_call_id,
        tool_name=record.tool_name,
        status=execution.status,
        source=execution.source,
        validated_inputs=execution.validated_inputs,
        result=execution.result,
        assumptions=list(execution.assumptions),
        rounding_convention=execution.rounding_convention,
        error=execution.error,
    )


def _raise_provider_error_from_round_1_failure(
    error_detail: OrchestrationErrorDetail,
) -> None:
    """Re-raise sanitized Round-1 upstream provider errors with exact HTTP status mapping."""
    code = error_detail.code
    message = error_detail.message

    if code == "authentication_error":
        raise LLMAuthenticationError(message)
    if code == "configuration_error":
        raise LLMConfigurationError(message)
    if code == "rate_limit_exceeded":
        raise LLMRateLimitError(message)
    if code == "request_timeout":
        raise LLMTimeoutError(message)
    if code == "network_error":
        raise LLMNetworkError(message)
    if code == "model_unavailable":
        raise LLMModelUnavailableError(message)
    if code == "empty_response":
        raise LLMEmptyResponseError(message)
    if code in {
        "tool_call_error",
        "provider_schema_rejected",
        "provider_tool_use_failed",
        "malformed_tool_call_response",
    }:
        raise LLMToolCallError(message, error_code=code)
    raise LLMUnexpectedError(message)


class ChatService:
    """Provider-agnostic multi-turn chat service with optional bounded financial tool calling."""

    def __init__(
        self,
        *,
        settings: ApplicationSettings | None = None,
        llm_provider: BaseLLMProvider | None = None,
        tool_registry: ToolRegistry | None = None,
        tool_dispatcher: ToolDispatcher | None = None,
    ) -> None:
        self._settings: ApplicationSettings = settings or application_settings
        self._llm_provider: BaseLLMProvider | None = llm_provider
        self._tool_registry: ToolRegistry | None = tool_registry
        self._tool_dispatcher: ToolDispatcher | None = tool_dispatcher
        self._tool_orchestrator: FinancialToolOrchestrator | None = None

    def _get_or_create_provider(self) -> BaseLLMProvider:
        """Return the active provider, creating it strictly from config if not yet built."""
        if self._llm_provider is None:
            # Never silently fall back to MockLLMProvider if Groq config is missing/invalid.
            self._llm_provider = create_llm_provider(self._settings)
        return self._llm_provider

    def _get_or_create_tool_orchestrator(self) -> FinancialToolOrchestrator:
        """Lazily initialize the bounded `FinancialToolOrchestrator` sharing the active provider."""
        if self._tool_orchestrator is None:
            provider = self._get_or_create_provider()
            self._tool_orchestrator = FinancialToolOrchestrator(
                llm_provider=provider,
                tool_registry=self._tool_registry,
                tool_dispatcher=self._tool_dispatcher,
                system_prompt=FINANCIAL_COPILOT_TOOL_SYSTEM_PROMPT,
                max_history_turns=self._settings.llm_max_history_turns,
                max_context_chars=self._settings.llm_max_context_chars,
                round_2_tool_schema_mode="invoked_only",
            )
        return self._tool_orchestrator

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
                break
            retained_newest_first.append(candidate_message)
            accumulated_chars += candidate_length

        # Step 4: Restore strict chronological order (oldest retained -> newest retained).
        retained_newest_first.reverse()
        return retained_newest_first

    def get_health_status(self) -> HealthResponse:
        """Report server status, live LLM readiness, and financial tool feature flag state."""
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
            financial_tools_enabled=self._settings.enable_financial_tools,
        )

    def _map_orchestration_to_chat_response(
        self,
        *,
        orchestration: ToolOrchestrationResult,
        context_messages_used: int,
    ) -> ChatResponse:
        """Translate `ToolOrchestrationResult` into backward-compatible `ChatResponse`."""
        successful_items = [
            _to_chat_calculation_item(record)
            for record in orchestration.successful_calculations
        ]
        failed_items = [
            _to_chat_calculation_item(record)
            for record in orchestration.tool_executions
            if record.execution.status == ToolExecutionStatus.ERROR
        ]

        # Re-raise pure upstream Round-1 provider errors (429/502/503/504) before any tool ran.
        if (
            orchestration.status == OrchestrationStatus.FAILED
            and orchestration.error is not None
            and orchestration.error.stage == "round_1_inference"
            and orchestration.error.code != "truncated_tool_call_response"
        ):
            _raise_provider_error_from_round_1_failure(orchestration.error)

        explanation_status: ExplanationStatus
        explanation_source: ExplanationSource
        explanation_notice: str | None = None
        truncation_notice: str | None = (
            TRUNCATION_NOTICE_TEXT if orchestration.was_truncated else None
        )
        reply_text: str

        if orchestration.is_mock:
            explanation_status = "mock"
            explanation_source = "mock"
            reply_text = orchestration.assistant_explanation or ""

        elif orchestration.status == OrchestrationStatus.PARTIAL_EXPLANATION_FAILED:
            # Calculator succeeded, but Round-2 AI explanation failed or lacked quota.
            explanation_status = "deterministic_fallback"
            explanation_source = "deterministic_formatter"
            reply_text = orchestration.deterministic_summary or ""
            explanation_notice = (
                orchestration.error.message
                if orchestration.error is not None
                else (
                    "Deterministic financial calculation(s) succeeded, but the AI explanation "
                    "could not be generated. Showing a deterministic calculator summary instead."
                )
            )

        elif orchestration.status == OrchestrationStatus.FAILED:
            # All calculator calls failed or tool-call contract failed — never substitute AI math.
            explanation_status = "failed"
            explanation_source = "none"
            failure_reason = (
                orchestration.error.message
                if orchestration.error is not None
                else "The requested financial calculation could not be completed."
            )
            explanation_notice = failure_reason
            reply_text = (
                f"{failure_reason} No unverified estimate was substituted. "
                "Please verify your numbers or provide all required details and try again."
            )

        elif orchestration.was_truncated:
            explanation_status = "ai_truncated"
            explanation_source = "llm"
            reply_text = orchestration.assistant_explanation or ""
            if successful_items:
                explanation_notice = (
                    "The AI explanation reached the completion length limit and may be incomplete. "
                    "Complete deterministic calculator results and a deterministic summary are "
                    "included alongside this response."
                )
            elif failed_items:
                explanation_notice = (
                    "One or more requested calculations could not be completed; see failure details."
                )

        else:
            explanation_status = "ai_generated"
            explanation_source = "llm"
            reply_text = orchestration.assistant_explanation or ""
            if failed_items:
                explanation_notice = (
                    f"{len(failed_items)} requested calculation(s) could not be completed and "
                    "were not replaced with unverified arithmetic."
                )

        return ChatResponse(
            reply=reply_text,
            is_mock=orchestration.is_mock,
            disclaimer=FINANCIAL_SAFETY_DISCLAIMER,
            timestamp=datetime.now(timezone.utc),
            provider=orchestration.provider,
            model=orchestration.model_id,
            finish_reason=orchestration.finish_reason,
            was_truncated=orchestration.was_truncated,
            truncation_notice=truncation_notice,
            latency_seconds=orchestration.total_latency_seconds,
            usage=TokenUsageResponse(
                input_tokens=orchestration.token_usage.input_tokens,
                completion_tokens=orchestration.token_usage.completion_tokens,
                total_tokens=orchestration.token_usage.total_tokens,
            ),
            context_messages_used=context_messages_used,
            tools_enabled=True,
            orchestration_status=orchestration.status.value,
            calculations=successful_items,
            failed_tool_calls=failed_items,
            explanation_status=explanation_status,
            explanation_source=explanation_source,
            explanation_notice=explanation_notice,
            explanation_is_verified=False,
            inputs_are_verified=False,
            deterministic_summary=orchestration.deterministic_summary,
            inference_request_count=orchestration.inference_request_count,
            tool_rounds_executed=orchestration.tool_rounds_executed,
            rate_limit_info=orchestration.rate_limit_info,
        )

    async def generate_chat_response(
        self,
        user_message: str,
        conversation_history: Sequence[ConversationHistoryMessage] = (),
    ) -> ChatResponse:
        """Generate a validated ChatResponse using bounded multi-turn context and optional tools."""
        prepared_history = self.prepare_context_history(
            user_message=user_message,
            raw_history=conversation_history,
        )

        # Path A: Financial tools enabled (Phase 3.4B default) -> delegate to FinancialToolOrchestrator.
        if self._settings.enable_financial_tools:
            orchestrator = self._get_or_create_tool_orchestrator()
            orchestration_result = await orchestrator.run(
                user_message=user_message,
                conversation_history=prepared_history,
            )

            chat_response = self._map_orchestration_to_chat_response(
                orchestration=orchestration_result,
                context_messages_used=len(prepared_history),
            )

            logger.info(
                "Tool-enabled chat turn finished | provider=%s model=%s is_mock=%s "
                "status=%s calcs=%d failed_tools=%d requests=%d context_messages=%d "
                "latency=%.3fs tokens=%d/%d/%d finish_reason=%s truncated=%s",
                chat_response.provider,
                chat_response.model,
                chat_response.is_mock,
                chat_response.orchestration_status,
                len(chat_response.calculations),
                len(chat_response.failed_tool_calls),
                chat_response.inference_request_count,
                len(prepared_history),
                chat_response.latency_seconds or 0.0,
                chat_response.usage.input_tokens if chat_response.usage else 0,
                chat_response.usage.completion_tokens if chat_response.usage else 0,
                chat_response.usage.total_tokens if chat_response.usage else 0,
                chat_response.finish_reason,
                chat_response.was_truncated,
            )
            return chat_response

        # Path B: Financial tools disabled (`ENABLE_FINANCIAL_TOOLS=false`) -> Phase 2.4 direct mode.
        provider = self._get_or_create_provider()
        generation_result = await provider.generate_response(
            user_message=user_message,
            system_prompt=FINANCIAL_COPILOT_SYSTEM_PROMPT,
            conversation_history=prepared_history,
        )

        logger.info(
            "Direct chat completion succeeded (tools disabled) | provider=%s model=%s "
            "is_mock=%s context_messages=%d latency=%.3fs tokens=%d/%d/%d finish_reason=%s truncated=%s",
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
        direct_status: ExplanationStatus = (
            "mock"
            if generation_result.is_mock
            else ("ai_truncated" if generation_result.was_truncated else "ai_generated")
        )
        direct_source: ExplanationSource = "mock" if generation_result.is_mock else "llm"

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
            tools_enabled=False,
            orchestration_status="tools_disabled",
            calculations=[],
            failed_tool_calls=[],
            explanation_status=direct_status,
            explanation_source=direct_source,
            explanation_notice=None,
            explanation_is_verified=False,
            inputs_are_verified=False,
            deterministic_summary=None,
            inference_request_count=1,
            tool_rounds_executed=0,
            rate_limit_info=None,
        )

    async def close(self) -> None:
        """Release underlying async provider HTTP resources cleanly on shutdown."""
        if self._llm_provider is not None:
            await self._llm_provider.close()
