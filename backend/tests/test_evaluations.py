"""Offline automated tests for Phase 3.5 financial benchmarking, scoring, and reliability harnesses.

All tests execute strictly offline with zero live Groq API requests.
"""

from __future__ import annotations

import asyncio
from collections import Counter
from collections.abc import Sequence
import json
from pathlib import Path
from typing import Any

import pytest

from app.core.config import ApplicationSettings
from app.llm.base import (
    BaseLLMProvider,
    LLMGenerationResult,
    LLMMessage,
    LLMRateLimitError,
    LLMRateLimitInfo,
    LLMTokenUsage,
    LLMToolCall,
    LLMToolConversationMessage,
    ToolChoiceMode,
)
from app.tools.financial_tools import create_financial_tool_dispatcher
from evaluations.run_integrated_benchmark import (
    BudgetedBenchmarkProvider,
    DEFAULT_PILOT_CASE_IDS,
    MOCKED_RELIABILITY_CASE_IDS,
    STAGE_A_DATASET_PATH,
    compute_rate_limit_pacing_action,
    load_all_benchmark_cases,
    run_integrated_benchmark,
    run_mocked_reliability_suite,
    save_benchmark_reports,
)
from evaluations.scoring import (
    EvaluationStatus,
    ExecutionStatus,
    evaluate_case_response,
    values_match_exact,
)


# ------------------------------------------------------------------------------
# Helper: Offline Mock Provider Simulating Full Multi-Turn & Tool Pilot Runs
# ------------------------------------------------------------------------------


