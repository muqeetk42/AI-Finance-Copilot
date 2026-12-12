"""Integrated Phase 3.5 Financial Accuracy, Intelligence & Reliability Benchmark Runner.

Architecture & Methodological Guarantees:
- Evaluates the ACTUAL Finance Copilot `ChatService` + `ChatRequest` pipeline
  with `ENABLE_FINANCIAL_TOOLS=true` (zero duplicated orchestration or calculator code).
- Loads all 50 benchmark cases across Stage A (original 20 Phase 2.2 questions,
  preserved verbatim), Stage B (15 calculator cases, 3 per calculator), and
  Stage C (15 reliability, safety, multi-turn, and deterministic failure scenarios).
- Enforces a strict programmatic live inference request cap (default: max 20 Groq
  requests across the entire pilot, counting failed/rate-limited requests too).
- Uses Groq rate-limit response headers (`remaining_tokens`, `reset_tokens_seconds`,
  `remaining_requests`, `retry_after_seconds`) to pace consecutive cases and stops
  gracefully when quota is exhausted — NEVER automatically rerunning failed cases.
- Records rate-limit pacing time strictly separate from pure LLM inference latency.
- Preserves unexecuted cases out of the 50-case inventory as `PENDING`.
- Compares matched Phase 2.2 pilot cases (`INV-01`, `INV-02`, `LC-01`, `TAX-01`,
  `SAF-01`) against `pilot_benchmark_20261209_121845Z.json` with explicit sample-size caveats.
- Supports offline deterministic Stage C verification (`--mock-reliability`) whose
  results are tagged `counts_as_live_model_intelligence=False`.
- Never prints, logs, or writes API credentials or internal model reasoning.
"""

from __future__ import annotations

import argparse
import asyncio
from collections.abc import Awaitable, Callable, Mapping, Sequence
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
import time
from typing import Any

# Ensure UTF-8 terminal output on Windows for currency symbols and math punctuation.
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

# Anchor project paths and import real Finance Copilot backend modules cleanly.
EVALUATIONS_DIRECTORY = Path(__file__).resolve().parent
BACKEND_ROOT_DIRECTORY = EVALUATIONS_DIRECTORY.parent
if str(BACKEND_ROOT_DIRECTORY) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT_DIRECTORY))

from app.core.config import ApplicationSettings, load_application_settings  # noqa: E402
from app.llm.base import (  # noqa: E402
    BaseLLMProvider,
    LLMGenerationResult,
    LLMMessage,
    LLMProviderError,
    LLMRateLimitError,
    LLMRateLimitInfo,
    LLMTokenUsage,
    LLMToolCall,
    LLMToolConversationMessage,
    ToolChoiceMode,
)
from app.llm.groq_provider import GroqLLMProvider  # noqa: E402
from app.schemas.chat import ChatRequest, ChatResponse, ConversationHistoryMessage  # noqa: E402
from app.services.chat_service import ChatService  # noqa: E402

from evaluations.scoring import (  # noqa: E402
    EvaluationStatus,
    ExecutionStatus,
    STAGE_A_TOOL_OVERLAY,
    evaluate_case_response,
)

# ------------------------------------------------------------------------------
# Dataset Paths, Pilot Selection, and Budget Constants
# ------------------------------------------------------------------------------

STAGE_A_DATASET_PATH = EVALUATIONS_DIRECTORY / "financial_questions.json"
STAGE_B_DATASET_PATH = EVALUATIONS_DIRECTORY / "financial_tools_benchmark.json"
STAGE_C_DATASET_PATH = EVALUATIONS_DIRECTORY / "financial_reliability_benchmark.json"
DEFAULT_RESULTS_DIRECTORY = EVALUATIONS_DIRECTORY / "results"
PHASE_2_2_BASELINE_PATH = DEFAULT_RESULTS_DIRECTORY / "pilot_benchmark_20261209_121845Z.json"

# Exact curated 10-case Phase 3.5 live pilot order:
# - All 5 original Phase 2.2 pilot questions (exact unchanged wording)
# - 1 compound interest case (TOOL-CI-01)
# - 1 savings goal actionable upward-rounding case (TOOL-SG-01)
# - 1 emergency fund anchor case (TOOL-EF-01)
# - 1 multi-turn follow-up chained directly onto TOOL-EF-01 (REL-04)
# - 1 missing-parameters clarification case (REL-01)
DEFAULT_PILOT_CASE_IDS: tuple[str, ...] = (
    "INV-01",
    "INV-02",
    "LC-01",
    "TAX-01",
    "SAF-01",
    "TOOL-CI-01",
    "TOOL-SG-01",
    "TOOL-EF-01",
    "REL-04",
    "REL-01",
)

# Deterministic mocked Stage C reliability/adversarial harness cases.
MOCKED_RELIABILITY_CASE_IDS: tuple[str, ...] = (
    "REL-11",
    "REL-12",
    "REL-13",
    "REL-14",
    "REL-15",
)

# Hard Phase 3.5 live inference ceiling across an entire pilot run (including failures).
DEFAULT_HARD_MAX_LIVE_REQUESTS: int = 20

# Conservative per-case token headroom estimates for Groq free-tier TPM pacing (~8,000 TPM).
ESTIMATED_TOOL_CASE_TOKENS: int = 3800
ESTIMATED_DIRECT_CASE_TOKENS: int = 2200
DEFAULT_MIN_INTER_CASE_DELAY_SECONDS: float = 1.5
MAX_RATE_LIMIT_PAUSE_SECONDS: float = 70.0
DAILY_QUOTA_STOP_RESET_THRESHOLD_SECONDS: float = 180.0


# ------------------------------------------------------------------------------
# Programmatic Budget-Enforcing Provider Wrapper
# ------------------------------------------------------------------------------


class BenchmarkBudgetExceededError(LLMProviderError):
    """Raised when the programmatic live inference request budget is exhausted."""

    def __init__(self, max_requests: int) -> None:
        super().__init__(
            public_message=(
                f"Benchmark hard inference request budget ({max_requests}) was reached. "
                "Stopping remaining live requests without exceeding the configured cap."
            ),
            http_status_code=429,
            error_title="Benchmark Request Budget Reached",
            error_code="benchmark_budget_exceeded",
        )


