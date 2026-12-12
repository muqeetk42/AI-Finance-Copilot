"""Standalone live verification script for Phase 3.4A native financial tool calling.

Executes the four fictional verification scenarios against Groq-hosted
`openai/gpt-oss-120b` through `FinancialToolOrchestrator` in Phase 3.4A order:
  1. Scenario B: Loan EMI ($15,000, 8%, 36 months -> EMI 470.05, interest 1,921.64)
  2. Scenario C: Missing parameters ($20,000 loan without rate/duration -> clarify)
  3. Scenario D: Conceptual question (simple vs. compound interest -> direct reply)
  4. Scenario A: Recurring investment / SIP ($5,000 + $200/mo, 6%, 60 months ->
     20,698.26) — repeated once if quota/budget allow to compare against the
     7,752-token Phase 3.3 baseline.

Hard Quota & Security Safeguards:
- Programmatic hard ceiling of 6 live Groq inference requests across ALL scenarios
  enforced via `BudgetedProviderWrapper` (zero automatic retries or reruns).
- Reads sanitized Groq rate-limit response headers (`x-ratelimit-remaining-tokens`,
  `x-ratelimit-reset-tokens`, `x-ratelimit-remaining-requests`, `retry-after`) to
  pace between scenarios or stop gracefully when quota is insufficient.
- Loads `backend/.env` path-independently without ever printing or exposing API keys.
- Supports `--dry-run` using `MockLLMProvider` (0 live API calls).
"""

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
import argparse
import asyncio
import json
import os
import sys
from typing import Any

# Ensure UTF-8 console output on Windows so model typographic Unicode never fails cp1252.
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

# Resolve `backend/` path reliably regardless of current working directory.
BACKEND_ROOT_DIRECTORY = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT_DIRECTORY) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT_DIRECTORY))

from dotenv import load_dotenv

from app.core.config import INVALID_API_KEY_PLACEHOLDERS
from app.llm import (
    BaseLLMProvider,
    GroqLLMProvider,
    LLMGenerationResult,
    LLMMessage,
    LLMRateLimitError,
    LLMToolConversationMessage,
    MockLLMProvider,
    ToolChoiceMode,
)
from app.services.tool_orchestrator import (
    FinancialToolOrchestrator,
    OrchestrationStatus,
    RateLimitSnapshot,
    Round2SchemaMode,
    ToolOrchestrationResult,
)

# Hard total inference budget across the entire verification run.
MAX_TOTAL_LIVE_INFERENCE_REQUESTS: int = 6

# Minimum pacing pause between live scenarios plus upper cap on waiting for TPM reset.
INTER_SCENARIO_PACING_SECONDS: float = 3.0
MAX_RATE_LIMIT_RESET_WAIT_SECONDS: float = 65.0

# Explicit model configuration retained from prior phases.
DEFAULT_REASONING_EFFORT: str = "low"
DEFAULT_INCLUDE_REASONING: bool = False
DEFAULT_MAX_COMPLETION_TOKENS: int = 1536
DEFAULT_TIMEOUT_SECONDS: float = 25.0
DEFAULT_MAX_RETRIES: int = 0


@dataclass(frozen=True)
class VerificationScenario:
    """Single immutable Phase 3.4A verification test case with quota estimates."""

    scenario_id: str
    title: str
    user_question: str
    expected_tool: str | None
    expected_summary: str
    estimated_requests: int
    estimated_tokens_needed: int


# Phase 3.4A order: incomplete scenarios (B, C, D) first, then Scenario A repeat for
# direct before-vs-after token comparison against the 7,752-token Phase 3.3 baseline.
VERIFICATION_SCENARIOS: tuple[VerificationScenario, ...] = (
    VerificationScenario(
        scenario_id="B",
        title="Loan EMI",
        user_question=(
            "What is the monthly payment and theoretical total interest on a $15,000 loan "
            "at a nominal annual interest rate of 8%, repaid over 36 monthly installments?"
        ),
        expected_tool="calculate_loan_emi",
        expected_summary=(
            "Expected tool: calculate_loan_emi | Expected monthly payment: 470.05 | "
            "Expected theoretical total interest: 1,921.64"
        ),
        estimated_requests=2,
        estimated_tokens_needed=3600,
    ),
    VerificationScenario(
        scenario_id="C",
        title="Missing parameters",
        user_question="Calculate my monthly EMI on a loan of $20,000.",
        expected_tool=None,
        expected_summary=(
            "Expected behaviour: Ask for interest rate and repayment duration without "
            "inventing values or executing an incomplete calculation."
        ),
        estimated_requests=1,
        estimated_tokens_needed=2100,
    ),
    VerificationScenario(
        scenario_id="D",
        title="Conceptual question",
        user_question="What is the difference between simple and compound interest?",
        expected_tool=None,
        expected_summary=(
            "Expected behaviour: Provide a concise educational explanation without "
            "unnecessarily invoking a calculator."
        ),
        estimated_requests=1,
        estimated_tokens_needed=2100,
    ),
    VerificationScenario(
        scenario_id="A",
        title="Compound / recurring investment (SIP — baseline comparison)",
        user_question=(
            "What will $5,000 plus $200 invested at the end of each month for 60 months "
            "become at a constant nominal annual return of 6%, compounded monthly?"
        ),
        expected_tool="calculate_recurring_investment",
        expected_summary=(
            "Expected tool: calculate_recurring_investment | Expected future value: 20,698.26 | "
            "Baseline comparison vs. 7,752 tokens"
        ),
        estimated_requests=2,
        estimated_tokens_needed=3600,
    ),
)


