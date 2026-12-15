"""Standalone bounded native tool-calling orchestrator for Finance Copilot (Phase 3.4A).

Coordinates Groq/GPT-OSS 120B (via the provider-independent `BaseLLMProvider`
interface) with our five deterministic Python calculators (via `ToolRegistry`,
`ToolDispatcher`, and `formatter`) under strict, application-enforced bounds.

Phase 3.4A Optimizations & Reliability Upgrades:
- Round 2 sends ONLY the invoked tool schema(s) paired with `tool_choice="none"`
  (Groq's documented compatible pattern for `openai/gpt-oss-120b`), eliminating
  unused tool schema overhead while preserving full tool-call ID linkage.
- Round 2 sends compact, non-redundant exact-Decimal tool result payloads to
  save input tokens while retaining full `ToolExecutionResult` provenance in
  the backend `ToolOrchestrationResult`.
- Integrates the provider-independent deterministic formatter whenever a
  calculator succeeds but Round 2 fails, is truncated, or cannot run within
  reported rate-limit quota — preserving exact numeric outputs while keeping
  `explanation_is_verified=False` and `inputs_are_verified=False`.
- Captures sanitized provider rate-limit header telemetry (`rate_limit_info`)
  and skips avoidable Round-2 calls when remaining token/request quota is
  known to be insufficient.
"""

from collections.abc import Mapping, Sequence
from enum import Enum
import json
import logging
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.core.prompts import FINANCIAL_COPILOT_TOOL_SYSTEM_PROMPT
from app.finance.currency import (
    CurrencyContext,
    resolve_currency_for_calculation,
)
from app.finance.explanation_verifier import (
    ExplanationVerificationStatus,
    detect_false_calculator_execution_claim,
    verify_calculator_explanation,
)
from app.llm.base import (
    ALLOWED_CLIENT_HISTORY_ROLES,
    BaseLLMProvider,
    LLMMessage,
    LLMProviderError,
    LLMRateLimitInfo,
    LLMTokenUsage,
    LLMToolCall,
    LLMToolConversationMessage,
)
from app.tools.dispatcher import ToolDispatcher
from app.tools.financial_tools import (
    create_financial_tool_dispatcher,
    create_financial_tool_registry,
)
from app.tools.formatter import format_successful_tool_results
from app.tools.models import ToolExecutionResult, ToolExecutionStatus
from app.tools.registry import ToolRegistry

logger = logging.getLogger("finance_copilot.service.tool_orchestrator")

# Hard Phase 3.3/3.4A application-enforced orchestration ceilings.
HARD_MAX_INFERENCE_REQUESTS: int = 2
HARD_MAX_TOOL_ROUNDS: int = 1
HARD_MAX_TOOL_CALLS_PER_ROUND: int = 3

# Input and context ceilings aligned with Phase 2.4 stateless multi-turn bounds.
MAX_USER_MESSAGE_LENGTH: int = 2000
DEFAULT_MAX_HISTORY_TURNS: int = 5
DEFAULT_MAX_CONTEXT_CHARS: int = 8000

# Conservative completion-token safety buffer when checking whether reported
# `remaining_tokens` is sufficient to execute Round 2 cleanly without triggering HTTP 429.
DEFAULT_MIN_ROUND_2_COMPLETION_HEADROOM: int = 350

# Round-2 provider tool schema strategy:
# - "invoked_only" (default): send ONLY the distinct tool schema(s) actually invoked
#   in Round 1 alongside `tool_choice="none"` (documented Groq-compatible mode).
# - "none": omit `tools` and `tool_choice` on Round 2 (experimental).
# - "all": send all registered schemas with `tool_choice="none"` (Phase 3.3 baseline).
Round2SchemaMode = Literal["invoked_only", "none", "all"]

# Fields inside calculator `result` dicts that simply echo `validated_inputs` or
# carry long static boilerplate — omitted from the compact Round-2 LLM payload
# (while always retained in full inside `ToolOrchestrationResult`).
_REDUNDANT_LLM_RESULT_KEYS: frozenset[str] = frozenset(
    {
        "initial_principal",
        "initial_investment",
        "monthly_contribution",
        "loan_principal",
        "essential_monthly_expenses",
        "target_months",
        "existing_savings",
        "monthly_savings_contribution",
        "target_amount",
        "duration_years",
        "duration_months",
        "months",
        "compounding_frequency",
        "contribution_timing",
        "nominal_annual_rate_percent",
        "nominal_annual_return_rate_percent",
        "rounding_convention",
    }
)


class OrchestrationStatus(str, Enum):
    """Explicit lifecycle outcome returned by `FinancialToolOrchestrator.run()`."""

    COMPLETED_DIRECT = "completed_direct"
    COMPLETED_WITH_TOOLS = "completed_with_tools"
    PARTIAL_EXPLANATION_FAILED = "partial_explanation_failed"
    FAILED = "failed"


class OrchestrationErrorDetail(BaseModel):
    """Sanitized, structured error details without secrets, raw SDK traces, or reasoning."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    code: str = Field(
        ...,
        description="Stable machine-readable error classification code.",
    )
    message: str = Field(
        ...,
        description="Clean, human-readable error explanation safe to surface in logs or UI.",
    )
    stage: Literal[
        "input_validation",
        "round_1_inference",
        "tool_dispatch",
        "round_2_explanation",
    ] = Field(
        ...,
        description="Exact orchestration stage where the failure occurred.",
    )


class ExecutedToolCallRecord(BaseModel):
    """Links a single LLM-requested tool call to its deterministic `ToolDispatcher` result."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    tool_call_id: str = Field(
        ...,
        description="Exact provider-supplied tool_call_id linking request and tool result.",
    )
    tool_name: str = Field(
        ...,
        description="Tool name requested by the LLM.",
    )
    raw_arguments_json: str = Field(
        ...,
        description="Raw JSON argument string emitted by the LLM before server-side parsing.",
    )
    execution: ToolExecutionResult = Field(
        ...,
        description="Structured deterministic result or sanitized error returned by ToolDispatcher.",
    )


class AggregateTokenUsage(BaseModel):
    """Cumulative token consumption aggregated across all inference requests in one run."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    input_tokens: int = Field(default=0, ge=0)
    completion_tokens: int = Field(default=0, ge=0)
    total_tokens: int = Field(default=0, ge=0)


class RateLimitSnapshot(BaseModel):
    """Sanitized provider rate-limit header snapshot returned alongside orchestration results."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    limit_requests: int | None = None
    remaining_requests: int | None = None
    limit_tokens: int | None = None
    remaining_tokens: int | None = None
    reset_requests: str | None = None
    reset_requests_seconds: float | None = None
    reset_tokens: str | None = None
    reset_tokens_seconds: float | None = None
    retry_after_seconds: float | None = None