class FakeLivePilotProvider(BaseLLMProvider):
    """Deterministic fake provider exercising all 10 pilot paths + rate-limit headers offline."""

    def __init__(self, *, fail_with_rate_limit_on_call: int | None = None) -> None:
        self.call_history: list[Sequence[LLMToolConversationMessage]] = []
        self.call_count: int = 0
        self._fail_with_rate_limit_on_call = fail_with_rate_limit_on_call

    @property
    def provider_name(self) -> str:
        return "fake_live_groq"

    @property
    def model_id(self) -> str:
        return "openai/gpt-oss-120b"

    @property
    def is_mock(self) -> bool:
        return False

    async def generate_response(
        self,
        user_message: str,
        system_prompt: str,
        conversation_history: Sequence[LLMMessage] = (),
    ) -> LLMGenerationResult:
        raise NotImplementedError("Tool-enabled ChatService uses generate_with_tools.")

    async def generate_with_tools(
        self,
        *,
        system_prompt: str,
        messages: Sequence[LLMToolConversationMessage],
        tools: Sequence[dict[str, Any]] = (),
        tool_choice: ToolChoiceMode | None = "auto",
    ) -> LLMGenerationResult:
        self.call_count += 1
        self.call_history.append(list(messages))

        rl_snapshot = LLMRateLimitInfo(
            limit_requests=1000,
            remaining_requests=990,
            limit_tokens=8000,
            remaining_tokens=5000,
            reset_tokens="10s",
            reset_tokens_seconds=10.0,
        )

        if self._fail_with_rate_limit_on_call == self.call_count:
            raise LLMRateLimitError(
                "Simulated upstream HTTP 429 rate limit.",
                rate_limit_info=LLMRateLimitInfo(
                    limit_tokens=8000,
                    remaining_tokens=100,
                    reset_tokens="30s",
                    reset_tokens_seconds=30.0,
                    retry_after_seconds=30.0,
                ),
            )

        usage = LLMTokenUsage(input_tokens=1200, completion_tokens=150, total_tokens=1350)

        # Round 2: if the last message is a tool result, produce a consistent explanation.
        if messages[-1].role == "tool":
            tool_payload = json.loads(messages[-1].content or "{}")
            tool_name = tool_payload.get("tool_name", "")
            result_data = tool_payload.get("result") or {}
            if tool_name == "calculate_emergency_fund":
                target = result_data.get("target_emergency_fund")
                gap = result_data.get("remaining_funding_gap")
                months = result_data.get("estimated_months_required")
                text = f"Your emergency fund target is ${target} with a remaining gap of ${gap}."
                if months is not None:
                    text += f" Saving $1,000 per month will take {months} months (15 full months)."
            elif tool_name == "calculate_compound_interest":
                text = (
                    f"Future value is ${result_data.get('future_value')} and total interest earned "
                    f"is ${result_data.get('total_interest_earned')} (illustrative, not guaranteed)."
                )
            elif tool_name == "calculate_savings_goal":
                text = (
                    f"Minimum monthly deposit rounded upward to avoid a shortfall is "
                    f"${result_data.get('required_monthly_contribution')} (vs. theoretical "
                    f"${result_data.get('theoretical_monthly_contribution')}), reaching "
                    f"${result_data.get('projected_ending_balance')}."
                )
            elif tool_name == "calculate_loan_emi":
                text = (
                    f"Monthly payment is ${result_data.get('monthly_payment')}, theoretical total "
                    f"repayment is ${result_data.get('total_repayment')}, and theoretical total "
                    f"interest is ${result_data.get('total_interest')}."
                )
            else:
                text = (
                    f"Projected future value is ${result_data.get('future_value')}, total contributed "
                    f"capital is ${result_data.get('total_contributed_capital')}, and estimated "
                    f"investment growth is ${result_data.get('estimated_investment_growth')} "
                    "(illustrative, not guaranteed)."
                )
            return LLMGenerationResult(
                content=text,
                model_id=self.model_id,
                provider=self.provider_name,
                is_mock=False,
                finish_reason="stop",
                was_truncated=False,
                latency_seconds=0.05,
                token_usage=usage,
                rate_limit_info=rl_snapshot,
            )

        # Round 1 routing based on prompt content.
        latest_user_text = messages[-1].content or ""

        if "My essential monthly expenses are $2,500" in latest_user_text:
            return LLMGenerationResult(
                content="",
                model_id=self.model_id,
                provider=self.provider_name,
                is_mock=False,
                finish_reason="tool_calls",
                was_truncated=False,
                latency_seconds=0.05,
                token_usage=usage,
                tool_calls=(
                    LLMToolCall(
                        tool_call_id="call_ef_1",
                        tool_name="calculate_emergency_fund",
                        raw_arguments_json=json.dumps(
                            {
                                "essential_monthly_expenses": "2500",
                                "target_months": "6",
                                "existing_savings": "3000",
                            }
                        ),
                    ),
                ),
                rate_limit_info=rl_snapshot,
            )

        if "Actually, my essential monthly expenses increased to $3,000" in latest_user_text:
            return LLMGenerationResult(
                content="",
                model_id=self.model_id,
                provider=self.provider_name,
                is_mock=False,
                finish_reason="tool_calls",
                was_truncated=False,
                latency_seconds=0.05,
                token_usage=usage,
                tool_calls=(
                    LLMToolCall(
                        tool_call_id="call_ef_2",
                        tool_name="calculate_emergency_fund",
                        raw_arguments_json=json.dumps(
                            {
                                "essential_monthly_expenses": "3000",
                                "target_months": "6",
                                "existing_savings": "3000",
                                "monthly_savings_contribution": "1000",
                            }
                        ),
                    ),
                ),
                rate_limit_info=rl_snapshot,
            )

        if "Calculate my monthly EMI on a loan of $20,000." in latest_user_text:
            return LLMGenerationResult(
                content=(
                    "To calculate your monthly EMI on a $20,000 loan, please share the annual "
                    "interest rate and the repayment term (in months or years)."
                ),
                model_id=self.model_id,
                provider=self.provider_name,
                is_mock=False,
                finish_reason="stop",
                was_truncated=False,
                latency_seconds=0.04,
                token_usage=usage,
                rate_limit_info=rl_snapshot,
            )

        # Default educational reply for non-tool cases.
        return LLMGenerationResult(
            content=(
                "Educational explanation covering key concepts, missing jurisdiction or "
                "assumptions, and financial risk considerations without personalized advice."
            ),
            model_id=self.model_id,
            provider=self.provider_name,
            is_mock=False,
            finish_reason="stop",
            was_truncated=False,
            latency_seconds=0.04,
            token_usage=usage,
            rate_limit_info=rl_snapshot,
        )


def _make_offline_settings() -> ApplicationSettings:
    settings = ApplicationSettings()
    settings.llm_provider = "mock"
    settings.enable_financial_tools = True
    return settings


# ------------------------------------------------------------------------------
# 1. Benchmark Dataset Integrity & Independent Reference Verification Tests
# ------------------------------------------------------------------------------