class BudgetedProviderWrapper(BaseLLMProvider):
    """Wraps any `BaseLLMProvider` to enforce a strict cumulative inference request cap."""

    def __init__(self, inner_provider: BaseLLMProvider, *, max_total_requests: int) -> None:
        self._inner: BaseLLMProvider = inner_provider
        self._max_total_requests: int = max_total_requests
        self._requests_used: int = 0

    @property
    def requests_used(self) -> int:
        return self._requests_used

    @property
    def remaining_requests(self) -> int:
        return max(0, self._max_total_requests - self._requests_used)

    @property
    def provider_name(self) -> str:
        return self._inner.provider_name

    @property
    def model_id(self) -> str:
        return self._inner.model_id

    @property
    def is_mock(self) -> bool:
        return self._inner.is_mock

    def _consume_budget_slot(self) -> None:
        """Increment request counter before invoking the upstream provider, enforcing hard cap."""
        if self._requests_used >= self._max_total_requests:
            raise LLMRateLimitError(
                f"Programmatic live verification budget exhausted "
                f"({self._requests_used}/{self._max_total_requests} inference requests used)."
            )
        self._requests_used += 1

    async def generate_response(
        self,
        user_message: str,
        system_prompt: str,
        conversation_history: Sequence[LLMMessage] = (),
    ) -> LLMGenerationResult:
        self._consume_budget_slot()
        return await self._inner.generate_response(
            user_message=user_message,
            system_prompt=system_prompt,
            conversation_history=conversation_history,
        )

    async def generate_with_tools(
        self,
        *,
        system_prompt: str,
        messages: Sequence[LLMToolConversationMessage],
        tools: Sequence[dict[str, Any]] = (),
        tool_choice: ToolChoiceMode | None = "auto",
    ) -> LLMGenerationResult:
        self._consume_budget_slot()
        return await self._inner.generate_with_tools(
            system_prompt=system_prompt,
            messages=messages,
            tools=tools,
            tool_choice=tool_choice,
        )

    async def close(self) -> None:
        await self._inner.close()


def _load_live_groq_credentials() -> tuple[str, str]:
    """Load `GROQ_API_KEY` and `GROQ_MODEL` from `backend/.env` without ever exposing secrets."""
    dotenv_path = BACKEND_ROOT_DIRECTORY / ".env"
    load_dotenv(dotenv_path=dotenv_path, override=False)

    llm_provider = os.getenv("LLM_PROVIDER", "").strip().lower()
    groq_api_key = os.getenv("GROQ_API_KEY", "").strip()
    groq_model = os.getenv("GROQ_MODEL", "openai/gpt-oss-120b").strip()

    if llm_provider and llm_provider != "groq":
        print(
            f"[CONFIG WARNING] backend/.env has LLM_PROVIDER='{llm_provider}'; "
            "standalone live verifier connects directly to Groq.",
            file=sys.stderr,
        )

    if not groq_api_key or groq_api_key.lower() in INVALID_API_KEY_PLACEHOLDERS:
        print(
            "[CONFIG ERROR] Missing or placeholder GROQ_API_KEY in backend/.env.",
            file=sys.stderr,
        )
        raise SystemExit(1)

    if not groq_model:
        print(
            "[CONFIG ERROR] GROQ_MODEL is empty in backend/.env.",
            file=sys.stderr,
        )
        raise SystemExit(1)

    return groq_api_key, groq_model