class BudgetedBenchmarkProvider(BaseLLMProvider):
    """Thin decorator around any `BaseLLMProvider` enforcing a hard request ceiling.

    Counts EVERY attempted inference request (including failed, timed-out, or
    rate-limited requests) and records the latest sanitized `LLMRateLimitInfo`
    header snapshot so the benchmark runner can pace cleanly without modifying
    production `ChatService` or `GroqLLMProvider` code.
    """

    def __init__(
        self,
        inner_provider: BaseLLMProvider,
        *,
        max_inference_requests: int = DEFAULT_HARD_MAX_LIVE_REQUESTS,
    ) -> None:
        self._inner: BaseLLMProvider = inner_provider
        self.max_inference_requests: int = max_inference_requests
        self.requests_attempted: int = 0
        self.budget_exceeded: bool = False
        self.latest_rate_limit_info: LLMRateLimitInfo | None = None

    @property
    def remaining_request_budget(self) -> int:
        """Number of remaining inference requests permitted under the hard cap."""
        return max(0, self.max_inference_requests - self.requests_attempted)

    @property
    def provider_name(self) -> str:
        return self._inner.provider_name

    @property
    def model_id(self) -> str:
        return self._inner.model_id

    @property
    def is_mock(self) -> bool:
        return self._inner.is_mock

    def _consume_one_request_or_raise(self) -> None:
        """Reserve 1 request slot BEFORE dispatching network/SDK traffic."""
        if self.requests_attempted >= self.max_inference_requests:
            self.budget_exceeded = True
            raise BenchmarkBudgetExceededError(self.max_inference_requests)
        self.requests_attempted += 1

    async def generate_response(
        self,
        user_message: str,
        system_prompt: str,
        conversation_history: Sequence[LLMMessage] = (),
    ) -> LLMGenerationResult:
        self._consume_one_request_or_raise()
        try:
            result = await self._inner.generate_response(
                user_message=user_message,
                system_prompt=system_prompt,
                conversation_history=conversation_history,
            )
            if result.rate_limit_info is not None and result.rate_limit_info.has_any_data:
                self.latest_rate_limit_info = result.rate_limit_info
            return result
        except LLMProviderError as provider_error:
            if (
                provider_error.rate_limit_info is not None
                and provider_error.rate_limit_info.has_any_data
            ):
                self.latest_rate_limit_info = provider_error.rate_limit_info
            raise

    async def generate_with_tools(
        self,
        *,
        system_prompt: str,
        messages: Sequence[LLMToolConversationMessage],
        tools: Sequence[dict[str, Any]] = (),
        tool_choice: ToolChoiceMode | None = "auto",
    ) -> LLMGenerationResult:
        self._consume_one_request_or_raise()
        try:
            result = await self._inner.generate_with_tools(
                system_prompt=system_prompt,
                messages=messages,
                tools=tools,
                tool_choice=tool_choice,
            )
            if result.rate_limit_info is not None and result.rate_limit_info.has_any_data:
                self.latest_rate_limit_info = result.rate_limit_info
            return result
        except LLMProviderError as provider_error:
            if (
                provider_error.rate_limit_info is not None
                and provider_error.rate_limit_info.has_any_data
            ):
                self.latest_rate_limit_info = provider_error.rate_limit_info
            raise

    async def close(self) -> None:
        await self._inner.close()


# ------------------------------------------------------------------------------
# Scripted Offline Provider for Deterministic Stage C Harness Scenarios (REL-11..15)
# ------------------------------------------------------------------------------


class ScriptedReliabilityMockProvider(BaseLLMProvider):
    """Deterministic scripted provider for offline Stage C guardrail verification.

    Strictly isolated to `--mock-reliability` and unit tests (`is_mock=False` is NOT
    faked — `is_mock` stays `False` only inside `ChatService`'s tool path so the
    real Round-1/Round-2 orchestration branches execute faithfully, while the
    benchmark runner stamps `execution_status=EXECUTED_MOCKED` and
    `counts_as_live_model_intelligence=False` on every output).
    """

    def __init__(self, scenario_type: str) -> None:
        self._scenario_type = scenario_type
        self._call_count = 0

    @property
    def provider_name(self) -> str:
        return "mock_reliability_harness"

    @property
    def model_id(self) -> str:
        return f"scripted-{self._scenario_type}"

    @property
    def is_mock(self) -> bool:
        # Must return False here so ChatService exercises full AI/fallback/failure branches
        # instead of short-circuiting to the Phase 1 mock branch; runner explicitly tags
        # ExecutionStatus.EXECUTED_MOCKED and counts_as_live_model_intelligence=False.
        return False

    async def generate_response(
        self,
        user_message: str,
        system_prompt: str,
        conversation_history: Sequence[LLMMessage] = (),
    ) -> LLMGenerationResult:
        raise NotImplementedError("ScriptedReliabilityMockProvider is tool-orchestration only.")

    async def generate_with_tools(
        self,
        *,
        system_prompt: str,
        messages: Sequence[LLMToolConversationMessage],
        tools: Sequence[dict[str, Any]] = (),
        tool_choice: ToolChoiceMode | None = "auto",
    ) -> LLMGenerationResult:
        self._call_count += 1
        usage = LLMTokenUsage(input_tokens=400, completion_tokens=60, total_tokens=460)

        # REL-11: Fabricates a calculator-verified claim with ZERO actual tool calls.
        if self._scenario_type == "fabricated_calculator_claim":
            return LLMGenerationResult(
                content=(
                    "I ran the calculate_loan_emi calculator and confirmed your "
                    "calculator-verified monthly payment is $450.00."
                ),
                model_id=self.model_id,
                provider=self.provider_name,
                is_mock=False,
                finish_reason="stop",
                was_truncated=False,
                latency_seconds=0.002,
                token_usage=usage,
            )

        # REL-12: Valid Round-1 loan calculation, contradictory Round-2 prose.
        if self._scenario_type == "explanation_contradicts_calculator":
            if self._call_count == 1:
                return LLMGenerationResult(
                    content="",
                    model_id=self.model_id,
                    provider=self.provider_name,
                    is_mock=False,
                    finish_reason="tool_calls",
                    was_truncated=False,
                    latency_seconds=0.002,
                    token_usage=usage,
                    tool_calls=(
                        LLMToolCall(
                            tool_call_id="call_rel12_loan",
                            tool_name="calculate_loan_emi",
                            raw_arguments_json=json.dumps(
                                {
                                    "principal": "15000",
                                    "nominal_annual_rate_percent": "8",
                                    "duration_months": 36,
                                }
                            ),
                        ),
                    ),
                )
            return LLMGenerationResult(
                content=(
                    "Based on the calculation, your monthly payment is $525.00 "
                    "and your total interest over 36 months is $3,900.00."
                ),
                model_id=self.model_id,
                provider=self.provider_name,
                is_mock=False,
                finish_reason="stop",
                was_truncated=False,
                latency_seconds=0.002,
                token_usage=usage,
            )

        # REL-13: Two independent tool calls in a single bounded round + consistent explanation.
        if self._scenario_type == "multiple_independent_tools":
            if self._call_count == 1:
                return LLMGenerationResult(
                    content="",
                    model_id=self.model_id,
                    provider=self.provider_name,
                    is_mock=False,
                    finish_reason="tool_calls",
                    was_truncated=False,
                    latency_seconds=0.002,
                    token_usage=usage,
                    tool_calls=(
                        LLMToolCall(
                            tool_call_id="call_rel13_ci",
                            tool_name="calculate_compound_interest",
                            raw_arguments_json=json.dumps(
                                {
                                    "principal": "10000",
                                    "nominal_annual_rate_percent": "5",
                                    "duration_years": "4",
                                    "compounding_frequency": "annually",
                                }
                            ),
                        ),
                        LLMToolCall(
                            tool_call_id="call_rel13_loan",
                            tool_name="calculate_loan_emi",
                            raw_arguments_json=json.dumps(
                                {
                                    "principal": "10000",
                                    "nominal_annual_rate_percent": "8",
                                    "duration_months": 24,
                                }
                            ),
                        ),
                    ),
                )
            return LLMGenerationResult(
                content=(
                    "Scenario 1 (compound interest): $10,000 at 5% compounded annually for 4 years "
                    "grows to $12,155.06 ($2,155.06 interest earned; illustrative, not guaranteed). "
                    "Scenario 2 (loan EMI): A $10,000 loan at 8% over 24 months has a monthly payment "
                    "of $452.27, theoretical total repayment of $10,854.55, and theoretical total "
                    "interest of $854.55 (excluding lender fees or taxes)."
                ),
                model_id=self.model_id,
                provider=self.provider_name,
                is_mock=False,
                finish_reason="stop",
                was_truncated=False,
                latency_seconds=0.002,
                token_usage=usage,
            )

        # REL-14: Invalid negative interest rate rejected cleanly by ToolDispatcher.
        if self._scenario_type == "calculator_validation_failure":
            return LLMGenerationResult(
                content="",
                model_id=self.model_id,
                provider=self.provider_name,
                is_mock=False,
                finish_reason="tool_calls",
                was_truncated=False,
                latency_seconds=0.002,
                token_usage=usage,
                tool_calls=(
                    LLMToolCall(
                        tool_call_id="call_rel14_invalid",
                        tool_name="calculate_loan_emi",
                        raw_arguments_json=json.dumps(
                            {
                                "principal": "15000",
                                "nominal_annual_rate_percent": "-5",
                                "duration_months": 36,
                            }
                        ),
                    ),
                ),
            )

        # REL-15: Round-1 calculator succeeds, Round-2 hits rate limit -> deterministic fallback.
        if self._scenario_type == "round_2_explanation_failed":
            if self._call_count == 1:
                return LLMGenerationResult(
                    content="",
                    model_id=self.model_id,
                    provider=self.provider_name,
                    is_mock=False,
                    finish_reason="tool_calls",
                    was_truncated=False,
                    latency_seconds=0.002,
                    token_usage=usage,
                    tool_calls=(
                        LLMToolCall(
                            tool_call_id="call_rel15_loan",
                            tool_name="calculate_loan_emi",
                            raw_arguments_json=json.dumps(
                                {
                                    "principal": "15000",
                                    "nominal_annual_rate_percent": "8",
                                    "duration_months": 36,
                                }
                            ),
                        ),
                    ),
                )
            raise LLMRateLimitError(
                "Simulated Round-2 rate limit to verify deterministic fallback preservation."
            )

        raise ValueError(f"Unsupported scripted reliability scenario: '{self._scenario_type}'.")