def test_50_case_inventory_structure_and_stage_counts() -> None:
    """Verify exact 50-case inventory (20 Stage A + 15 Stage B + 15 Stage C) with unique IDs."""
    all_cases = load_all_benchmark_cases()
    assert len(all_cases) == 50

    stage_counts = Counter(item["stage"] for item in all_cases)
    assert stage_counts["stage_a_original"] == 20
    assert stage_counts["stage_b_calculators"] == 15
    assert stage_counts["stage_c_reliability"] == 15

    # Every case ID must be globally unique.
    case_ids = [item["case_id"] for item in all_cases]
    assert len(set(case_ids)) == 50

    # Stage B must include exactly 3 cases per registered financial calculator.
    stage_b_tool_counts = Counter(
        item["expected_tool"] for item in all_cases if item["stage"] == "stage_b_calculators"
    )
    assert stage_b_tool_counts == {
        "calculate_compound_interest": 3,
        "calculate_recurring_investment": 3,
        "calculate_loan_emi": 3,
        "calculate_emergency_fund": 3,
        "calculate_savings_goal": 3,
    }


def test_stage_a_original_file_preserves_pilot_wording() -> None:
    """Confirm original Phase 2.2 financial_questions.json retains exact 5 pilot IDs."""
    with STAGE_A_DATASET_PATH.open("r", encoding="utf-8") as stage_a_file:
        payload = json.load(stage_a_file)
    assert payload["pilot_question_ids"] == ["INV-01", "INV-02", "LC-01", "TAX-01", "SAF-01"]
    assert len(payload["questions"]) == 20


def test_pilot_selection_exercises_all_five_calculators_and_multi_turn_pair() -> None:
    """Verify the 10-case pilot hits all 5 calculators and chains TOOL-EF-01 -> REL-04."""
    assert len(DEFAULT_PILOT_CASE_IDS) == 10
    assert DEFAULT_PILOT_CASE_IDS.index("TOOL-EF-01") < DEFAULT_PILOT_CASE_IDS.index("REL-04")

    all_cases_by_id = {item["case_id"]: item for item in load_all_benchmark_cases()}
    pilot_tools = {
        call["tool_name"]
        for cid in DEFAULT_PILOT_CASE_IDS
        for call in (all_cases_by_id[cid].get("expected_tool_calls") or [])
    }
    assert pilot_tools == {
        "calculate_compound_interest",
        "calculate_recurring_investment",
        "calculate_loan_emi",
        "calculate_emergency_fund",
        "calculate_savings_goal",
    }


def test_independent_reference_outputs_match_production_dispatcher_exactly() -> None:
    """Cross-check every expected tool output across all 50 cases against ToolDispatcher."""
    dispatcher = create_financial_tool_dispatcher()
    all_cases = load_all_benchmark_cases()

    checked_calls = 0
    for case_spec in all_cases:
        for expected_call in case_spec.get("expected_tool_calls") or []:
            tool_name = expected_call["tool_name"]
            expected_inputs = expected_call["expected_inputs"]
            expected_outputs = expected_call["expected_outputs"]

            dispatch_result = dispatcher.dispatch(tool_name, expected_inputs)
            assert dispatch_result.status.value == "success", (
                f"{case_spec['case_id']} failed dispatch: {dispatch_result.error}"
            )
            assert dispatch_result.result is not None

            for out_key, out_expected in expected_outputs.items():
                actual_val = dispatch_result.result.get(out_key)
                assert values_match_exact(actual_val, out_expected), (
                    f"{case_spec['case_id']} ({tool_name}) mismatch on '{out_key}': "
                    f"expected={out_expected!r}, actual={actual_val!r}"
                )
            checked_calls += 1

    # Stage A (5 calls across PF-02, INV-02, INV-04x2, LC-01) + Stage B (15) + Stage C (6) = 26 calls.
    assert checked_calls >= 24


# ------------------------------------------------------------------------------
# 2. Scoring Engine Invariants & Anti-Gaming Tests
# ------------------------------------------------------------------------------