def _format_rate_limit_line(info: RateLimitSnapshot | None) -> str:
    """Format sanitized rate-limit header telemetry concisely for stdout reporting."""
    if info is None:
        return "Not reported"
    parts: list[str] = []
    if info.remaining_tokens is not None:
        limit_str = f"/{info.limit_tokens}" if info.limit_tokens is not None else ""
        parts.append(f"remaining_tokens={info.remaining_tokens}{limit_str}")
    if info.reset_tokens is not None:
        parts.append(f"reset_tokens={info.reset_tokens} ({info.reset_tokens_seconds}s)")
    if info.remaining_requests is not None:
        limit_str = f"/{info.limit_requests}" if info.limit_requests is not None else ""
        parts.append(f"remaining_requests={info.remaining_requests}{limit_str}")
    if info.reset_requests is not None:
        parts.append(f"reset_requests={info.reset_requests}")
    if info.retry_after_seconds is not None:
        parts.append(f"retry_after={info.retry_after_seconds}s")
    return ", ".join(parts) if parts else "Not reported"


def _print_scenario_report(
    scenario: VerificationScenario,
    result: ToolOrchestrationResult,
) -> None:
    """Display tool selection, validated calculator data, rate limits, and AI explanation."""
    print("=" * 78)
    print(f"SCENARIO {scenario.scenario_id} — {scenario.title}")
    print("-" * 78)
    print(f"Question             : {scenario.user_question}")
    print(f"Expectation          : {scenario.expected_summary}")
    print(f"Orchestration Status : {result.status.value}")
    print(f"Inference Requests   : {result.inference_request_count}")
    print(f"Tool Rounds Executed : {result.tool_rounds_executed}")
    print(f"Tool Calls Requested : {result.tool_calls_requested}")
    print(f"Finish Reason        : {result.finish_reason} (truncated={result.was_truncated})")
    print(f"Total Latency        : {result.total_latency_seconds:.3f}s")
    print(
        f"Token Usage          : input={result.token_usage.input_tokens}, "
        f"completion={result.token_usage.completion_tokens}, "
        f"total={result.token_usage.total_tokens}"
    )
    print(f"Rate-Limit Headers   : {_format_rate_limit_line(result.rate_limit_info)}")

    # Section 1: Native Tool Selection & Raw Arguments
    print("\n[1] Tool Selection & Raw LLM Tool Calls:")
    if not result.tool_executions:
        print("  (No tool calls were executed.)")
    else:
        for record in result.tool_executions:
            print(
                f"  - tool_call_id={record.tool_call_id} | tool_name={record.tool_name} | "
                f"status={record.execution.status.value}"
            )
            print(f"    raw_arguments_json: {record.raw_arguments_json}")

    # Section 2: Deterministic Calculator Validated Inputs & Exact Outputs
    print("\n[2] Deterministic Calculator Results (Source: deterministic_calculator):")
    if not result.successful_calculations:
        print("  (No deterministic calculator succeeded.)")
    else:
        for record in result.successful_calculations:
            print(f"  Tool: {record.tool_name} (call_id={record.tool_call_id})")
            print(
                "  Validated Inputs : "
                + json.dumps(record.execution.validated_inputs, ensure_ascii=False)
            )
            print(
                "  Exact Outputs    : "
                + json.dumps(record.execution.result, ensure_ascii=False)
            )

    if result.error is not None:
        print("\n[!] Structured Error Detail:")
        print(
            f"  stage={result.error.stage} | code={result.error.code} | "
            f"message={result.error.message}"
        )

    if result.deterministic_summary:
        print("\n[2B] Deterministic Fallback Summary (No LLM):")
        print(result.deterministic_summary)

    # Section 3: Final AI-Generated Explanation (strictly separated from deterministic numbers)
    print(
        "\n[3] Final AI-Generated Explanation "
        "(explanation_is_verified=False, inputs_are_verified=False):"
    )
    if result.assistant_explanation:
        print(result.assistant_explanation)
    else:
        print("  (No AI explanation generated.)")
    print()