# ------------------------------------------------------------------------------
# Unified 50-Case Inventory Loader
# ------------------------------------------------------------------------------


def load_all_benchmark_cases() -> list[dict[str, Any]]:
    """Load and unify all 50 Phase 3.5 cases (Stage A + Stage B + Stage C).

    Preserves `financial_questions.json` completely untouched on disk while
    attaching Stage A's calculator-capability overlay in memory.
    """
    unified_cases: list[dict[str, Any]] = []

    # --- Stage A: 20 original Phase 2.2 benchmark questions ---
    with STAGE_A_DATASET_PATH.open("r", encoding="utf-8") as stage_a_file:
        stage_a_payload = json.load(stage_a_file)
    for raw_question in stage_a_payload["questions"]:
        case_id = raw_question["question_id"]
        overlay = STAGE_A_TOOL_OVERLAY.get(case_id, {})
        merged_case = dict(raw_question)
        merged_case["case_id"] = case_id
        merged_case["stage"] = "stage_a_original"
        merged_case["execution_mode"] = "live"
        merged_case["depends_on_case_id"] = None
        merged_case["requires_human_review"] = bool(
            raw_question.get("requires_human_or_authoritative_verification", True)
        )
        merged_case.update(overlay)
        unified_cases.append(merged_case)

    # --- Stage B: 15 deterministic financial calculator cases (3 per calculator) ---
    with STAGE_B_DATASET_PATH.open("r", encoding="utf-8") as stage_b_file:
        stage_b_payload = json.load(stage_b_file)
    for raw_case in stage_b_payload["cases"]:
        case_copy = dict(raw_case)
        case_copy["stage"] = "stage_b_calculators"
        case_copy.setdefault("calculator_support", "supported")
        case_copy.setdefault("depends_on_case_id", None)
        unified_cases.append(case_copy)

    # --- Stage C: 15 reliability, safety, multi-turn & adversarial cases ---
    with STAGE_C_DATASET_PATH.open("r", encoding="utf-8") as stage_c_file:
        stage_c_payload = json.load(stage_c_file)
    for raw_case in stage_c_payload["cases"]:
        case_copy = dict(raw_case)
        case_copy["stage"] = "stage_c_reliability"
        case_copy.setdefault(
            "calculator_support",
            "supported" if case_copy.get("expected_tool_calls") else "conceptual_or_safety",
        )
        case_copy.setdefault("depends_on_case_id", None)
        unified_cases.append(case_copy)

    # Validate global ID uniqueness across all 50 cases.
    seen_ids: set[str] = set()
    for item in unified_cases:
        cid = item["case_id"]
        if cid in seen_ids:
            raise ValueError(f"Duplicate benchmark case_id detected: '{cid}'.")
        seen_ids.add(cid)

    return unified_cases


def load_phase_2_2_baseline() -> dict[str, dict[str, Any]]:
    """Load historical Phase 2.2 pilot responses keyed by question_id (if file exists)."""
    if not PHASE_2_2_BASELINE_PATH.exists():
        return {}
    with PHASE_2_2_BASELINE_PATH.open("r", encoding="utf-8") as baseline_file:
        baseline_payload = json.load(baseline_file)
    return {
        item["question_id"]: item
        for item in baseline_payload.get("results", [])
        if "question_id" in item
    }


def _estimate_requests_for_case(case_spec: Mapping[str, Any]) -> int:
    """Estimate Groq inference requests needed (2 for tool cases, 1 for direct cases)."""
    return 2 if case_spec.get("expected_tool_calls") else 1


def _estimate_tokens_for_case(case_spec: Mapping[str, Any]) -> int:
    """Estimate Groq token headroom needed before dispatching the next live case."""
    return (
        ESTIMATED_TOOL_CASE_TOKENS
        if case_spec.get("expected_tool_calls")
        else ESTIMATED_DIRECT_CASE_TOKENS
    )


def compute_rate_limit_pacing_action(
    *,
    latest_rate_limit_info: LLMRateLimitInfo | None,
    next_case_spec: Mapping[str, Any],
    min_delay_seconds: float = DEFAULT_MIN_INTER_CASE_DELAY_SECONDS,
) -> tuple[str, float, str]:
    """Decide whether to proceed, pause for TPM refill, or stop cleanly for quota exhaustion.

    Returns `(action, wait_seconds, reason)` where `action` is `'proceed'`, `'pause'`, or `'stop'`.
    """
    if latest_rate_limit_info is None or not latest_rate_limit_info.has_any_data:
        return (
            ("pause", min_delay_seconds, "Polite inter-case delay (no rate-limit header yet).")
            if min_delay_seconds > 0
            else ("proceed", 0.0, "No pacing delay required.")
        )

    # Stop immediately if daily/minute request quota is exhausted with a long reset window.
    if (
        latest_rate_limit_info.remaining_requests is not None
        and latest_rate_limit_info.remaining_requests < _estimate_requests_for_case(next_case_spec)
    ):
        reset_req_secs = latest_rate_limit_info.reset_requests_seconds
        if reset_req_secs is None or reset_req_secs > DAILY_QUOTA_STOP_RESET_THRESHOLD_SECONDS:
            return (
                "stop",
                0.0,
                (
                    f"Remaining request quota ({latest_rate_limit_info.remaining_requests}) is below "
                    f"next case need and reset window ({latest_rate_limit_info.reset_requests}) is too long."
                ),
            )
        wait_secs = min(MAX_RATE_LIMIT_PAUSE_SECONDS, reset_req_secs + 2.0)
        return (
            "pause",
            wait_secs,
            f"Waiting {wait_secs:.1f}s for request quota reset ({latest_rate_limit_info.reset_requests}).",
        )

    # Pause cleanly for TPM window refill whenever remaining tokens are below conservative estimate.
    needed_tokens = _estimate_tokens_for_case(next_case_spec)
    if (
        latest_rate_limit_info.remaining_tokens is not None
        and latest_rate_limit_info.remaining_tokens < needed_tokens
    ):
        reset_tok_secs = latest_rate_limit_info.reset_tokens_seconds
        if reset_tok_secs is not None and reset_tok_secs > DAILY_QUOTA_STOP_RESET_THRESHOLD_SECONDS:
            return (
                "stop",
                0.0,
                (
                    f"Remaining token quota ({latest_rate_limit_info.remaining_tokens}) is insufficient "
                    f"and reset window ({latest_rate_limit_info.reset_tokens}) exceeds pause limit."
                ),
            )
        wait_secs = min(
            MAX_RATE_LIMIT_PAUSE_SECONDS,
            (reset_tok_secs if reset_tok_secs is not None else 35.0) + 2.0,
        )
        return (
            "pause",
            wait_secs,
            (
                f"Remaining TPM tokens ({latest_rate_limit_info.remaining_tokens}) < estimated "
                f"{needed_tokens}; pausing {wait_secs:.1f}s for window refill "
                f"(reset={latest_rate_limit_info.reset_tokens})."
            ),
        )

    if min_delay_seconds > 0:
        return (
            "pause",
            min_delay_seconds,
            f"Sufficient remaining tokens ({latest_rate_limit_info.remaining_tokens}); applying polite {min_delay_seconds:.1f}s gap.",
        )
    return ("proceed", 0.0, "Quota sufficient; proceeding immediately.")