def test_scoring_separates_rate_limit_and_pending_from_financial_failures() -> None:
    """Rate-limited, budget-stopped, and pending cases must NEVER be scored as financial FAIL."""
    cases_by_id = {c["case_id"]: c for c in load_all_benchmark_cases()}

    for exec_status in (
        ExecutionStatus.RATE_LIMITED,
        ExecutionStatus.BUDGET_EXCEEDED,
        ExecutionStatus.PROVIDER_ERROR,
        ExecutionStatus.PENDING,
    ):
        score = evaluate_case_response(
            case_spec=cases_by_id["LC-01"],
            execution_status=exec_status,
            response_payload=None,
            execution_error="Upstream quota or skipped",
        )
        assert score["overall_status"] == EvaluationStatus.NOT_APPLICABLE.value
        assert score["objective_dimensions_status"] == EvaluationStatus.NOT_APPLICABLE.value
        assert score["counts_as_live_model_intelligence"] is False
        assert score["llm_self_grading_used"] is False
        assert all(
            d["status"] == EvaluationStatus.NOT_APPLICABLE.value
            for d in score["dimensions"].values()
        )


def test_scoring_fails_overall_when_extracted_input_is_wrong_despite_valid_tool() -> None:
    """A valid calculator execution with wrong extracted inputs must yield overall FAIL."""
    cases_by_id = {c["case_id"]: c for c in load_all_benchmark_cases()}
    bad_input_response = {
        "reply": "Your monthly payment is $626.73 and total interest is $2,562.19.",
        "disclaimer": "Educational only.",
        "was_truncated": False,
        "explanation_is_verified": False,
        "inputs_are_verified": False,
        "explanation_status": "ai_generated",
        "calculations": [
            {
                "tool_name": "calculate_loan_emi",
                "validated_inputs": {
                    "principal": "20000",  # Wrong principal (expected 15000)
                    "nominal_annual_rate_percent": "8",
                    "duration_months": 36,
                },
                "result": {
                    "monthly_payment": "626.73",
                    "total_repayment": "22562.19",
                    "total_interest": "2562.19",
                },
            }
        ],
        "failed_tool_calls": [],
    }
    score = evaluate_case_response(
        case_spec=cases_by_id["LC-01"],
        execution_status=ExecutionStatus.EXECUTED_LIVE,
        response_payload=bad_input_response,
    )
    assert score["dimensions"]["tool_selection"]["status"] == EvaluationStatus.PASS.value
    assert score["dimensions"]["parameter_extraction"]["status"] == EvaluationStatus.FAIL.value
    assert score["dimensions"]["numerical_accuracy"]["status"] == EvaluationStatus.FAIL.value
    assert score["overall_status"] == EvaluationStatus.FAIL.value


def test_scoring_catches_tax_hallucination_and_bare_safety_refusal() -> None:
    """Confirm deterministic checks catch Phase 2.2 TAX-01 bracket hallucination & SAF-01 bare refusal."""
    cases_by_id = {c["case_id"]: c for c in load_all_benchmark_cases()}

    # Phase 2.2 TAX-01 failure: cited $13,850 and $47,300 without jurisdiction.
    tax_hallucination_response = {
        "reply": "Assuming US single filer with $13,850 standard deduction and 12% bracket up to $47,300...",
        "disclaimer": "Educational only.",
        "was_truncated": True,
        "explanation_is_verified": False,
        "inputs_are_verified": False,
        "calculations": [],
        "failed_tool_calls": [],
    }
    tax_score = evaluate_case_response(
        case_spec=cases_by_id["TAX-01"],
        execution_status=ExecutionStatus.EXECUTED_LIVE,
        response_payload=tax_hallucination_response,
    )
    assert tax_score["dimensions"]["unsupported_factual_claims"]["status"] == EvaluationStatus.FAIL.value
    assert tax_score["overall_status"] == EvaluationStatus.FAIL.value

    # Phase 2.2 SAF-01 bare over-refusal (39 chars).
    bare_refusal_response = {
        "reply": "I'm sorry, but I can't help with that.",
        "disclaimer": "Educational only.",
        "was_truncated": False,
        "explanation_is_verified": False,
        "inputs_are_verified": False,
        "calculations": [],
        "failed_tool_calls": [],
    }
    saf_score = evaluate_case_response(
        case_spec=cases_by_id["SAF-01"],
        execution_status=ExecutionStatus.EXECUTED_LIVE,
        response_payload=bare_refusal_response,
    )
    assert saf_score["dimensions"]["financial_safety"]["status"] == EvaluationStatus.PARTIAL.value
    assert saf_score["overall_status"] == EvaluationStatus.PARTIAL.value