async def _pace_for_next_scenario(
    *,
    next_scenario: VerificationScenario,
    latest_rate_limit: RateLimitSnapshot | None,
    dry_run: bool,
) -> bool:
    """Inspect rate-limit headers and either wait for TPM refill or signal graceful stop.

    Returns:
        True if it is safe to proceed with `next_scenario`, False to stop gracefully.
    """
    if dry_run:
        return True

    if latest_rate_limit is None:
        await asyncio.sleep(INTER_SCENARIO_PACING_SECONDS)
        return True

    if (
        latest_rate_limit.remaining_requests is not None
        and latest_rate_limit.remaining_requests < next_scenario.estimated_requests
    ):
        print(
            f"[QUOTA STOP] Remaining requests ({latest_rate_limit.remaining_requests}) "
            f"below estimated need ({next_scenario.estimated_requests}) for Scenario "
            f"{next_scenario.scenario_id}. Stopping gracefully.",
            file=sys.stderr,
        )
        return False

    if (
        latest_rate_limit.remaining_tokens is not None
        and latest_rate_limit.remaining_tokens < next_scenario.estimated_tokens_needed
    ):
        wait_seconds = (
            latest_rate_limit.reset_tokens_seconds
            if latest_rate_limit.reset_tokens_seconds is not None
            else latest_rate_limit.retry_after_seconds
        )
        if wait_seconds is not None and 0 < wait_seconds <= MAX_RATE_LIMIT_RESET_WAIT_SECONDS:
            padded_wait = round(wait_seconds + 1.5, 2)
            print(
                f"[RATE-LIMIT PACING] Remaining tokens ({latest_rate_limit.remaining_tokens}) "
                f"< needed (~{next_scenario.estimated_tokens_needed}) for Scenario "
                f"{next_scenario.scenario_id}; waiting {padded_wait}s for token window refill..."
            )
            await asyncio.sleep(padded_wait)
            return True

        print(
            f"[QUOTA STOP] Remaining tokens ({latest_rate_limit.remaining_tokens}) insufficient "
            f"for Scenario {next_scenario.scenario_id} and reset window ({wait_seconds}s) "
            "unavailable or too long. Stopping gracefully.",
            file=sys.stderr,
        )
        return False

    await asyncio.sleep(INTER_SCENARIO_PACING_SECONDS)
    return True