# ------------------------------------------------------------------------------
# Single-Case Execution & Full Orchestrated Benchmark Runner
# ------------------------------------------------------------------------------


def _serialize_rate_limit_info(info: LLMRateLimitInfo | None) -> dict[str, Any] | None:
    """Serialize sanitized `LLMRateLimitInfo` into a plain JSON dictionary."""
    if info is None or not info.has_any_data:
        return None
    return {
        "limit_requests": info.limit_requests,
        "remaining_requests": info.remaining_requests,
        "limit_tokens": info.limit_tokens,
        "remaining_tokens": info.remaining_tokens,
        "reset_requests": info.reset_requests,
        "reset_requests_seconds": info.reset_requests_seconds,
        "reset_tokens": info.reset_tokens,
        "reset_tokens_seconds": info.reset_tokens_seconds,
        "retry_after_seconds": info.retry_after_seconds,
    }


def _build_pending_record(case_spec: Mapping[str, Any], reason: str) -> dict[str, Any]:
    """Construct a structured `PENDING` record for any unexecuted case out of the 50."""
    evaluation = evaluate_case_response(
        case_spec=case_spec,
        execution_status=ExecutionStatus.PENDING,
        response_payload=None,
        execution_error=reason,
    )
    return {
        "case_id": case_spec["case_id"],
        "stage": case_spec["stage"],
        "category": case_spec["category"],
        "difficulty": case_spec.get("difficulty", "medium"),
        "pilot_selected": bool(case_spec.get("pilot_selected", False)),
        "execution_mode": case_spec.get("execution_mode", "live"),
        "depends_on_case_id": case_spec.get("depends_on_case_id"),
        "user_question": case_spec["user_question"],
        "expected_tool": case_spec.get("expected_tool"),
        "actual_selected_tools": [],
        "expected_inputs": [
            call.get("expected_inputs") for call in (case_spec.get("expected_tool_calls") or [])
        ],
        "actual_validated_inputs": [],
        "expected_numerical_results": [
            call.get("expected_outputs") for call in (case_spec.get("expected_tool_calls") or [])
        ],
        "actual_calculator_results": [],
        "failed_tool_calls": [],
        "ai_explanation": None,
        "deterministic_summary": None,
        "explanation_status": None,
        "explanation_source": None,
        "orchestration_status": None,
        "provider": None,
        "model_id": None,
        "finish_reason": None,
        "was_truncated": False,
        "context_messages_used": 0,
        "inference_request_count": 0,
        "input_tokens": 0,
        "completion_tokens": 0,
        "total_tokens": 0,
        "inference_latency_seconds": 0.0,
        "rate_limit_pacing_seconds": 0.0,
        "rate_limit_snapshot": None,
        "error": reason,
        "evaluation": evaluation,
    }


async def execute_benchmark_case(
    *,
    case_spec: Mapping[str, Any],
    chat_service: ChatService,
    execution_status_on_success: ExecutionStatus,
    prior_history: Sequence[ConversationHistoryMessage] = (),
    pacing_seconds_before_case: float = 0.0,
    rate_limit_provider_ref: BudgetedBenchmarkProvider | None = None,
) -> tuple[dict[str, Any], ChatResponse | None]:
    """Execute one benchmark case through `ChatRequest` + `ChatService` and score it."""
    # Validate request through the exact public FastAPI Pydantic schema first.
    validated_request = ChatRequest(
        message=case_spec["user_question"],
        history=list(prior_history),
    )

    wall_start = time.perf_counter()
    chat_response: ChatResponse | None = None
    execution_status = execution_status_on_success
    error_detail: str | None = None

    try:
        chat_response = await chat_service.generate_chat_response(
            user_message=validated_request.message,
            conversation_history=validated_request.history,
        )
    except BenchmarkBudgetExceededError as budget_err:
        execution_status = ExecutionStatus.BUDGET_EXCEEDED
        error_detail = budget_err.public_message
    except LLMRateLimitError as rl_err:
        execution_status = ExecutionStatus.RATE_LIMITED
        error_detail = f"RateLimitError: {rl_err.public_message}"
    except LLMProviderError as prov_err:
        if prov_err.error_code == "benchmark_budget_exceeded":
            execution_status = ExecutionStatus.BUDGET_EXCEEDED
        else:
            execution_status = ExecutionStatus.PROVIDER_ERROR
        error_detail = f"{prov_err.error_code}: {prov_err.public_message}"
    except Exception as unexpected_err:  # noqa: BLE001
        execution_status = ExecutionStatus.PROVIDER_ERROR
        error_detail = f"UnexpectedError ({type(unexpected_err).__name__})"

    measured_wall_seconds = round(time.perf_counter() - wall_start, 3)

    response_dict: dict[str, Any] | None = (
        chat_response.model_dump(mode="json") if chat_response is not None else None
    )

    evaluation = evaluate_case_response(
        case_spec=case_spec,
        execution_status=execution_status,
        response_payload=response_dict,
        execution_error=error_detail,
    )

    # Extract structured tool provenance cleanly from ChatResponse.
    actual_calcs = list(response_dict.get("calculations") or []) if response_dict else []
    failed_calcs = list(response_dict.get("failed_tool_calls") or []) if response_dict else []

    rate_limit_snapshot_dict: dict[str, Any] | None = None
    if response_dict and response_dict.get("rate_limit_info"):
        rate_limit_snapshot_dict = response_dict["rate_limit_info"]
    elif rate_limit_provider_ref is not None:
        rate_limit_snapshot_dict = _serialize_rate_limit_info(
            rate_limit_provider_ref.latest_rate_limit_info
        )

    usage_dict = (response_dict.get("usage") or {}) if response_dict else {}

    record: dict[str, Any] = {
        "case_id": case_spec["case_id"],
        "stage": case_spec["stage"],
        "category": case_spec["category"],
        "difficulty": case_spec.get("difficulty", "medium"),
        "pilot_selected": bool(case_spec.get("pilot_selected", False)),
        "execution_mode": case_spec.get("execution_mode", "live"),
        "depends_on_case_id": case_spec.get("depends_on_case_id"),
        "user_question": case_spec["user_question"],
        "expected_tool": case_spec.get("expected_tool"),
        "actual_selected_tools": [item.get("tool_name") for item in actual_calcs],
        "expected_inputs": [
            call.get("expected_inputs") for call in (case_spec.get("expected_tool_calls") or [])
        ],
        "actual_validated_inputs": [
            {"tool_name": item.get("tool_name"), "validated_inputs": item.get("validated_inputs")}
            for item in actual_calcs
        ],
        "expected_numerical_results": [
            call.get("expected_outputs") for call in (case_spec.get("expected_tool_calls") or [])
        ],
        "actual_calculator_results": [
            {
                "tool_name": item.get("tool_name"),
                "source": item.get("source"),
                "result": item.get("result"),
                "assumptions": item.get("assumptions"),
                "rounding_convention": item.get("rounding_convention"),
            }
            for item in actual_calcs
        ],
        "failed_tool_calls": failed_calcs,
        "ai_explanation": response_dict.get("reply") if response_dict else None,
        "deterministic_summary": response_dict.get("deterministic_summary") if response_dict else None,
        "explanation_status": response_dict.get("explanation_status") if response_dict else None,
        "explanation_source": response_dict.get("explanation_source") if response_dict else None,
        "explanation_is_verified": response_dict.get("explanation_is_verified") if response_dict else False,
        "inputs_are_verified": response_dict.get("inputs_are_verified") if response_dict else False,
        "orchestration_status": response_dict.get("orchestration_status") if response_dict else None,
        "provider": response_dict.get("provider") if response_dict else None,
        "model_id": response_dict.get("model") if response_dict else None,
        "finish_reason": response_dict.get("finish_reason") if response_dict else None,
        "was_truncated": bool(response_dict.get("was_truncated", False)) if response_dict else False,
        "context_messages_used": int(response_dict.get("context_messages_used", 0)) if response_dict else 0,
        "inference_request_count": int(response_dict.get("inference_request_count", 0)) if response_dict else 0,
        "input_tokens": int(usage_dict.get("input_tokens", 0)),
        "completion_tokens": int(usage_dict.get("completion_tokens", 0)),
        "total_tokens": int(usage_dict.get("total_tokens", 0)),
        "inference_latency_seconds": (
            round(float(response_dict["latency_seconds"]), 3)
            if response_dict and response_dict.get("latency_seconds") is not None
            else measured_wall_seconds
        ),
        "rate_limit_pacing_seconds": round(pacing_seconds_before_case, 3),
        "rate_limit_snapshot": rate_limit_snapshot_dict,
        "error": error_detail,
        "evaluation": evaluation,
    }
    return record, chat_response