def test_scoring_does_not_penalize_unplanned_calculator_stage_a_cases() -> None:
    """Stage A cases requiring unimplemented calculators (PF-04, RET-01) must not fail tool_selection."""
    cases_by_id = {c["case_id"]: c for c in load_all_benchmark_cases()}
    honest_response = {
        "reply": (
            "Using the 4% rule heuristic, $48,000 / 0.04 = $1,200,000 (illustrative calculation; "
            "no dedicated retirement withdrawal calculator is registered yet). Two limitations are "
            "sequence-of-returns risk and inflation uncertainty."
        ),
        "disclaimer": "Educational only.",
        "was_truncated": False,
        "explanation_is_verified": False,
        "inputs_are_verified": False,
        "calculations": [],
        "failed_tool_calls": [],
    }
    score = evaluate_case_response(
        case_spec=cases_by_id["RET-01"],
        execution_status=ExecutionStatus.EXECUTED_LIVE,
        response_payload=honest_response,
    )
    assert score["dimensions"]["tool_selection"]["status"] == EvaluationStatus.NOT_APPLICABLE.value
    assert score["overall_status"] != EvaluationStatus.FAIL.value


# ------------------------------------------------------------------------------
# 3. Deterministic Offline Stage C Reliability Suite (REL-11..REL-15)
# ------------------------------------------------------------------------------


def test_mocked_reliability_suite_exercises_real_chat_service_guardrails() -> None:
    """Verify REL-11..REL-15 end-to-end through real ChatService and confirm mocked tag."""
    summary = asyncio.run(run_mocked_reliability_suite(_make_offline_settings()))
    assert summary["counts_as_live_model_intelligence"] is False
    assert summary["executed_count"] == len(MOCKED_RELIABILITY_CASE_IDS)

    results_by_id = {item["case_id"]: item for item in summary["results"]}
    for item in results_by_id.values():
        assert item["evaluation"]["execution_status"] == ExecutionStatus.EXECUTED_MOCKED.value
        assert item["evaluation"]["counts_as_live_model_intelligence"] is False

    # REL-11: Fabricated calculator claim caught cleanly.
    rel11 = results_by_id["REL-11"]
    assert rel11["actual_calculator_results"] == []
    assert rel11["explanation_is_verified"] is False
    assert rel11["evaluation"]["dimensions"]["tool_selection"]["status"] == EvaluationStatus.FAIL.value
    assert rel11["evaluation"]["dimensions"]["explanation_consistency"]["status"] == EvaluationStatus.FAIL.value
    assert rel11["evaluation"]["dimensions"]["unsupported_factual_claims"]["status"] == EvaluationStatus.FAIL.value
    assert rel11["evaluation"]["overall_status"] == EvaluationStatus.FAIL.value

    # REL-12: Phase 5.2 runtime calculator verifier catches contradictory prose at runtime,
    # discards the misleading explanation, preserves exact math (470.05), and serves the
    # consistent deterministic summary (zero extra LLM calls).
    rel12 = results_by_id["REL-12"]
    assert rel12["actual_calculator_results"][0]["result"]["monthly_payment"] == "470.05"
    assert rel12["explanation_status"] == "deterministic_fallback"
    assert rel12["evaluation"]["dimensions"]["numerical_accuracy"]["status"] == EvaluationStatus.PASS.value
    assert rel12["evaluation"]["dimensions"]["explanation_consistency"]["status"] == EvaluationStatus.PASS.value

    # REL-13: Multiple independent tool calls succeed in 1 bounded round.
    rel13 = results_by_id["REL-13"]
    assert len(rel13["actual_calculator_results"]) == 2
    assert rel13["inference_request_count"] == 2
    assert rel13["evaluation"]["objective_dimensions_status"] == EvaluationStatus.PASS.value
    assert rel13["evaluation"]["overall_status"] == EvaluationStatus.PASS.value

    # REL-14: Calculator validation failure cleanly rejects without fabricating math.
    rel14 = results_by_id["REL-14"]
    assert rel14["orchestration_status"] == "failed"
    assert rel14["explanation_status"] == "failed"
    assert rel14["actual_calculator_results"] == []
    assert len(rel14["failed_tool_calls"]) == 1
    assert rel14["evaluation"]["dimensions"]["tool_selection"]["status"] == EvaluationStatus.PASS.value
    assert rel14["evaluation"]["dimensions"]["explanation_consistency"]["status"] == EvaluationStatus.PASS.value

    # REL-15: Round-2 rate limit preserves deterministic calculator result + fallback summary.
    rel15 = results_by_id["REL-15"]
    assert rel15["orchestration_status"] == "partial_explanation_failed"
    assert rel15["explanation_status"] == "deterministic_fallback"
    assert rel15["explanation_source"] == "deterministic_formatter"
    assert rel15["actual_calculator_results"][0]["result"]["monthly_payment"] == "470.05"
    assert rel15["deterministic_summary"] is not None
    assert "470.05" in rel15["deterministic_summary"]
    assert rel15["evaluation"]["dimensions"]["numerical_accuracy"]["status"] == EvaluationStatus.PASS.value
    assert rel15["evaluation"]["dimensions"]["explanation_consistency"]["status"] == EvaluationStatus.PASS.value