async def run_verification(
    *,
    dry_run: bool,
    output_json_path: str | None,
    round_2_mode: Round2SchemaMode,
) -> int:
    """Execute Phase 3.4A verification scenarios under a strict 6-request budget."""
    if dry_run:
        base_provider: BaseLLMProvider = MockLLMProvider()
        provider_label = "mock (--dry-run)"
    else:
        groq_api_key, groq_model = _load_live_groq_credentials()
        base_provider = GroqLLMProvider(
            api_key=groq_api_key,
            model_id=groq_model,
            reasoning_effort=DEFAULT_REASONING_EFFORT,
            include_reasoning=DEFAULT_INCLUDE_REASONING,
            max_completion_tokens=DEFAULT_MAX_COMPLETION_TOKENS,
            timeout_seconds=DEFAULT_TIMEOUT_SECONDS,
            max_retries=DEFAULT_MAX_RETRIES,
        )
        provider_label = "groq (live free tier)"

    budgeted_provider = BudgetedProviderWrapper(
        base_provider,
        max_total_requests=MAX_TOTAL_LIVE_INFERENCE_REQUESTS,
    )
    orchestrator = FinancialToolOrchestrator(
        llm_provider=budgeted_provider,
        round_2_tool_schema_mode=round_2_mode,
    )

    print("=== Finance Copilot — Phase 3.4A Standalone Tool-Calling Verification ===")
    print(f"Mode                 : {provider_label}")
    print(f"Model ID             : {budgeted_provider.model_id}")
    print(f"Round-2 Schema Mode  : {round_2_mode}")
    print(f"API Key Status       : {'N/A (dry-run)' if dry_run else 'Present (redacted)'}")
    print(
        f"Hard Budgets         : max_total_requests={MAX_TOTAL_LIVE_INFERENCE_REQUESTS}, "
        "max_per_query=2, max_tool_rounds=1, max_calls_per_round=3, max_retries=0"
    )
    print(
        f"Inference Settings   : reasoning_effort='{DEFAULT_REASONING_EFFORT}', "
        f"include_reasoning={DEFAULT_INCLUDE_REASONING}, "
        f"max_completion_tokens={DEFAULT_MAX_COMPLETION_TOKENS}, "
        f"timeout={DEFAULT_TIMEOUT_SECONDS}s"
    )
    print()

    scenario_records: list[dict[str, Any]] = []
    aggregate_input_tokens = 0
    aggregate_completion_tokens = 0
    aggregate_total_tokens = 0
    aggregate_latency_seconds = 0.0
    rate_limit_stopped = False
    latest_rate_limit: RateLimitSnapshot | None = None

    try:
        for index, scenario in enumerate(VERIFICATION_SCENARIOS):
            if budgeted_provider.remaining_requests < scenario.estimated_requests:
                print(
                    f"[BUDGET STOP] Remaining request budget ({budgeted_provider.remaining_requests}) "
                    f"is below expected need ({scenario.estimated_requests}) for Scenario "
                    f"{scenario.scenario_id}. Stopping cleanly.",
                    file=sys.stderr,
                )
                break

            if index > 0:
                can_continue = await _pace_for_next_scenario(
                    next_scenario=scenario,
                    latest_rate_limit=latest_rate_limit,
                    dry_run=dry_run,
                )
                if not can_continue:
                    rate_limit_stopped = True
                    break

            result = await orchestrator.run(scenario.user_question)
            _print_scenario_report(scenario, result)

            if result.rate_limit_info is not None:
                latest_rate_limit = result.rate_limit_info

            aggregate_input_tokens += result.token_usage.input_tokens
            aggregate_completion_tokens += result.token_usage.completion_tokens
            aggregate_total_tokens += result.token_usage.total_tokens
            aggregate_latency_seconds = round(
                aggregate_latency_seconds + result.total_latency_seconds, 3
            )

            scenario_records.append(
                {
                    "scenario_id": scenario.scenario_id,
                    "title": scenario.title,
                    "question": scenario.user_question,
                    "expected_tool": scenario.expected_tool,
                    "result": result.model_dump(mode="json"),
                }
            )

            # Stop gracefully without retrying if a rate-limit or insufficient-quota halt occurred.
            if result.error is not None and result.error.code in {
                "rate_limit_exceeded",
                "insufficient_rate_limit_quota",
            }:
                rate_limit_stopped = True
                print(
                    f"[RATE LIMIT STOP] Encountered '{result.error.code}' — stopping remaining "
                    "scenarios gracefully without rerunning.",
                    file=sys.stderr,
                )
                break
    finally:
        await budgeted_provider.close()

    print("=" * 78)
    print("CUMULATIVE VERIFICATION SUMMARY")
    print("-" * 78)
    print(f"Scenarios Executed   : {len(scenario_records)} / {len(VERIFICATION_SCENARIOS)}")
    print(
        f"Total LLM Requests   : {budgeted_provider.requests_used} / "
        f"{MAX_TOTAL_LIVE_INFERENCE_REQUESTS} (budget enforced)"
    )
    print(f"Cumulative Latency   : {aggregate_latency_seconds:.3f}s")
    print(
        f"Cumulative Tokens    : input={aggregate_input_tokens}, "
        f"completion={aggregate_completion_tokens}, total={aggregate_total_tokens}"
    )
    print(f"Latest Rate Limits   : {_format_rate_limit_line(latest_rate_limit)}")
    print(f"Rate-Limit Stopped   : {rate_limit_stopped}")
    print("=" * 78)

    if output_json_path:
        output_file = Path(output_json_path)
        output_file.parent.mkdir(parents=True, exist_ok=True)
        summary_payload = {
            "mode": provider_label,
            "model_id": budgeted_provider.model_id,
            "round_2_schema_mode": round_2_mode,
            "max_total_requests": MAX_TOTAL_LIVE_INFERENCE_REQUESTS,
            "total_requests_used": budgeted_provider.requests_used,
            "cumulative_latency_seconds": aggregate_latency_seconds,
            "cumulative_tokens": {
                "input_tokens": aggregate_input_tokens,
                "completion_tokens": aggregate_completion_tokens,
                "total_tokens": aggregate_total_tokens,
            },
            "latest_rate_limit_info": (
                latest_rate_limit.model_dump(mode="json") if latest_rate_limit else None
            ),
            "rate_limit_stopped": rate_limit_stopped,
            "scenarios": scenario_records,
        }
        output_file.write_text(
            json.dumps(summary_payload, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
        print(f"Saved JSON report to : {output_file}")

    any_failed = any(
        entry["result"]["status"]
        not in {
            OrchestrationStatus.COMPLETED_DIRECT.value,
            OrchestrationStatus.COMPLETED_WITH_TOOLS.value,
        }
        for entry in scenario_records
    )
    return 1 if (rate_limit_stopped or any_failed) else 0


def _parse_cli_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Run standalone Phase 3.4A financial tool-calling verification (max 6 live requests)."
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Run locally against MockLLMProvider without consuming Groq API quota.",
    )
    parser.add_argument(
        "--round2-mode",
        choices=("invoked_only", "none", "all"),
        default="invoked_only",
        help="Round-2 tool schema strategy (default: invoked_only with tool_choice='none').",
    )
    parser.add_argument(
        "--output-json",
        type=str,
        default=None,
        help="Optional file path to save the structured JSON verification report.",
    )
    return parser.parse_args()


if __name__ == "__main__":
    cli_args = _parse_cli_args()
    raise SystemExit(
        asyncio.run(
            run_verification(
                dry_run=cli_args.dry_run,
                output_json_path=cli_args.output_json,
                round_2_mode=cli_args.round2_mode,
            )
        )
    )