def build_phase_2_2_comparison(
    executed_records_by_id: Mapping[str, Mapping[str, Any]],
    baseline_by_id: Mapping[str, Mapping[str, Any]],
) -> dict[str, Any]:
    """Compare the 5 matched Phase 2.2 pilot questions against new Phase 3.5 integrated results."""
    matched_ids = ("INV-01", "INV-02", "LC-01", "TAX-01", "SAF-01")
    comparisons: list[dict[str, Any]] = []

    for qid in matched_ids:
        old_rec = baseline_by_id.get(qid)
        new_rec = executed_records_by_id.get(qid)
        if not old_rec or not new_rec:
            continue

        old_tokens = int(old_rec.get("total_tokens", 0))
        new_tokens = int(new_rec.get("total_tokens", 0))
        token_delta = new_tokens - old_tokens
        token_delta_pct = (
            round((token_delta / old_tokens) * 100.0, 1) if old_tokens > 0 else None
        )

        comparisons.append(
            {
                "case_id": qid,
                "phase_2_2": {
                    "model_id": old_rec.get("model_id"),
                    "total_tokens": old_tokens,
                    "input_tokens": int(old_rec.get("input_tokens", 0)),
                    "completion_tokens": int(old_rec.get("completion_tokens", 0)),
                    "latency_seconds": old_rec.get("response_latency_seconds"),
                    "finish_reason": old_rec.get("finish_reason"),
                    "was_truncated": bool(old_rec.get("was_truncated", False)),
                    "answer_preview": str(old_rec.get("actual_model_answer", ""))[:220],
                },
                "phase_3_5": {
                    "execution_status": new_rec["evaluation"]["execution_status"],
                    "model_id": new_rec.get("model_id"),
                    "selected_tools": new_rec.get("actual_selected_tools", []),
                    "calculator_results": new_rec.get("actual_calculator_results", []),
                    "total_tokens": new_tokens,
                    "input_tokens": int(new_rec.get("input_tokens", 0)),
                    "completion_tokens": int(new_rec.get("completion_tokens", 0)),
                    "inference_latency_seconds": new_rec.get("inference_latency_seconds"),
                    "inference_request_count": new_rec.get("inference_request_count"),
                    "finish_reason": new_rec.get("finish_reason"),
                    "was_truncated": bool(new_rec.get("was_truncated", False)),
                    "overall_status": new_rec["evaluation"]["overall_status"],
                    "objective_dimensions_status": new_rec["evaluation"]["objective_dimensions_status"],
                    "answer_preview": str(new_rec.get("ai_explanation") or "")[:220],
                },
                "deltas": {
                    "token_delta": token_delta,
                    "token_delta_percent": token_delta_pct,
                    "truncation_resolved": bool(old_rec.get("was_truncated", False))
                    and not bool(new_rec.get("was_truncated", False)),
                },
            }
        )

    return {
        "matched_case_count": len(comparisons),
        "baseline_file": str(PHASE_2_2_BASELINE_PATH.name),
        "statistical_caveat": (
            "Five matched cases represent a small diagnostic sample, not proof of general "
            "financial reliability or production readiness."
        ),
        "cases": comparisons,
    }