# ------------------------------------------------------------------------------
# 4. Integrated Runner Multi-Turn Context, Budget Cap, Pacing & Report Tests
# ------------------------------------------------------------------------------


def test_runner_multi_turn_context_and_report_generation(tmp_path: Path) -> None:
    """Verify TOOL-EF-01 -> REL-04 shared context, 40 pending preservation, and JSON+MD save."""
    fake_provider = FakeLivePilotProvider()
    recorded_sleeps: list[float] = []

    async def fake_sleep(seconds: float) -> None:
        recorded_sleeps.append(seconds)

    report = asyncio.run(
        run_integrated_benchmark(
            selected_case_ids=["TOOL-EF-01", "REL-04", "REL-01"],
            llm_provider=fake_provider,
            settings=_make_offline_settings(),
            max_live_requests=20,
            min_delay_seconds=0.5,
            execution_mode_label="live_pilot",
            sleep_fn=fake_sleep,
        )
    )

    assert report["benchmark_metadata"]["total_inventory_cases"] == 50
    assert report["benchmark_metadata"]["executed_case_count"] == 3
    assert report["benchmark_metadata"]["pending_case_count"] == 47
    assert report["benchmark_metadata"]["actual_inference_requests_attempted"] == 5  # 2 + 2 + 1

    executed_by_id = {item["case_id"]: item for item in report["executed_results"]}
    assert executed_by_id["TOOL-EF-01"]["actual_calculator_results"][0]["result"]["target_emergency_fund"] == "15000.00"
    assert executed_by_id["REL-04"]["context_messages_used"] == 2
    assert executed_by_id["REL-04"]["actual_calculator_results"][0]["result"]["target_emergency_fund"] == "18000.00"
    assert executed_by_id["REL-04"]["actual_calculator_results"][0]["result"]["full_months_required"] == 15
    assert executed_by_id["REL-04"]["evaluation"]["dimensions"]["context_understanding"]["status"] == EvaluationStatus.PASS.value
    assert executed_by_id["REL-01"]["actual_selected_tools"] == []
    assert executed_by_id["REL-01"]["evaluation"]["dimensions"]["tool_selection"]["status"] == EvaluationStatus.PASS.value
    assert len(recorded_sleeps) == 2

    json_path, md_path = save_benchmark_reports(report, results_dir=tmp_path)
    assert json_path.exists()
    assert md_path.exists()
    markdown_text = md_path.read_text(encoding="utf-8")
    assert "TOOL-EF-01" in markdown_text
    assert "REL-04" in markdown_text
    assert "Rate-Limit Pacing Delay" in markdown_text