class ToolOrchestrationResult(BaseModel):
    """Provider-independent result envelope separating deterministic math from AI prose."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    status: OrchestrationStatus = Field(
        ...,
        description="Overall execution outcome of the bounded orchestration workflow.",
    )
    assistant_explanation: str | None = Field(
        default=None,
        description=(
            "Final AI-generated natural-language explanation, kept strictly separate from "
            "deterministic calculator outputs (None when explanation was not produced or failed)."
        ),
    )
    deterministic_summary: str | None = Field(
        default=None,
        description=(
            "Deterministic Python-formatted calculator summary generated without an LLM when "
            "a calculator succeeds but Round-2 explanation fails, is truncated, or is skipped "
            "due to insufficient quota."
        ),
    )
    explanation_is_verified: Literal[False] = Field(
        default=False,
        description=(
            "Always False: AI-generated prose is never marked verified merely because a "
            "deterministic calculator ran; inspect `successful_calculations` for deterministic math."
        ),
    )
    inputs_are_verified: Literal[False] = Field(
        default=False,
        description=(
            "Always False: LLM-extracted parameters are validated for schema/bounds only, "
            "never independently verified against the user's real-world financial records."
        ),
    )
    tool_calls_requested: int = Field(
        default=0,
        ge=0,
        description="Total number of native tool calls requested by the model in Round 1.",
    )
    tool_executions: list[ExecutedToolCallRecord] = Field(
        default_factory=list,
        description="All dispatched tool calls (both successful and failed) in execution order.",
    )
    successful_calculations: list[ExecutedToolCallRecord] = Field(
        default_factory=list,
        description=(
            "Only tool executions confirmed as status='success' by ToolDispatcher — "
            "established strictly from dispatcher output, never from LLM text claims."
        ),
    )
    validated_tool_inputs: dict[str, dict[str, Any]] = Field(
        default_factory=dict,
        description="Map of tool_call_id -> validated Decimal-string inputs for successful calls.",
    )
    assumptions: list[str] = Field(
        default_factory=list,
        description="Deduplicated mathematical assumptions collected from successful calculators.",
    )
    rounding_conventions: list[str] = Field(
        default_factory=list,
        description="Deduplicated rounding conventions collected from successful calculators.",
    )
    provider: str = Field(
        ...,
        description="Identifier of the LLM provider executed (e.g., 'groq' or 'mock').",
    )
    model_id: str = Field(
        ...,
        description="Model identifier served by the LLM provider.",
    )
    is_mock: bool = Field(
        ...,
        description="True only when executed against the offline mock provider.",
    )
    inference_request_count: int = Field(
        default=0,
        ge=0,
        description="Exact number of LLM inference requests issued during this orchestration run.",
    )
    tool_rounds_executed: int = Field(
        default=0,
        ge=0,
        description="Number of local tool-execution rounds performed (0 or 1).",
    )
    finish_reason: str = Field(
        default="unknown",
        description="Finish reason reported by the final completed inference call.",
    )
    was_truncated: bool = Field(
        default=False,
        description="True if any completed inference response hit finish_reason='length'.",
    )
    token_usage: AggregateTokenUsage = Field(
        default_factory=AggregateTokenUsage,
        description="Aggregate token usage summed across Round 1 and Round 2 inference calls.",
    )
    total_latency_seconds: float = Field(
        default=0.0,
        ge=0.0,
        description="Aggregate inference latency in seconds across all LLM requests.",
    )
    rate_limit_info: RateLimitSnapshot | None = Field(
        default=None,
        description="Latest sanitized rate-limit header snapshot captured from the provider.",
    )
    explanation_verification_status: ExplanationVerificationStatus = Field(
        default=ExplanationVerificationStatus.NOT_APPLICABLE,
        description=(
            "Explicit deterministic verification status for calculator-backed or direct "
            "explanations (never conflated with universal semantic certification)."
        ),
    )
    explanation_verification_issues: list[str] = Field(
        default_factory=list,
        description="Sanitized human-readable discrepancies detected during explanation verification.",
    )
    error: OrchestrationErrorDetail | None = Field(
        default=None,
        description="Sanitized structured error details populated on FAILED or PARTIAL outcomes.",
    )

    @property
    def has_successful_calculation(self) -> bool:
        """True only when at least one deterministic calculator execution actually succeeded."""
        return len(self.successful_calculations) > 0


def _to_rate_limit_snapshot(
    info: LLMRateLimitInfo | None,
) -> RateLimitSnapshot | None:
    """Convert an immutable `LLMRateLimitInfo` dataclass into a Pydantic snapshot."""
    if info is None or not info.has_any_data:
        return None
    return RateLimitSnapshot(
        limit_requests=info.limit_requests,
        remaining_requests=info.remaining_requests,
        limit_tokens=info.limit_tokens,
        remaining_tokens=info.remaining_tokens,
        reset_requests=info.reset_requests,
        reset_requests_seconds=info.reset_requests_seconds,
        reset_tokens=info.reset_tokens,
        reset_tokens_seconds=info.reset_tokens_seconds,
        retry_after_seconds=info.retry_after_seconds,
    )


def _merge_token_usage(
    existing_usage: AggregateTokenUsage,
    increment: LLMTokenUsage,
) -> AggregateTokenUsage:
    """Accumulate input, completion, and total token counts across inference requests."""
    return AggregateTokenUsage(
        input_tokens=existing_usage.input_tokens + max(0, increment.input_tokens),
        completion_tokens=existing_usage.completion_tokens + max(0, increment.completion_tokens),
        total_tokens=existing_usage.total_tokens + max(0, increment.total_tokens),
    )


def _deduplicate_preserving_order(items: Sequence[str]) -> list[str]:
    """Deduplicate strings while preserving deterministic first-seen ordering."""
    seen: set[str] = set()
    unique_items: list[str] = []
    for item in items:
        if item and item not in seen:
            seen.add(item)
            unique_items.append(item)
    return unique_items


def _serialize_tool_result_for_llm(record: ExecutedToolCallRecord) -> str:
    """Serialize a compact, exact-Decimal JSON payload for the Round-2 `role='tool'` message.

    Token Optimization Strategy (Phase 3.4A):
    - Omits echoed input keys inside `result` (already present once in `inputs`)
      and long static rounding boilerplate while preserving every computed exact
      Decimal output, EAR, boolean flag, and concise assumptions.
    - Full `ToolExecutionResult` objects remain completely preserved inside the
      backend `ToolOrchestrationResult`.
    """
    execution = record.execution
    if execution.status == ToolExecutionStatus.SUCCESS and execution.result is not None:
        compact_outputs: dict[str, Any] = {
            key: value
            for key, value in execution.result.items()
            if key not in _REDUNDANT_LLM_RESULT_KEYS and key != "assumptions"
        }
        minor_decimals = (
            execution.currency.minor_unit_decimals
            if execution.currency is not None
            else 2
        )
        payload: dict[str, Any] = {
            "tool": execution.tool_name,
            "status": execution.status.value,
            "inputs": execution.validated_inputs,
            "result": compact_outputs,
            "assumptions": execution.assumptions,
            "rounding": f"64-digit Decimal internally; {minor_decimals}dp ROUND_HALF_UP",
        }
        if execution.currency is not None:
            payload["currency"] = {
                "code": execution.currency.code,
                "label": execution.currency.display_label,
                "status": execution.currency.resolution_status.value,
                "minor_unit_decimals": execution.currency.minor_unit_decimals,
            }
    else:
        payload = {
            "tool": execution.tool_name,
            "status": execution.status.value,
            "error": (
                {
                    "code": execution.error.code,
                    "message": execution.error.message,
                }
                if execution.error
                else None
            ),
            "instruction": (
                "Do NOT substitute manual or mental arithmetic for this failed "
                "calculation; clearly report why it could not be computed."
            ),
        }
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))


def _estimate_round_2_required_tokens(
    *,
    system_prompt: str,
    round_2_messages: Sequence[LLMToolConversationMessage],
    round_2_tools: Sequence[dict[str, Any]],
    completion_headroom: int,
) -> int:
    """Conservatively estimate total tokens required for Round 2 from serialized byte/char size."""
    total_chars = len(system_prompt)
    for message in round_2_messages:
        if message.content:
            total_chars += len(message.content)
        for tc in message.tool_calls:
            total_chars += len(tc.tool_name) + len(tc.raw_arguments_json) + 40
    if round_2_tools:
        total_chars += len(json.dumps(round_2_tools, separators=(",", ":")))
    # Approximate 3.5 chars/token (conservative upper estimate) + completion buffer.
    estimated_input_tokens = int(total_chars / 3.5) + 120
    return estimated_input_tokens + completion_headroom


class FinancialToolOrchestrator:
    """Standalone bounded orchestrator bridging `BaseLLMProvider` and deterministic calculators."""

    def __init__(
        self,
        *,
        llm_provider: BaseLLMProvider,
        tool_registry: ToolRegistry | None = None,
        tool_dispatcher: ToolDispatcher | None = None,
        system_prompt: str = FINANCIAL_COPILOT_TOOL_SYSTEM_PROMPT,
        max_inference_requests: int = HARD_MAX_INFERENCE_REQUESTS,
        max_tool_rounds: int = HARD_MAX_TOOL_ROUNDS,
        max_tool_calls_per_round: int = HARD_MAX_TOOL_CALLS_PER_ROUND,
        max_history_turns: int = DEFAULT_MAX_HISTORY_TURNS,
        max_context_chars: int = DEFAULT_MAX_CONTEXT_CHARS,
        round_2_tool_schema_mode: Round2SchemaMode = "invoked_only",
        min_round_2_completion_headroom: int = DEFAULT_MIN_ROUND_2_COMPLETION_HEADROOM,
    ) -> None:
        # Enforce hard safety ceilings in application code so misconfiguration cannot create loops.
        if not (1 <= max_inference_requests <= HARD_MAX_INFERENCE_REQUESTS):
            raise ValueError(
                f"max_inference_requests must be between 1 and {HARD_MAX_INFERENCE_REQUESTS}."
            )
        if not (0 <= max_tool_rounds <= HARD_MAX_TOOL_ROUNDS):
            raise ValueError(
                f"max_tool_rounds must be between 0 and {HARD_MAX_TOOL_ROUNDS}."
            )
        if not (1 <= max_tool_calls_per_round <= HARD_MAX_TOOL_CALLS_PER_ROUND):
            raise ValueError(
                f"max_tool_calls_per_round must be between 1 and {HARD_MAX_TOOL_CALLS_PER_ROUND}."
            )
        if round_2_tool_schema_mode not in ("invoked_only", "none", "all"):
            raise ValueError(
                f"Unsupported round_2_tool_schema_mode '{round_2_tool_schema_mode}'."
            )

        self._provider: BaseLLMProvider = llm_provider
        self._registry: ToolRegistry = (
            tool_registry if tool_registry is not None else create_financial_tool_registry()
        )
        self._dispatcher: ToolDispatcher = (
            tool_dispatcher
            if tool_dispatcher is not None
            else create_financial_tool_dispatcher(registry=self._registry)
        )
        self._system_prompt: str = system_prompt
        self._max_inference_requests: int = max_inference_requests
        self._max_tool_rounds: int = max_tool_rounds
        self._max_tool_calls_per_round: int = max_tool_calls_per_round
        self._max_history_turns: int = max(0, max_history_turns)
        self._max_context_chars: int = max(500, max_context_chars)
        self._round_2_tool_schema_mode: Round2SchemaMode = round_2_tool_schema_mode
        self._min_round_2_completion_headroom: int = max(0, min_round_2_completion_headroom)

    @property
    def registry(self) -> ToolRegistry:
        """Public read-only accessor for the registered deterministic tool catalog."""
        return self._registry

    @property
    def dispatcher(self) -> ToolDispatcher:
        """Public read-only accessor for the validated tool dispatcher."""
        return self._dispatcher

    def with_limits(
        self,
        *,
        max_inference_requests: int | None = None,
        max_tool_rounds: int | None = None,
        max_tool_calls_per_round: int | None = None,
    ) -> "FinancialToolOrchestrator":
        """Create a scoped orchestrator clone preserving all configured prompts and bounds.

        Prevents callers (such as `FinancialQueryService` on COMBINED routes) from touching
        private attributes or silently dropping `system_prompt`, `max_history_turns`,
        `max_context_chars`, `round_2_tool_schema_mode`, or quota headroom settings.
        """
        effective_max_requests = (
            min(self._max_inference_requests, max_inference_requests)
            if max_inference_requests is not None
            else self._max_inference_requests
        )
        effective_max_rounds = (
            min(self._max_tool_rounds, max_tool_rounds)
            if max_tool_rounds is not None
            else self._max_tool_rounds
        )
        effective_max_calls = (
            min(self._max_tool_calls_per_round, max_tool_calls_per_round)
            if max_tool_calls_per_round is not None
            else self._max_tool_calls_per_round
        )
        return FinancialToolOrchestrator(
            llm_provider=self._provider,
            tool_registry=self._registry,
            tool_dispatcher=self._dispatcher,
            system_prompt=self._system_prompt,
            max_inference_requests=effective_max_requests,
            max_tool_rounds=effective_max_rounds,
            max_tool_calls_per_round=effective_max_calls,
            max_history_turns=self._max_history_turns,
            max_context_chars=self._max_context_chars,
            round_2_tool_schema_mode=self._round_2_tool_schema_mode,
            min_round_2_completion_headroom=self._min_round_2_completion_headroom,
        )

    def _validate_and_prepare_history(
        self,
        *,
        user_message: str,
        raw_history: Sequence[LLMMessage | Mapping[str, Any] | Any],
    ) -> list[LLMToolConversationMessage]:
        """Validate, sanitize, deduplicate, and bound prior conversation history.

        Security Boundary:
        - Accepts ONLY `user` and `assistant` messages from callers.
        - Rejects `system`, `developer`, `tool`, `function`, or any unknown role
          with `ValueError` so client-supplied tool outputs can never be trusted.
        """
        max_history_messages = self._max_history_turns * 2
        cleaned_history: list[LLMToolConversationMessage] = []

        for item in raw_history:
            if isinstance(item, Mapping):
                raw_role = item.get("role")
                raw_content = item.get("content")
            else:
                raw_role = getattr(item, "role", None)
                raw_content = getattr(item, "content", None)

            if not isinstance(raw_role, str) or raw_role not in ALLOWED_CLIENT_HISTORY_ROLES:
                raise ValueError(
                    f"Conversation context contains unauthorized role '{raw_role}'. "
                    "Only 'user' and 'assistant' roles are permitted."
                )

            if not isinstance(raw_content, str) or not raw_content.strip():
                raise ValueError("Conversation context messages must contain non-empty text.")

            cleaned_history.append(
                LLMToolConversationMessage(
                    role=raw_role,  # type: ignore[arg-type]
                    content=raw_content.strip(),
                )
            )

        if max_history_messages <= 0 or not cleaned_history:
            return []

        # Avoid duplicating the latest user prompt if already present at the tail of history.
        cleaned_user_message = user_message.strip()
        while (
            cleaned_history
            and cleaned_history[-1].role == "user"
            and cleaned_history[-1].content == cleaned_user_message
        ):
            cleaned_history.pop()

        # Trim oldest turns first to stay within both turn count and character ceilings.
        remaining_char_budget = max(0, self._max_context_chars - len(cleaned_user_message))
        retained_newest_first: list[LLMToolConversationMessage] = []
        accumulated_chars = 0

        for candidate in reversed(cleaned_history):
            if len(retained_newest_first) >= max_history_messages:
                break
            candidate_length = len(candidate.content or "")
            if accumulated_chars + candidate_length > remaining_char_budget:
                break
            retained_newest_first.append(candidate)
            accumulated_chars += candidate_length

        retained_newest_first.reverse()
        return retained_newest_first

    def _collect_provenance_from_successes(
        self,
        successful_records: Sequence[ExecutedToolCallRecord],
    ) -> tuple[dict[str, dict[str, Any]], list[str], list[str]]:
        """Extract validated inputs, deduplicated assumptions, and rounding conventions."""
        validated_inputs_map: dict[str, dict[str, Any]] = {}
        all_assumptions: list[str] = []
        all_rounding_conventions: list[str] = []

        for record in successful_records:
            if record.execution.validated_inputs is not None:
                validated_inputs_map[record.tool_call_id] = record.execution.validated_inputs
            all_assumptions.extend(record.execution.assumptions)
            if record.execution.rounding_convention:
                all_rounding_conventions.append(record.execution.rounding_convention)

        return (
            validated_inputs_map,
            _deduplicate_preserving_order(all_assumptions),
            _deduplicate_preserving_order(all_rounding_conventions),
        )

    def _select_round_2_tools_and_choice(
        self,
        *,
        exported_tool_schemas: Sequence[dict[str, Any]],
        requested_tool_calls: Sequence[LLMToolCall],
    ) -> tuple[list[dict[str, Any]], Literal["none"] | None]:
        """Select compact Round-2 tool schemas according to `round_2_tool_schema_mode`."""
        if self._round_2_tool_schema_mode == "none":
            return [], None

        if self._round_2_tool_schema_mode == "all":
            return list(exported_tool_schemas), "none"

        # Default ("invoked_only"): include ONLY distinct schemas actually invoked in Round 1
        # alongside `tool_choice="none"` (documented Groq-compatible mode for GPT-OSS 120B).
        invoked_tool_names = {tool_call.tool_name for tool_call in requested_tool_calls}
        invoked_schemas = [
            schema
            for schema in exported_tool_schemas
            if schema.get("function", {}).get("name") in invoked_tool_names
        ]
        return invoked_schemas, ("none" if invoked_schemas else None)

    def _build_deterministic_summary(
        self,
        successful_records: Sequence[ExecutedToolCallRecord],
    ) -> str | None:
        """Format successful deterministic calculations via our provider-independent formatter."""
        return format_successful_tool_results(
            [record.execution for record in successful_records]
        )

    async def run(
        self,
        user_message: str,
        *,
        conversation_history: Sequence[LLMMessage | Mapping[str, Any] | Any] = (),
        currency_context: CurrencyContext | None = None,
        extra_system_context: str | None = None,
        supplemental_profile_text: str | None = None,
    ) -> ToolOrchestrationResult:
        """Execute one bounded native tool-calling query (at most 2 LLM calls, 1 tool round)."""
        provider_name = self._provider.provider_name
        default_model_id = self._provider.model_id
        is_mock = self._provider.is_mock

        # ------------------------------------------------------------------
        # Step 1: Validate user message and untrusted conversation history
        # ------------------------------------------------------------------
        if not isinstance(user_message, str) or not user_message.strip():
            return ToolOrchestrationResult(
                status=OrchestrationStatus.FAILED,
                provider=provider_name,
                model_id=default_model_id,
                is_mock=is_mock,
                error=OrchestrationErrorDetail(
                    code="invalid_user_message",
                    message="User message must be a non-empty text string.",
                    stage="input_validation",
                ),
            )

        cleaned_user_message = user_message.strip()
        if len(cleaned_user_message) > MAX_USER_MESSAGE_LENGTH:
            return ToolOrchestrationResult(
                status=OrchestrationStatus.FAILED,
                provider=provider_name,
                model_id=default_model_id,
                is_mock=is_mock,
                error=OrchestrationErrorDetail(
                    code="invalid_user_message",
                    message=(
                        f"User message exceeds the maximum allowed length of "
                        f"{MAX_USER_MESSAGE_LENGTH} characters."
                    ),
                    stage="input_validation",
                ),
            )

        try:
            prepared_history = self._validate_and_prepare_history(
                user_message=cleaned_user_message,
                raw_history=conversation_history,
            )
        except ValueError as history_error:
            return ToolOrchestrationResult(
                status=OrchestrationStatus.FAILED,
                provider=provider_name,
                model_id=default_model_id,
                is_mock=is_mock,
                error=OrchestrationErrorDetail(
                    code="unauthorized_history_role",
                    message=str(history_error),
                    stage="input_validation",
                ),
            )

        # Retrieve the five registered function-tool schemas from our provider-independent registry.
        exported_tool_schemas = self._registry.export_all_function_tool_schemas()

        # Assemble internal chronological messages without duplicating the latest user prompt.
        internal_messages: list[LLMToolConversationMessage] = [
            *prepared_history,
            LLMToolConversationMessage(role="user", content=cleaned_user_message),
        ]
        effective_system_prompt = (
            f"{self._system_prompt}\n\n{extra_system_context.strip()}"
            if extra_system_context and extra_system_context.strip()
            else self._system_prompt
        )
        cleaned_supplemental_profile = (supplemental_profile_text or "").strip()

        aggregate_tokens = AggregateTokenUsage()
        total_latency_seconds = 0.0
        inference_request_count = 0

        # ------------------------------------------------------------------
        # Step 2: Round 1 inference with native tool_choice="auto"
        # ------------------------------------------------------------------
        inference_request_count += 1
        try:
            round_1_result = await self._provider.generate_with_tools(
                system_prompt=effective_system_prompt,
                messages=internal_messages,
                tools=exported_tool_schemas,
                tool_choice="auto",
            )
        except LLMProviderError as round_1_error:
            return ToolOrchestrationResult(
                status=OrchestrationStatus.FAILED,
                provider=provider_name,
                model_id=default_model_id,
                is_mock=is_mock,
                inference_request_count=inference_request_count,
                rate_limit_info=_to_rate_limit_snapshot(round_1_error.rate_limit_info),
                error=OrchestrationErrorDetail(
                    code=round_1_error.error_code,
                    message=round_1_error.public_message,
                    stage="round_1_inference",
                ),
            )

        served_model_id = round_1_result.model_id
        aggregate_tokens = _merge_token_usage(aggregate_tokens, round_1_result.token_usage)
        total_latency_seconds = round(total_latency_seconds + round_1_result.latency_seconds, 3)
        latest_rate_limit_snapshot = _to_rate_limit_snapshot(round_1_result.rate_limit_info)

        # ------------------------------------------------------------------
        # Step 3: Direct answer path (no tools requested by the model)
        # ------------------------------------------------------------------
        if not round_1_result.has_tool_calls:
            direct_content = round_1_result.content or ""
            false_claim_issue = detect_false_calculator_execution_claim(
                direct_content,
                has_successful_calculation=False,
            )
            if false_claim_issue is not None:
                logger.warning(
                    "Round-1 direct reply falsely claimed calculator execution without running a tool."
                )
                return ToolOrchestrationResult(
                    status=OrchestrationStatus.FAILED,
                    assistant_explanation=None,
                    tool_calls_requested=0,
                    tool_executions=[],
                    successful_calculations=[],
                    provider=round_1_result.provider,
                    model_id=served_model_id,
                    is_mock=round_1_result.is_mock,
                    inference_request_count=inference_request_count,
                    tool_rounds_executed=0,
                    finish_reason=round_1_result.finish_reason,
                    was_truncated=round_1_result.was_truncated,
                    token_usage=aggregate_tokens,
                    total_latency_seconds=total_latency_seconds,
                    rate_limit_info=latest_rate_limit_snapshot,
                    explanation_verification_status=ExplanationVerificationStatus.VERIFICATION_FAILED_FALLBACK_APPLIED,
                    explanation_verification_issues=[false_claim_issue.message],
                    error=OrchestrationErrorDetail(
                        code="unsupported_calculator_execution_claim",
                        message=(
                            "The AI response claimed a deterministic calculator was executed when "
                            "no calculator actually ran. The unverified explanation was discarded."
                        ),
                        stage="round_1_inference",
                    ),
                )

            return ToolOrchestrationResult(
                status=OrchestrationStatus.COMPLETED_DIRECT,
                assistant_explanation=round_1_result.content,
                tool_calls_requested=0,
                tool_executions=[],
                successful_calculations=[],
                provider=round_1_result.provider,
                model_id=served_model_id,
                is_mock=round_1_result.is_mock,
                inference_request_count=inference_request_count,
                tool_rounds_executed=0,
                finish_reason=round_1_result.finish_reason,
                was_truncated=round_1_result.was_truncated,
                token_usage=aggregate_tokens,
                total_latency_seconds=total_latency_seconds,
                rate_limit_info=latest_rate_limit_snapshot,
                explanation_verification_status=ExplanationVerificationStatus.NOT_APPLICABLE,
            )

        # ------------------------------------------------------------------
        # Step 4: Enforce strict tool-call safety and cardinality guards
        # ------------------------------------------------------------------
        requested_tool_calls: tuple[LLMToolCall, ...] = round_1_result.tool_calls
        requested_count = len(requested_tool_calls)

        # Guard A: Never execute tool arguments from a response cut off at max_completion_tokens.
        if round_1_result.was_truncated:
            return ToolOrchestrationResult(
                status=OrchestrationStatus.FAILED,
                tool_calls_requested=requested_count,
                provider=round_1_result.provider,
                model_id=served_model_id,
                is_mock=round_1_result.is_mock,
                inference_request_count=inference_request_count,
                tool_rounds_executed=0,
                finish_reason=round_1_result.finish_reason,
                was_truncated=True,
                token_usage=aggregate_tokens,
                total_latency_seconds=total_latency_seconds,
                rate_limit_info=latest_rate_limit_snapshot,
                error=OrchestrationErrorDetail(
                    code="truncated_tool_call_response",
                    message=(
                        "The AI model reached its completion token limit while generating tool "
                        "arguments, so no calculation was executed. Please try a narrower question."
                    ),
                    stage="round_1_inference",
                ),
            )

        # Guard B: Enforce max_tool_rounds bound programmatically.
        if self._max_tool_rounds < 1:
            return ToolOrchestrationResult(
                status=OrchestrationStatus.FAILED,
                tool_calls_requested=requested_count,
                provider=round_1_result.provider,
                model_id=served_model_id,
                is_mock=round_1_result.is_mock,
                inference_request_count=inference_request_count,
                tool_rounds_executed=0,
                finish_reason=round_1_result.finish_reason,
                was_truncated=round_1_result.was_truncated,
                token_usage=aggregate_tokens,
                total_latency_seconds=total_latency_seconds,
                rate_limit_info=latest_rate_limit_snapshot,
                error=OrchestrationErrorDetail(
                    code="tool_round_limit_exceeded",
                    message="Tool execution is disabled by the configured maximum tool round limit.",
                    stage="tool_dispatch",
                ),
            )

        # Guard C: Enforce max_tool_calls_per_round (hard cap of 3 calls per round).
        if requested_count > self._max_tool_calls_per_round:
            return ToolOrchestrationResult(
                status=OrchestrationStatus.FAILED,
                tool_calls_requested=requested_count,
                provider=round_1_result.provider,
                model_id=served_model_id,
                is_mock=round_1_result.is_mock,
                inference_request_count=inference_request_count,
                tool_rounds_executed=0,
                finish_reason=round_1_result.finish_reason,
                was_truncated=round_1_result.was_truncated,
                token_usage=aggregate_tokens,
                total_latency_seconds=total_latency_seconds,
                rate_limit_info=latest_rate_limit_snapshot,
                error=OrchestrationErrorDetail(
                    code="tool_call_limit_exceeded",
                    message=(
                        f"The AI model requested {requested_count} calculator calls in one round, "
                        f"exceeding the maximum limit of {self._max_tool_calls_per_round}."
                    ),
                    stage="tool_dispatch",
                ),
            )

        # Guard D: Detect duplicate tool_call_id values before executing anything.
        seen_call_ids: set[str] = set()
        duplicate_call_ids: list[str] = []
        for tool_call in requested_tool_calls:
            if tool_call.tool_call_id in seen_call_ids:
                duplicate_call_ids.append(tool_call.tool_call_id)
            seen_call_ids.add(tool_call.tool_call_id)

        if duplicate_call_ids:
            return ToolOrchestrationResult(
                status=OrchestrationStatus.FAILED,
                tool_calls_requested=requested_count,
                provider=round_1_result.provider,
                model_id=served_model_id,
                is_mock=round_1_result.is_mock,
                inference_request_count=inference_request_count,
                tool_rounds_executed=0,
                finish_reason=round_1_result.finish_reason,
                was_truncated=round_1_result.was_truncated,
                token_usage=aggregate_tokens,
                total_latency_seconds=total_latency_seconds,
                rate_limit_info=latest_rate_limit_snapshot,
                error=OrchestrationErrorDetail(
                    code="duplicate_tool_call_id",
                    message=(
                        "The AI model emitted duplicate tool_call_id values, so tool execution "
                        "was halted safely to preserve deterministic tool-result linkage."
                    ),
                    stage="tool_dispatch",
                ),
            )

        # Resolve structured backend currency context with strict scoped follow-up inheritance.
        # Local import avoids circular module load while reusing the router's exact topic boundary.
        from app.services.query_router import extract_same_topic_calc_user_turns

        same_topic_prior_turns, is_calc_follow_up = extract_same_topic_calc_user_turns(
            cleaned_user_message,
            prepared_history,
        )
        # Saved profile snippets participate as lower-priority context AFTER explicit
        # prompt values, allowing currency inheritance and input validation without override.
        profile_augmented_prior_turns = (
            [cleaned_supplemental_profile, *same_topic_prior_turns]
            if cleaned_supplemental_profile
            else same_topic_prior_turns
        )
        resolved_currency = (
            currency_context
            if currency_context is not None
            else resolve_currency_for_calculation(
                cleaned_user_message,
                same_topic_prior_user_texts=profile_augmented_prior_turns,
                allow_follow_up_inheritance=bool(
                    is_calc_follow_up or cleaned_supplemental_profile
                ),
            )
        )

        # ------------------------------------------------------------------
        # Step 5: Execute each requested tool through our validated ToolDispatcher
        # ------------------------------------------------------------------
        tool_rounds_executed = 1
        executed_records: list[ExecutedToolCallRecord] = []

        for tool_call in requested_tool_calls:
            dispatcher_result = self._dispatcher.dispatch(
                tool_call.tool_name,
                tool_call.raw_arguments_json,
                currency_context=resolved_currency,
                user_message=cleaned_user_message,
                same_topic_prior_user_texts=profile_augmented_prior_turns,
            )
            executed_records.append(
                ExecutedToolCallRecord(
                    tool_call_id=tool_call.tool_call_id,
                    tool_name=tool_call.tool_name,
                    raw_arguments_json=tool_call.raw_arguments_json,
                    execution=dispatcher_result,
                )
            )

        successful_records = [
            record
            for record in executed_records
            if record.execution.status == ToolExecutionStatus.SUCCESS
        ]

        # If EVERY requested tool call failed, halt safely instead of inviting LLM mental math.
        if not successful_records:
            first_error = executed_records[0].execution.error
            primary_error_code = first_error.code if first_error else "tool_execution_failed"
            primary_error_message = (
                first_error.message
                if first_error
                else "No requested financial calculator succeeded."
            )
            return ToolOrchestrationResult(
                status=OrchestrationStatus.FAILED,
                tool_calls_requested=requested_count,
                tool_executions=executed_records,
                successful_calculations=[],
                provider=round_1_result.provider,
                model_id=served_model_id,
                is_mock=round_1_result.is_mock,
                inference_request_count=inference_request_count,
                tool_rounds_executed=tool_rounds_executed,
                finish_reason=round_1_result.finish_reason,
                was_truncated=round_1_result.was_truncated,
                token_usage=aggregate_tokens,
                total_latency_seconds=total_latency_seconds,
                rate_limit_info=latest_rate_limit_snapshot,
                error=OrchestrationErrorDetail(
                    code=primary_error_code,
                    message=(
                        f"Deterministic calculator execution failed and was not replaced with "
                        f"LLM-estimated arithmetic: {primary_error_message}"
                    ),
                    stage="tool_dispatch",
                ),
            )

        validated_inputs_map, assumptions, rounding_conventions = (
            self._collect_provenance_from_successes(successful_records)
        )

        # ------------------------------------------------------------------
        # Step 6: Prepare compact Round-2 payload & check request/quota bounds
        # ------------------------------------------------------------------
        if inference_request_count >= self._max_inference_requests:
            return ToolOrchestrationResult(
                status=OrchestrationStatus.PARTIAL_EXPLANATION_FAILED,
                assistant_explanation=None,
                deterministic_summary=self._build_deterministic_summary(successful_records),
                tool_calls_requested=requested_count,
                tool_executions=executed_records,
                successful_calculations=successful_records,
                validated_tool_inputs=validated_inputs_map,
                assumptions=assumptions,
                rounding_conventions=rounding_conventions,
                provider=round_1_result.provider,
                model_id=served_model_id,
                is_mock=round_1_result.is_mock,
                inference_request_count=inference_request_count,
                tool_rounds_executed=tool_rounds_executed,
                finish_reason=round_1_result.finish_reason,
                was_truncated=round_1_result.was_truncated,
                token_usage=aggregate_tokens,
                total_latency_seconds=total_latency_seconds,
                rate_limit_info=latest_rate_limit_snapshot,
                error=OrchestrationErrorDetail(
                    code="inference_limit_exceeded",
                    message=(
                        "Deterministic calculation succeeded, but the configured inference request "
                        "budget was reached before generating the final AI explanation."
                    ),
                    stage="round_2_explanation",
                ),
            )

        # Append assistant tool-call turn and exact tool_call_id-linked compact tool results.
        round_2_messages: list[LLMToolConversationMessage] = [
            *internal_messages,
            LLMToolConversationMessage(
                role="assistant",
                content=round_1_result.content or None,
                tool_calls=requested_tool_calls,
            ),
        ]
        for record in executed_records:
            round_2_messages.append(
                LLMToolConversationMessage(
                    role="tool",
                    tool_call_id=record.tool_call_id,
                    tool_name=record.tool_name,
                    content=_serialize_tool_result_for_llm(record),
                )
            )

        round_2_tools, round_2_tool_choice = self._select_round_2_tools_and_choice(
            exported_tool_schemas=exported_tool_schemas,
            requested_tool_calls=requested_tool_calls,
        )

        # Proactive rate-limit quota guard: skip Round 2 gracefully if reported headers show
        # insufficient remaining request/token budget, returning the deterministic summary instead.
        if latest_rate_limit_snapshot is not None:
            estimated_needed_tokens = _estimate_round_2_required_tokens(
                system_prompt=self._system_prompt,
                round_2_messages=round_2_messages,
                round_2_tools=round_2_tools,
                completion_headroom=self._min_round_2_completion_headroom,
            )
            no_requests_left = (
                latest_rate_limit_snapshot.remaining_requests is not None
                and latest_rate_limit_snapshot.remaining_requests <= 0
            )
            insufficient_tokens_left = (
                latest_rate_limit_snapshot.remaining_tokens is not None
                and latest_rate_limit_snapshot.remaining_tokens < estimated_needed_tokens
            )
            if no_requests_left or insufficient_tokens_left:
                logger.warning(
                    "Skipping Round-2 explanation due to insufficient reported rate-limit quota "
                    "(remaining_requests=%s, remaining_tokens=%s, estimated_needed=%d).",
                    latest_rate_limit_snapshot.remaining_requests,
                    latest_rate_limit_snapshot.remaining_tokens,
                    estimated_needed_tokens,
                )
                return ToolOrchestrationResult(
                    status=OrchestrationStatus.PARTIAL_EXPLANATION_FAILED,
                    assistant_explanation=None,
                    deterministic_summary=self._build_deterministic_summary(successful_records),
                    tool_calls_requested=requested_count,
                    tool_executions=executed_records,
                    successful_calculations=successful_records,
                    validated_tool_inputs=validated_inputs_map,
                    assumptions=assumptions,
                    rounding_conventions=rounding_conventions,
                    provider=round_1_result.provider,
                    model_id=served_model_id,
                    is_mock=round_1_result.is_mock,
                    inference_request_count=inference_request_count,
                    tool_rounds_executed=tool_rounds_executed,
                    finish_reason=round_1_result.finish_reason,
                    was_truncated=round_1_result.was_truncated,
                    token_usage=aggregate_tokens,
                    total_latency_seconds=total_latency_seconds,
                    rate_limit_info=latest_rate_limit_snapshot,
                    error=OrchestrationErrorDetail(
                        code="insufficient_rate_limit_quota",
                        message=(
                            "Deterministic financial calculation(s) succeeded, but the AI explanation "
                            "step was skipped because remaining provider rate-limit quota was insufficient. "
                            "A deterministic summary is provided instead."
                        ),
                        stage="round_2_explanation",
                    ),
                )

        # ------------------------------------------------------------------
        # Step 7: Round 2 final explanation (invoked tool schemas only + tool_choice="none")
        # ------------------------------------------------------------------
        inference_request_count += 1
        try:
            round_2_result = await self._provider.generate_with_tools(
                system_prompt=self._system_prompt,
                messages=round_2_messages,
                tools=round_2_tools,
                tool_choice=round_2_tool_choice,
            )
        except LLMProviderError as round_2_error:
            # Preserve exact deterministic calculator outputs + deterministic fallback summary.
            updated_rate_limit = (
                _to_rate_limit_snapshot(round_2_error.rate_limit_info)
                or latest_rate_limit_snapshot
            )
            logger.warning(
                "Round-2 explanation failed after %d successful calculation(s) (error_code=%s).",
                len(successful_records),
                round_2_error.error_code,
            )
            return ToolOrchestrationResult(
                status=OrchestrationStatus.PARTIAL_EXPLANATION_FAILED,
                assistant_explanation=None,
                deterministic_summary=self._build_deterministic_summary(successful_records),
                tool_calls_requested=requested_count,
                tool_executions=executed_records,
                successful_calculations=successful_records,
                validated_tool_inputs=validated_inputs_map,
                assumptions=assumptions,
                rounding_conventions=rounding_conventions,
                provider=round_1_result.provider,
                model_id=served_model_id,
                is_mock=round_1_result.is_mock,
                inference_request_count=inference_request_count,
                tool_rounds_executed=tool_rounds_executed,
                finish_reason=round_1_result.finish_reason,
                was_truncated=round_1_result.was_truncated,
                token_usage=aggregate_tokens,
                total_latency_seconds=total_latency_seconds,
                rate_limit_info=updated_rate_limit,
                error=OrchestrationErrorDetail(
                    code=round_2_error.error_code,
                    message=(
                        "Deterministic financial calculation(s) succeeded, but generating the final "
                        f"AI explanation failed: {round_2_error.public_message}"
                    ),
                    stage="round_2_explanation",
                ),
            )

        aggregate_tokens = _merge_token_usage(aggregate_tokens, round_2_result.token_usage)
        total_latency_seconds = round(total_latency_seconds + round_2_result.latency_seconds, 3)
        latest_rate_limit_snapshot = (
            _to_rate_limit_snapshot(round_2_result.rate_limit_info)
            or latest_rate_limit_snapshot
        )

        # Guard E: Safely reject unexpected extra tool calls during Round 2 (never loop!).
        if round_2_result.has_tool_calls:
            logger.warning(
                "Provider unexpectedly returned %d tool call(s) during Round-2 explanation pass.",
                len(round_2_result.tool_calls),
            )
            return ToolOrchestrationResult(
                status=OrchestrationStatus.PARTIAL_EXPLANATION_FAILED,
                assistant_explanation=None,
                deterministic_summary=self._build_deterministic_summary(successful_records),
                tool_calls_requested=requested_count,
                tool_executions=executed_records,
                successful_calculations=successful_records,
                validated_tool_inputs=validated_inputs_map,
                assumptions=assumptions,
                rounding_conventions=rounding_conventions,
                provider=round_2_result.provider,
                model_id=round_2_result.model_id,
                is_mock=round_2_result.is_mock,
                inference_request_count=inference_request_count,
                tool_rounds_executed=tool_rounds_executed,
                finish_reason=round_2_result.finish_reason,
                was_truncated=round_2_result.was_truncated,
                token_usage=aggregate_tokens,
                total_latency_seconds=total_latency_seconds,
                rate_limit_info=latest_rate_limit_snapshot,
                error=OrchestrationErrorDetail(
                    code="unexpected_second_round_tool_calls",
                    message=(
                        "Deterministic financial calculation(s) succeeded, but the AI model "
                        "unexpectedly attempted additional tool calls during the final explanation "
                        "turn. Additional tool execution was blocked."
                    ),
                    stage="round_2_explanation",
                ),
            )

        # Guard F (Phase 5.2): Conservative calculator-explanation verifier.
        # Checks currency consistency, role-labeled monetary figures, interest rates,
        # durations, swapped financial fields, target-status contradictions, and ambiguous
        # minor-unit precision sensitivity strictly against successful structured outputs.
        # On failure: preserve successful structured calculations, discard misleading prose,
        # return deterministic summary with concise notice, and make ZERO extra LLM calls.
        successful_result_pairs = [
            (record.tool_name, record.execution.result)
            for record in successful_records
            if record.execution.result is not None
        ]
        verification_report = verify_calculator_explanation(
            explanation_text=round_2_result.content or "",
            successful_results=successful_result_pairs,
            currency_context=resolved_currency,
        )
        effective_assumptions = list(assumptions)
        if (
            verification_report.ambiguous_currency_precision_warning
            and verification_report.ambiguous_currency_precision_warning
            not in effective_assumptions
        ):
            effective_assumptions.append(
                verification_report.ambiguous_currency_precision_warning
            )

        if not verification_report.is_consistent:
            issue_messages = [issue.message for issue in verification_report.issues]
            primary_issue = verification_report.issues[0]
            # Preserve exact 'currency_mismatch_fallback' error code when currency drift triggered fallback.
            fallback_error_code = (
                "currency_mismatch_fallback"
                if primary_issue.code == "currency_mismatch_fallback"
                else "explanation_verification_failed"
            )
            logger.warning(
                "Round-2 explanation discarded by calculator verifier (code=%s, issues=%d).",
                fallback_error_code,
                len(issue_messages),
            )
            return ToolOrchestrationResult(
                status=OrchestrationStatus.PARTIAL_EXPLANATION_FAILED,
                assistant_explanation=None,
                deterministic_summary=self._build_deterministic_summary(successful_records),
                tool_calls_requested=requested_count,
                tool_executions=executed_records,
                successful_calculations=successful_records,
                validated_tool_inputs=validated_inputs_map,
                assumptions=effective_assumptions,
                rounding_conventions=rounding_conventions,
                provider=round_2_result.provider,
                model_id=round_2_result.model_id,
                is_mock=round_2_result.is_mock,
                inference_request_count=inference_request_count,
                tool_rounds_executed=tool_rounds_executed,
                finish_reason=round_2_result.finish_reason,
                was_truncated=round_2_result.was_truncated,
                token_usage=aggregate_tokens,
                total_latency_seconds=total_latency_seconds,
                rate_limit_info=latest_rate_limit_snapshot,
                explanation_verification_status=verification_report.status,
                explanation_verification_issues=issue_messages,
                error=OrchestrationErrorDetail(
                    code=fallback_error_code,
                    message=(
                        "Deterministic financial calculation(s) succeeded, but the AI explanation "
                        "was replaced with a deterministic summary after verification detected a "
                        f"discrepancy: {'; '.join(issue_messages)}"
                    ),
                    stage="round_2_explanation",
                ),
            )

        # If Round 2 was truncated (`finish_reason == "length"`), attach deterministic summary
        # alongside the truncated AI prose so complete exact numbers remain available.
        deterministic_fallback_summary = (
            self._build_deterministic_summary(successful_records)
            if round_2_result.was_truncated
            else None
        )

        return ToolOrchestrationResult(
            status=OrchestrationStatus.COMPLETED_WITH_TOOLS,
            assistant_explanation=round_2_result.content,
            deterministic_summary=deterministic_fallback_summary,
            tool_calls_requested=requested_count,
            tool_executions=executed_records,
            successful_calculations=successful_records,
            validated_tool_inputs=validated_inputs_map,
            assumptions=effective_assumptions,
            rounding_conventions=rounding_conventions,
            provider=round_2_result.provider,
            model_id=round_2_result.model_id,
            is_mock=round_2_result.is_mock,
            inference_request_count=inference_request_count,
            tool_rounds_executed=tool_rounds_executed,
            finish_reason=round_2_result.finish_reason,
            was_truncated=round_2_result.was_truncated,
            token_usage=aggregate_tokens,
            total_latency_seconds=total_latency_seconds,
            rate_limit_info=latest_rate_limit_snapshot,
            explanation_verification_status=verification_report.status,
            explanation_verification_issues=[],
        )