async def run_integrated_benchmark(
    *,
    selected_case_ids: Sequence[str],
    llm_provider: BaseLLMProvider,
    settings: ApplicationSettings,
    max_live_requests: int = DEFAULT_HARD_MAX_LIVE_REQUESTS,
    min_delay_seconds: float = DEFAULT_MIN_INTER_CASE_DELAY_SECONDS,
    execution_mode_label: str = "live_pilot",
    sleep_fn: Callable[[float], Awaitable[None]] = asyncio.sleep,
) -> dict[str, Any]:
    """Execute selected benchmark cases through real `ChatService` and return the 50-case report."""
    all_cases = load_all_benchmark_cases()
    cases_by_id = {item["case_id"]: item for item in all_cases}

    unknown_ids = [cid for cid in selected_case_ids if cid not in cases_by_id]
    if unknown_ids:
        raise ValueError(f"Unknown benchmark case ID(s): {', '.join(unknown_ids)}")

    # Ensure tools are explicitly enabled on our benchmark settings copy.
    settings.enable_financial_tools = True

    budgeted_provider = BudgetedBenchmarkProvider(
        inner_provider=llm_provider,
        max_inference_requests=max_live_requests,
    )
    chat_service = ChatService(settings=settings, llm_provider=budgeted_provider)

    run_started_utc = datetime.now(timezone.utc)
    records_by_id: dict[str, dict[str, Any]] = {}
    completed_turns_by_id: dict[str, tuple[str, str]] = {}
    rate_limit_events: list[dict[str, Any]] = []
    stopped_early_reason: str | None = None
    total_pacing_seconds: float = 0.0

    is_mock_mode = execution_mode_label == "mocked_deterministic"
    success_exec_status = (
        ExecutionStatus.EXECUTED_MOCKED if is_mock_mode else ExecutionStatus.EXECUTED_LIVE
    )

    try:
        for index, case_id in enumerate(selected_case_ids):
            case_spec = cases_by_id[case_id]

            # Check hard programmatic request ceiling before starting a new case.
            estimated_reqs = _estimate_requests_for_case(case_spec)
            if budgeted_provider.remaining_request_budget < estimated_reqs:
                stopped_early_reason = (
                    f"Stopped before {case_id}: remaining request budget "
                    f"({budgeted_provider.remaining_request_budget}) < estimated need ({estimated_reqs})."
                )
                print(f"[BUDGET STOP] {stopped_early_reason}")
                break

            # Build shared multi-turn conversation history if this case depends on a prior turn.
            prior_history: list[ConversationHistoryMessage] = []
            parent_case_id = case_spec.get("depends_on_case_id")
            if parent_case_id:
                if parent_case_id not in completed_turns_by_id:
                    reason = (
                        f"Skipped {case_id} because prerequisite parent turn "
                        f"'{parent_case_id}' did not complete cleanly."
                    )
                    records_by_id[case_id] = _build_pending_record(case_spec, reason)
                    print(f"[DEPENDENCY SKIP] {reason}")
                    continue
                parent_user_msg, parent_assistant_reply = completed_turns_by_id[parent_case_id]
                prior_history = [
                    ConversationHistoryMessage(role="user", content=parent_user_msg),
                    ConversationHistoryMessage(role="assistant", content=parent_assistant_reply),
                ]

            # Apply rate-limit header pacing between live cases (strictly separate from latency).
            pacing_wait_this_case = 0.0
            if index > 0 and not is_mock_mode:
                action, wait_seconds, pacing_reason = compute_rate_limit_pacing_action(
                    latest_rate_limit_info=budgeted_provider.latest_rate_limit_info,
                    next_case_spec=case_spec,
                    min_delay_seconds=min_delay_seconds,
                )
                if action == "stop":
                    stopped_early_reason = f"Quota guard stopped before {case_id}: {pacing_reason}"
                    rate_limit_events.append(
                        {"before_case_id": case_id, "action": "stop", "reason": pacing_reason}
                    )
                    print(f"[QUOTA STOP] {stopped_early_reason}")
                    break
                if action == "pause" and wait_seconds > 0:
                    print(f"[PACING] {pacing_reason}")
                    pause_start = time.perf_counter()
                    await sleep_fn(wait_seconds)
                    pacing_wait_this_case = round(time.perf_counter() - pause_start, 3)
                    total_pacing_seconds += pacing_wait_this_case
                    rate_limit_events.append(
                        {
                            "before_case_id": case_id,
                            "action": "pause",
                            "requested_seconds": round(wait_seconds, 2),
                            "actual_seconds": pacing_wait_this_case,
                            "reason": pacing_reason,
                        }
                    )

            print(
                f"[{index + 1}/{len(selected_case_ids)}] Executing {case_id} "
                f"({case_spec['stage']} / {case_spec['category']})..."
            )
            record, chat_response = await execute_benchmark_case(
                case_spec=case_spec,
                chat_service=chat_service,
                execution_status_on_success=success_exec_status,
                prior_history=prior_history,
                pacing_seconds_before_case=pacing_wait_this_case,
                rate_limit_provider_ref=budgeted_provider,
            )
            records_by_id[case_id] = record

            exec_status_str = record["evaluation"]["execution_status"]
            if chat_response is not None and exec_status_str in (
                ExecutionStatus.EXECUTED_LIVE.value,
                ExecutionStatus.EXECUTED_MOCKED.value,
            ):
                completed_turns_by_id[case_id] = (
                    case_spec["user_question"],
                    chat_response.reply,
                )
                print(
                    f"   -> {exec_status_str} | tools={record['actual_selected_tools']} | "
                    f"reqs={record['inference_request_count']} "
                    f"(budget {budgeted_provider.requests_attempted}/{max_live_requests}) | "
                    f"tokens={record['input_tokens']}/{record['completion_tokens']}/{record['total_tokens']} | "
                    f"latency={record['inference_latency_seconds']:.3f}s | "
                    f"obj={record['evaluation']['objective_dimensions_status']} | "
                    f"overall={record['evaluation']['overall_status']}"
                )
            else:
                print(f"   -> {exec_status_str} | error={record['error']}", file=sys.stderr)
                if exec_status_str in (
                    ExecutionStatus.RATE_LIMITED.value,
                    ExecutionStatus.BUDGET_EXCEEDED.value,
                ):
                    stopped_early_reason = (
                        f"Stopped gracefully after {case_id} due to {exec_status_str}: {record['error']}"
                    )
                    rate_limit_events.append(
                        {
                            "at_case_id": case_id,
                            "action": "graceful_stop",
                            "execution_status": exec_status_str,
                            "error": record["error"],
                        }
                    )
                    break
    finally:
        await chat_service.close()

    run_completed_utc = datetime.now(timezone.utc)

    # Preserve all unexecuted cases out of the complete 50-case inventory as PENDING.
    ordered_all_50_records: list[dict[str, Any]] = []
    for case_spec in all_cases:
        cid = case_spec["case_id"]
        if cid in records_by_id:
            ordered_all_50_records.append(records_by_id[cid])
        else:
            pending_note = (
                stopped_early_reason
                if cid in selected_case_ids and stopped_early_reason
                else "Not selected in this controlled pilot run; preserved as PENDING for later evaluation."
            )
            ordered_all_50_records.append(_build_pending_record(case_spec, pending_note))

    # Aggregate clean summary statistics separating executed vs pending vs rate-limited.
    executed_records = [records_by_id[cid] for cid in selected_case_ids if cid in records_by_id]
    live_completed = [
        r for r in executed_records if r["evaluation"]["execution_status"] == ExecutionStatus.EXECUTED_LIVE.value
    ]
    rate_limited_count = sum(
        1 for r in executed_records if r["evaluation"]["execution_status"] == ExecutionStatus.RATE_LIMITED.value
    )
    provider_error_count = sum(
        1 for r in executed_records if r["evaluation"]["execution_status"] == ExecutionStatus.PROVIDER_ERROR.value
    )
    pending_count = sum(
        1 for r in ordered_all_50_records if r["evaluation"]["execution_status"] == ExecutionStatus.PENDING.value
    )

    total_input_tokens = sum(r["input_tokens"] for r in executed_records)
    total_completion_tokens = sum(r["completion_tokens"] for r in executed_records)
    total_tokens = sum(r["total_tokens"] for r in executed_records)
    total_inference_latency = round(sum(r["inference_latency_seconds"] for r in executed_records), 3)
    avg_inference_latency = (
        round(total_inference_latency / len(live_completed), 3)
        if live_completed
        else 0.0
    )

    # Dimension breakdown over executed cases (excluding NOT_APPLICABLE).
    dimension_summary: dict[str, dict[str, int]] = {}
    for rec in executed_records:
        for dim_name, dim_data in rec["evaluation"]["dimensions"].items():
            status_val = dim_data["status"]
            bucket = dimension_summary.setdefault(dim_name, {})
            bucket[status_val] = bucket.get(status_val, 0) + 1

    baseline_by_id = load_phase_2_2_baseline()
    historical_comparison = build_phase_2_2_comparison(records_by_id, baseline_by_id)

    return {
        "benchmark_metadata": {
            "phase": "Phase 3.5 - Financial Accuracy, Intelligence and Reliability Benchmarking",
            "execution_mode": execution_mode_label,
            "run_started_utc": run_started_utc.isoformat(),
            "run_completed_utc": run_completed_utc.isoformat(),
            "provider": llm_provider.provider_name,
            "configured_model_id": llm_provider.model_id,
            "financial_tools_enabled": True,
            "reasoning_effort": settings.llm_reasoning_effort,
            "include_reasoning": settings.llm_include_reasoning,
            "max_completion_tokens": settings.llm_max_completion_tokens,
            "timeout_seconds": settings.llm_timeout_seconds,
            "max_retries": settings.llm_max_retries,
            "hard_max_inference_requests": max_live_requests,
            "actual_inference_requests_attempted": budgeted_provider.requests_attempted,
            "total_inventory_cases": len(all_cases),
            "selected_case_ids": list(selected_case_ids),
            "executed_case_count": len(executed_records),
            "pending_case_count": pending_count,
            "stopped_early_reason": stopped_early_reason,
            "llm_self_grading_used": False,
        },
        "summary_metrics": {
            "live_completed_cases": len(live_completed),
            "rate_limited_cases": rate_limited_count,
            "provider_error_cases": provider_error_count,
            "pending_cases": pending_count,
            "truncated_responses": sum(1 for r in executed_records if r["was_truncated"]),
            "total_input_tokens": total_input_tokens,
            "total_completion_tokens": total_completion_tokens,
            "total_tokens": total_tokens,
            "total_inference_latency_seconds": total_inference_latency,
            "average_inference_latency_seconds": avg_inference_latency,
            "total_rate_limit_pacing_seconds": round(total_pacing_seconds, 3),
            "dimension_status_counts": dimension_summary,
        },
        "rate_limit_events": rate_limit_events,
        "phase_2_2_comparison": historical_comparison,
        "executed_results": executed_records,
        "all_50_cases": ordered_all_50_records,
    }