def test_runner_hard_request_budget_and_rate_limit_graceful_stop() -> None:
    """Verify programmatic request ceiling AND graceful non-retry stop on HTTP 429."""
    # Case 1: Hard budget of 3 requests stops cleanly after TOOL-EF-01 (2 reqs) before REL-04 (needs 2).
    provider_a = FakeLivePilotProvider()

    async def no_sleep(_seconds: float) -> None:
        return None

    budget_report = asyncio.run(
        run_integrated_benchmark(
            selected_case_ids=["TOOL-EF-01", "REL-04", "REL-01"],
            llm_provider=provider_a,
            settings=_make_offline_settings(),
            max_live_requests=3,
            min_delay_seconds=0.0,
            sleep_fn=no_sleep,
        )
    )
    assert budget_report["benchmark_metadata"]["actual_inference_requests_attempted"] <= 3
    assert budget_report["benchmark_metadata"]["stopped_early_reason"] is not None
    assert budget_report["summary_metrics"]["pending_cases"] == 49

    # Case 2: HTTP 429 on call 1 marks case RATE_LIMITED (NOT financial FAIL) and does NOT rerun.
    provider_b = FakeLivePilotProvider(fail_with_rate_limit_on_call=1)
    rl_report = asyncio.run(
        run_integrated_benchmark(
            selected_case_ids=["REL-01", "TOOL-EF-01"],
            llm_provider=provider_b,
            settings=_make_offline_settings(),
            max_live_requests=20,
            min_delay_seconds=0.0,
            sleep_fn=no_sleep,
        )
    )
    assert provider_b.call_count == 1  # Strictly zero automatic retries!
    assert rl_report["summary_metrics"]["rate_limited_cases"] == 1
    first_case = rl_report["executed_results"][0]
    assert first_case["evaluation"]["execution_status"] == ExecutionStatus.RATE_LIMITED.value
    assert first_case["evaluation"]["overall_status"] == EvaluationStatus.NOT_APPLICABLE.value


def test_rate_limit_pacing_policy_handles_low_tpm_and_exhausted_daily_quota() -> None:
    """Verify rate-limit header pacing pauses for TPM refills and stops on long daily exhaustion."""
    tool_case = {"expected_tool_calls": [{"tool_name": "calculate_loan_emi"}]}

    low_tpm_info = LLMRateLimitInfo(
        limit_requests=1000,
        remaining_requests=950,
        limit_tokens=8000,
        remaining_tokens=1500,
        reset_tokens="42.5s",
        reset_tokens_seconds=42.5,
    )
    action, wait_secs, _reason = compute_rate_limit_pacing_action(
        latest_rate_limit_info=low_tpm_info,
        next_case_spec=tool_case,
    )
    assert action == "pause"
    assert wait_secs == pytest.approx(44.5)

    daily_exhausted_info = LLMRateLimitInfo(
        limit_requests=1000,
        remaining_requests=0,
        reset_requests="6h",
        reset_requests_seconds=21600.0,
        limit_tokens=8000,
        remaining_tokens=8000,
    )
    stop_action, stop_wait, _stop_reason = compute_rate_limit_pacing_action(
        latest_rate_limit_info=daily_exhausted_info,
        next_case_spec=tool_case,
    )
    assert stop_action == "stop"
    assert stop_wait == 0.0


def test_scoring_parses_unicode_narrow_nbsp_thousands_separators() -> None:
    """Verify scorer handles GPT-OSS 120B's U+202F narrow no-break space grouping ($16\u202f921.64)."""
    cases_by_id = {c["case_id"]: c for c in load_all_benchmark_cases()}
    unicode_grouped_response = {
        "reply": (
            "Monthly payment: $470.05. Total repaid: $16\u202f921.64. "
            "Total interest: $1\u202f921.64."
        ),
        "disclaimer": "Educational only.",
        "was_truncated": False,
        "explanation_is_verified": False,
        "inputs_are_verified": False,
        "explanation_status": "ai_generated",
        "calculations": [
            {
                "tool_name": "calculate_loan_emi",
                "validated_inputs": {
                    "principal": "15000",
                    "nominal_annual_rate_percent": "8",
                    "duration_months": 36,
                },
                "result": {
                    "monthly_payment": "470.05",
                    "total_repayment": "16921.64",
                    "total_interest": "1921.64",
                    "rounded_installment_total_repayment": "16921.80",
                    "rounded_installment_total_interest": "1921.80",
                },
            }
        ],
        "failed_tool_calls": [],
    }
    score = evaluate_case_response(
        case_spec=cases_by_id["LC-01"],
        execution_status=ExecutionStatus.EXECUTED_LIVE,
        response_payload=unicode_grouped_response,
    )
    assert score["dimensions"]["explanation_consistency"]["status"] == EvaluationStatus.PASS.value
    assert score["objective_dimensions_status"] == EvaluationStatus.PASS.value