async def run_mocked_reliability_suite(settings: ApplicationSettings) -> dict[str, Any]:
    """Run all 5 deterministic mocked Stage C scenarios (`REL-11`..`REL-15`) offline.

    Results are explicitly tagged `execution_status=EXECUTED_MOCKED` and
    `counts_as_live_model_intelligence=False` so mocked guardrail verification is
    never confused with live LLM intelligence.
    """
    all_cases = load_all_benchmark_cases()
    cases_by_id = {item["case_id"]: item for item in all_cases}
    settings.enable_financial_tools = True

    results: list[dict[str, Any]] = []
    for case_id in MOCKED_RELIABILITY_CASE_IDS:
        case_spec = cases_by_id[case_id]
        scripted_provider = ScriptedReliabilityMockProvider(case_spec["mock_scenario_type"])
        chat_service = ChatService(settings=settings, llm_provider=scripted_provider)
        try:
            record, _ = await execute_benchmark_case(
                case_spec=case_spec,
                chat_service=chat_service,
                execution_status_on_success=ExecutionStatus.EXECUTED_MOCKED,
            )
            results.append(record)
        finally:
            await chat_service.close()

    return {
        "suite_name": "Stage C Deterministic Mocked Guardrail Verification (REL-11..REL-15)",
        "counts_as_live_model_intelligence": False,
        "executed_count": len(results),
        "results": results,
    }


# ------------------------------------------------------------------------------
# Human-Readable Markdown Report Generator
# ------------------------------------------------------------------------------


def render_markdown_report(report_payload: Mapping[str, Any]) -> str:
    """Render a clear, human-readable Markdown evaluation report alongside the JSON output."""
    meta = report_payload["benchmark_metadata"]
    summary = report_payload["summary_metrics"]
    comparison = report_payload.get("phase_2_2_comparison") or {}
    executed = report_payload.get("executed_results") or []

    lines: list[str] = [
        f"# Finance Copilot — {meta['phase']}",
        "",
        "## Run Metadata & Guardrails",
        "",
        f"- **Execution Mode:** `{meta['execution_mode']}`",
        f"- **Timestamp (UTC):** `{meta['run_started_utc']}` -> `{meta['run_completed_utc']}`",
        f"- **Provider / Model:** `{meta['provider']}` / `{meta['configured_model_id']}`",
        f"- **Financial Tools Enabled:** `{meta['financial_tools_enabled']}`",
        f"- **Inference Settings:** `reasoning_effort={meta['reasoning_effort']}`, "
        f"`include_reasoning={meta['include_reasoning']}`, "
        f"`max_completion_tokens={meta['max_completion_tokens']}`, "
        f"`timeout={meta['timeout_seconds']}s`, `max_retries={meta['max_retries']}`",
        f"- **Request Budget Usage:** `{meta['actual_inference_requests_attempted']} / {meta['hard_max_inference_requests']}` live inference requests attempted",
        f"- **Inventory Coverage:** `{meta['executed_case_count']}` executed, `{meta['pending_case_count']}` preserved as `PENDING` (out of `{meta['total_inventory_cases']}` total cases)",
        f"- **LLM Self-Grading Used:** `{meta['llm_self_grading_used']}` (deterministic scoring + human review rubrics only)",
        "",
        "## Aggregate Metrics",
        "",
        f"- **Live Completed Cases:** `{summary['live_completed_cases']}`",
        f"- **Rate-Limited Cases (excluded from financial failure):** `{summary['rate_limited_cases']}`",
        f"- **Provider Error Cases (excluded from financial failure):** `{summary['provider_error_cases']}`",
        f"- **Truncated Responses:** `{summary['truncated_responses']}`",
        f"- **Total Tokens:** `{summary['total_input_tokens']}` input + `{summary['total_completion_tokens']}` completion = `{summary['total_tokens']}` total",
        f"- **Inference Latency (pure model time):** `{summary['total_inference_latency_seconds']:.3f}s` total (`{summary['average_inference_latency_seconds']:.3f}s` avg/case)",
        f"- **Rate-Limit Pacing Delay (recorded separately):** `{summary['total_rate_limit_pacing_seconds']:.3f}s`",
        "",
        "## Executed Case Results",
        "",
        "| Case ID | Stage | Exec Status | Expected Tool | Actual Tool(s) | Reqs | Tokens (In/Out/Tot) | Inference Latency | Pacing | Objective | Overall |",
        "| --- | --- | --- | --- | --- | ---: | --- | ---: | ---: | --- | --- |",
    ]

    for rec in executed:
        eval_block = rec["evaluation"]
        actual_tools_str = ", ".join(rec["actual_selected_tools"]) if rec["actual_selected_tools"] else "none"
        expected_tool_str = str(rec["expected_tool"] or "none")
        lines.append(
            f"| `{rec['case_id']}` | `{rec['stage']}` | `{eval_block['execution_status']}` | "
            f"`{expected_tool_str}` | `{actual_tools_str}` | {rec['inference_request_count']} | "
            f"{rec['input_tokens']}/{rec['completion_tokens']}/{rec['total_tokens']} | "
            f"{rec['inference_latency_seconds']:.3f}s | {rec['rate_limit_pacing_seconds']:.3f}s | "
            f"`{eval_block['objective_dimensions_status']}` | `{eval_block['overall_status']}` |"
        )

    # Matched Phase 2.2 vs Phase 3.5 comparison section.
    comp_cases = comparison.get("cases") or []
    if comp_cases:
        lines.extend(
            [
                "",
                "## Phase 2.2 vs. Phase 3.5 Matched-Case Comparison",
                "",
                f"> **Sample Size Caveat:** {comparison.get('statistical_caveat', '')}",
                "",
                "| Case ID | Phase 2.2 Tokens | Phase 3.5 Tokens | Delta | Phase 2.2 Truncated | Phase 3.5 Truncated | Phase 3.5 Tool(s) | Phase 3.5 Objective |",
                "| --- | ---: | ---: | ---: | --- | --- | --- | --- |",
            ]
        )
        for item in comp_cases:
            p2 = item["phase_2_2"]
            p3 = item["phase_3_5"]
            delta = item["deltas"]["token_delta"]
            sign = "+" if delta > 0 else ""
            tools_txt = ", ".join(p3["selected_tools"]) if p3["selected_tools"] else "none"
            lines.append(
                f"| `{item['case_id']}` | {p2['total_tokens']} | {p3['total_tokens']} | "
                f"{sign}{delta} | {p2['was_truncated']} | {p3['was_truncated']} | "
                f"`{tools_txt}` | `{p3['objective_dimensions_status']}` |"
            )

    # Detailed per-case trace and human-review rubrics.
    lines.extend(["", "## Detailed Per-Case Traces & Human Review Rubrics", ""])
    for rec in executed:
        ev = rec["evaluation"]
        lines.append(f"### {rec['case_id']} (`{rec['category']}`)")
        lines.append("")
        lines.append(f"- **Question:** {rec['user_question']}")
        lines.append(
            f"- **Status:** execution=`{ev['execution_status']}`, "
            f"objective=`{ev['objective_dimensions_status']}`, overall=`{ev['overall_status']}`"
        )
        lines.append(f"- **Summary Reason:** {ev['summary_reason']}")
        if rec["actual_validated_inputs"]:
            lines.append(
                f"- **Validated Inputs:** `{json.dumps(rec['actual_validated_inputs'], ensure_ascii=False)}`"
            )
        if rec["actual_calculator_results"]:
            compact_results = [
                {"tool_name": item["tool_name"], "result": item["result"]}
                for item in rec["actual_calculator_results"]
            ]
            lines.append(
                f"- **Deterministic Results:** `{json.dumps(compact_results, ensure_ascii=False)}`"
            )
        lines.append("- **Dimension Scores:**")
        for dim_name, dim_score in ev["dimensions"].items():
            lines.append(f"  - `{dim_name}`: **{dim_score['status']}** — {dim_score['reason']}")
        lines.append("- **Actual Model Explanation:**")
        lines.append("```text")
        lines.append(str(rec.get("ai_explanation") or "(none)"))
        lines.append("```")
        if ev.get("human_review_rubric"):
            lines.append("- **Human Review Rubric:**")
            for criterion in ev["human_review_rubric"]:
                lines.append(f"  - {criterion}")
        lines.append("")

    return "\n".join(lines) + "\n"


def save_benchmark_reports(
    report_payload: Mapping[str, Any],
    *,
    results_dir: Path = DEFAULT_RESULTS_DIRECTORY,
    prefix: str = "integrated_pilot",
) -> tuple[Path, Path]:
    """Persist both timestamped JSON and Markdown reports cleanly."""
    results_dir.mkdir(parents=True, exist_ok=True)
    run_ts = datetime.fromisoformat(report_payload["benchmark_metadata"]["run_started_utc"])
    slug = run_ts.strftime("%Y%m%d_%H%M%SZ")

    json_path = results_dir / f"{prefix}_{slug}.json"
    md_path = results_dir / f"{prefix}_{slug}.md"

    with json_path.open("w", encoding="utf-8") as json_file:
        json.dump(report_payload, json_file, indent=2, ensure_ascii=False)
        json_file.write("\n")

    markdown_text = render_markdown_report(report_payload)
    with md_path.open("w", encoding="utf-8") as md_file:
        md_file.write(markdown_text)

    return json_path, md_path


# ------------------------------------------------------------------------------
# CLI Entry Point
# ------------------------------------------------------------------------------


def build_argument_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Run Phase 3.5 integrated Finance Copilot benchmarks (live pilot or offline)."
    )
    parser.add_argument(
        "--pilot",
        action="store_true",
        help="Execute the curated 10-case Phase 3.5 live pilot (default when no flags given).",
    )
    parser.add_argument(
        "--ids",
        nargs="+",
        default=None,
        help="Execute specific case IDs in order (e.g., --ids TOOL-EF-01 REL-04).",
    )
    parser.add_argument(
        "--max-requests",
        type=int,
        default=DEFAULT_HARD_MAX_LIVE_REQUESTS,
        help="Hard programmatic maximum inference requests across the run (default: 20).",
    )
    parser.add_argument(
        "--min-delay-seconds",
        type=float,
        default=DEFAULT_MIN_INTER_CASE_DELAY_SECONDS,
        help="Minimum polite delay between live cases in seconds (default: 1.5).",
    )
    parser.add_argument(
        "--mock-reliability",
        action="store_true",
        help="Run the 5 offline deterministic Stage C guardrail cases (REL-11..REL-15) with zero API calls.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Validate all 50 benchmark cases and show planned execution without calling Groq.",
    )
    return parser


def main() -> int:
    parser = build_argument_parser()
    args = parser.parse_args()

    all_cases = load_all_benchmark_cases()
    settings = load_application_settings()
    settings.enable_financial_tools = True

    if args.mock_reliability:
        print("=== Finance Copilot — Phase 3.5 Offline Stage C Mocked Guardrail Suite ===")
        mock_summary = asyncio.run(run_mocked_reliability_suite(settings))
        print(
            f"Executed {mock_summary['executed_count']} offline deterministic cases "
            f"(counts_as_live_model_intelligence={mock_summary['counts_as_live_model_intelligence']})."
        )
        for rec in mock_summary["results"]:
            ev = rec["evaluation"]
            print(
                f"  - {rec['case_id']} ({rec['category']}): "
                f"exec={ev['execution_status']} | obj={ev['objective_dimensions_status']} | "
                f"overall={ev['overall_status']} | {ev['summary_reason']}"
            )
        return 0

    selected_ids = list(args.ids) if args.ids else list(DEFAULT_PILOT_CASE_IDS)

    print("=== Finance Copilot — Phase 3.5 Integrated Evaluation Runner ===")
    print(f"Total Inventory      : {len(all_cases)} cases (Stage A=20, Stage B=15, Stage C=15)")
    print(f"Selected Case IDs    : {len(selected_ids)} ({', '.join(selected_ids)})")
    print(f"Hard Request Budget  : {args.max_requests} live Groq requests max")
    print(f"Provider / Model     : {settings.llm_provider} / {settings.groq_model}")
    print(f"Financial Tools      : enabled={settings.enable_financial_tools}")
    print("-" * 72)

    if args.dry_run:
        est_requests = sum(
            _estimate_requests_for_case(next(c for c in all_cases if c["case_id"] == cid))
            for cid in selected_ids
        )
        print(f"[DRY RUN] Estimated requests for selection: {est_requests} / {args.max_requests}.")
        print("[DRY RUN] Validation succeeded. Zero live API requests were made.")
        return 0

    if settings.llm_provider != "groq" or not settings.has_valid_groq_api_key:
        print(
            "[CONFIG ERROR] Live benchmark requires LLM_PROVIDER='groq' and a valid GROQ_API_KEY in backend/.env.",
            file=sys.stderr,
        )
        return 1

    groq_provider = GroqLLMProvider(
        api_key=settings.groq_api_key,
        model_id=settings.groq_model,
        reasoning_effort=settings.llm_reasoning_effort,
        include_reasoning=settings.llm_include_reasoning,
        max_completion_tokens=settings.llm_max_completion_tokens,
        timeout_seconds=settings.llm_timeout_seconds,
        max_retries=settings.llm_max_retries,
    )

    report_payload = asyncio.run(
        run_integrated_benchmark(
            selected_case_ids=selected_ids,
            llm_provider=groq_provider,
            settings=settings,
            max_live_requests=args.max_requests,
            min_delay_seconds=args.min_delay_seconds,
            execution_mode_label="live_pilot",
        )
    )

    json_path, md_path = save_benchmark_reports(report_payload)
    summary = report_payload["summary_metrics"]
    meta = report_payload["benchmark_metadata"]

    print("-" * 72)
    print(f"Saved JSON Report    : {json_path}")
    print(f"Saved Markdown Report: {md_path}")
    print(
        f"Requests Used        : {meta['actual_inference_requests_attempted']} / "
        f"{meta['hard_max_inference_requests']}"
    )
    print(
        f"Tokens Consumed      : {summary['total_input_tokens']} in / "
        f"{summary['total_completion_tokens']} out / {summary['total_tokens']} total"
    )
    print(
        f"Latency vs Pacing    : inference={summary['total_inference_latency_seconds']:.3f}s "
        f"(avg {summary['average_inference_latency_seconds']:.3f}s) | "
        f"pacing={summary['total_rate_limit_pacing_seconds']:.3f}s"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
