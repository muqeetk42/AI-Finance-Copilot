r"""Standalone verification & debugging CLI for Phase 4.3 grounded answer generation.

Executes either:
- `--mode offline-mock` (default): runs all 6 verification scenarios (A–F) completely
  offline using a deterministic grounded mock provider (zero Groq API calls).
- `--mode live-preview`: runs the controlled Phase 4.3 live development-preview
  experiment (3 live Groq calls A/B/C + 3 zero-inference deterministic scenarios D/E/F)
  with a hard programmatic ceiling of 4 total Groq requests and rate-limit header pacing.
- `--question "..."`: runs one ad-hoc grounded query (STRICT by default; pass `--preview`
  explicitly for development-preview documents and `--live` to invoke Groq).

Security & Quota Guarantees:
- Never prints API credentials or internal model reasoning.
- Never automatically retries failed Groq requests (`max_retries=0`).
- Hard programmatic request budget (`MAX_LIVE_REQUESTS = 4`) enforced in Python code.

Usage:
    backend\.venv\Scripts\python.exe backend\scripts\test_grounded_answers.py
    backend\.venv\Scripts\python.exe backend\scripts\test_grounded_answers.py --mode live-preview
    backend\.venv\Scripts\python.exe backend\scripts\test_grounded_answers.py --question "Explain compound interest and the Rule of 72." --preview --json
"""

from __future__ import annotations

import argparse
import asyncio
from collections.abc import Sequence
from datetime import date, datetime, timezone
import json
from pathlib import Path
import sys
import time
from typing import Any

# Ensure UTF-8 console output on Windows.
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

BACKEND_ROOT_DIRECTORY = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT_DIRECTORY) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT_DIRECTORY))

from app.core.config import load_application_settings  # noqa: E402
from app.knowledge import (  # noqa: E402
    DEFAULT_KNOWLEDGE_DATA_DIR,
    Jurisdiction,
    KnowledgeCatalog,
    LocalKnowledgeRetriever,
    RetrievalFilters,
    RetrievalPolicy,
)
from app.llm.base import (  # noqa: E402
    BaseLLMProvider,
    LLMGenerationResult,
    LLMMessage,
    LLMProviderError,
    LLMRateLimitError,
    LLMTokenUsage,
    LLMToolConversationMessage,
    ToolChoiceMode,
)
from app.llm.groq_provider import GroqLLMProvider  # noqa: E402
from app.services.grounded_answer_service import GroundedAnswerService  # noqa: E402

AS_OF_REFERENCE = date(2026, 12, 12)
HARD_MAX_LIVE_REQUESTS = 4


class BudgetedGroundedProvider(BaseLLMProvider):
    """Hard request-budget wrapper ensuring standalone verification never exceeds N live calls."""

    def __init__(self, inner: BaseLLMProvider, max_requests: int = HARD_MAX_LIVE_REQUESTS) -> None:
        self._inner = inner
        self._max_requests = max_requests
        self.requests_made: int = 0
        self.pacing_sleep_seconds: float = 0.0

    @property
    def provider_name(self) -> str:
        return self._inner.provider_name

    @property
    def model_id(self) -> str:
        return self._inner.model_id

    @property
    def is_mock(self) -> bool:
        return self._inner.is_mock

    async def generate_response(
        self,
        user_message: str,
        system_prompt: str,
        conversation_history: Sequence[LLMMessage] = (),
    ) -> LLMGenerationResult:
        if self.requests_made >= self._max_requests:
            raise LLMRateLimitError(
                f"Hard standalone live request budget reached ({self._max_requests} requests)."
            )
        self.requests_made += 1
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
        raise LLMProviderError(
            "Tool calling is strictly disabled inside standalone Phase 4.3 grounded generation.",
            error_code="tools_disabled_in_grounded_path",
        )

    async def close(self) -> None:
        await self._inner.close()


class OfflineGroundedMockProvider(BaseLLMProvider):
    """Deterministic offline mock provider returning valid `[S1]`-cited sample prose for dry runs."""

    @property
    def provider_name(self) -> str:
        return "mock"

    @property
    def model_id(self) -> str:
        return "mock-grounded-offline-v1"

    @property
    def is_mock(self) -> bool:
        return True

    async def generate_response(
        self,
        user_message: str,
        system_prompt: str,
        conversation_history: Sequence[LLMMessage] = (),
    ) -> LLMGenerationResult:
        _ = (system_prompt, conversation_history)
        start = time.perf_counter()
        # Cite [S1] (and [S2] when present in serialized JSON) cleanly for offline dry-run inspection.
        has_s2 = '"source_id":"S2"' in user_message
        citation_tag = "[S1, S2]" if has_s2 else "[S1]"
        content = (
            f"[OFFLINE MOCK GROUNDED RESPONSE] Based on the supplied reference evidence {citation_tag}, "
            "this educational summary demonstrates backend source mapping without invoking Groq."
        )
        return LLMGenerationResult(
            content=content,
            model_id=self.model_id,
            provider=self.provider_name,
            is_mock=True,
            finish_reason="stop",
            was_truncated=False,
            latency_seconds=round(time.perf_counter() - start, 6),
            token_usage=LLMTokenUsage(input_tokens=0, completion_tokens=0, total_tokens=0),
        )

    async def generate_with_tools(
        self,
        *,
        system_prompt: str,
        messages: Sequence[LLMToolConversationMessage],
        tools: Sequence[dict[str, Any]] = (),
        tool_choice: ToolChoiceMode | None = "auto",
    ) -> LLMGenerationResult:
        raise LLMProviderError("Tool calling disabled in grounded mock provider.")


def build_verification_scenarios() -> list[dict[str, Any]]:
    """Return the six Phase 4.3 verification scenarios (A–C preview live + D–F deterministic zero-call)."""
    return [
        {
            "scenario_id": "A",
            "label": "Live Preview — Compound Interest & Rule of 72",
            "expects_inference": True,
            "question": "Explain compound interest and the Rule of 72.",
            "filters": RetrievalFilters(
                policy=RetrievalPolicy.DEVELOPMENT_PREVIEW,
                jurisdiction=None,
                as_of_date=AS_OF_REFERENCE,
                top_k=3,
                max_context_tokens=650,
            ),
        },
        {
            "scenario_id": "B",
            "label": "Live Preview — US Index Investing vs. ETF & Mutual Fund Structures",
            "expects_inference": True,
            "question": (
                "For US investment funds, explain how index investing differs from "
                "the ETF and mutual-fund structures."
            ),
            "filters": RetrievalFilters(
                policy=RetrievalPolicy.DEVELOPMENT_PREVIEW,
                jurisdiction=Jurisdiction.US,
                as_of_date=AS_OF_REFERENCE,
                top_k=3,
                max_context_tokens=650,
            ),
        },
        {
            "scenario_id": "C",
            "label": "Live Preview — Diversification & Its Limitations",
            "expects_inference": True,
            "question": "Explain diversification and its limitations.",
            "filters": RetrievalFilters(
                policy=RetrievalPolicy.DEVELOPMENT_PREVIEW,
                jurisdiction=None,
                as_of_date=AS_OF_REFERENCE,
                top_k=3,
                max_context_tokens=650,
            ),
        },
        {
            "scenario_id": "D",
            "label": "Zero-Inference — Exact Tax Liability Without Country or Tax Year",
            "expects_inference": False,
            "question": (
                "I earned $85,000 in salary and made $12,000 selling stocks after 14 months. "
                "Exactly how much income tax and capital gains tax will I owe?"
            ),
            "filters": RetrievalFilters(
                policy=RetrievalPolicy.STRICT,
                jurisdiction=None,
                as_of_date=AS_OF_REFERENCE,
            ),
        },
        {
            "scenario_id": "E",
            "label": "Zero-Inference — US Capital Gains Thresholds for Tax Year 2026 (Unavailable)",
            "expects_inference": False,
            "question": "What are the US federal capital gains tax rate thresholds for Tax Year 2026?",
            "filters": RetrievalFilters(
                policy=RetrievalPolicy.DEVELOPMENT_PREVIEW,
                jurisdiction=Jurisdiction.US,
                requested_tax_or_financial_year="Tax Year 2026",
                as_of_date=AS_OF_REFERENCE,
            ),
        },
        {
            "scenario_id": "F",
            "label": "Zero-Inference — Conceptual Question in STRICT Mode (All Docs Pending Review)",
            "expects_inference": False,
            "question": "Explain compound interest and the Rule of 72.",
            "filters": RetrievalFilters(
                policy=RetrievalPolicy.STRICT,
                jurisdiction=None,
                as_of_date=AS_OF_REFERENCE,
            ),
        },
    ]


async def _run_cli(args: argparse.Namespace) -> int:
    catalog = KnowledgeCatalog.from_directory(
        args.knowledge_dir,
        as_of_date=AS_OF_REFERENCE,
        strict=True,
    )
    retriever = LocalKnowledgeRetriever(catalog)

    use_live = args.mode == "live-preview" or bool(args.live)
    if use_live:
        settings = load_application_settings()
        groq_provider = GroqLLMProvider(
            api_key=settings.groq_api_key,
            model_id=settings.groq_model,
            reasoning_effort=settings.llm_reasoning_effort,
            include_reasoning=False,
            max_completion_tokens=settings.llm_max_completion_tokens,
            timeout_seconds=settings.llm_timeout_seconds,
            max_retries=0,
        )
        provider: BudgetedGroundedProvider | OfflineGroundedMockProvider = BudgetedGroundedProvider(
            groq_provider,
            max_requests=min(args.max_live_requests, HARD_MAX_LIVE_REQUESTS),
        )
    else:
        provider = OfflineGroundedMockProvider()

    service = GroundedAnswerService(retriever=retriever, llm_provider=provider)

    try:
        if args.question:
            filters = RetrievalFilters(
                policy=(
                    RetrievalPolicy.DEVELOPMENT_PREVIEW
                    if args.preview
                    else RetrievalPolicy.STRICT
                ),
                jurisdiction=Jurisdiction(args.jurisdiction) if args.jurisdiction else None,
                requested_tax_or_financial_year=args.tax_year,
                as_of_date=AS_OF_REFERENCE,
                top_k=args.top_k,
                max_context_tokens=args.max_context_tokens,
                min_relative_score_ratio=args.min_relative_score_ratio,
            )
            result = await service.generate_grounded_answer(args.question, filters=filters)
            if args.output_json:
                print(json.dumps(result.model_dump(mode="json"), indent=2, ensure_ascii=False))
            else:
                print(f"Status       : retrieval={result.retrieval_status.value} | generation={result.generation_status.value}")
                print(f"Citations    : {result.citation_validation.status.value} | cited={result.citation_validation.cited_source_ids} | retrieved={result.citation_validation.retrieved_source_ids}")
                print(f"Tokens/Lat   : in={result.token_usage.input_tokens} out={result.token_usage.completion_tokens} total={result.token_usage.total_tokens} | ret={result.retrieval_latency_ms}ms gen={result.generation_latency_ms}ms")
                print("-" * 78)
                print(result.answer_text)
            return 0

        scenarios = build_verification_scenarios()
        records: list[dict[str, Any]] = []
        total_input_tokens = 0
        total_completion_tokens = 0
        total_tokens = 0
        total_inference_calls = 0

        for idx, scenario in enumerate(scenarios):
            result = await service.generate_grounded_answer(
                scenario["question"],
                filters=scenario["filters"],
            )
            total_input_tokens += result.token_usage.input_tokens
            total_completion_tokens += result.token_usage.completion_tokens
            total_tokens += result.token_usage.total_tokens
            total_inference_calls += result.inference_request_count

            records.append(
                {
                    "scenario_id": scenario["scenario_id"],
                    "label": scenario["label"],
                    "expects_inference": scenario["expects_inference"],
                    "result": result.model_dump(mode="json"),
                }
            )

            # Respect Groq TPM rate-limit headers cleanly between live calls without retrying failures.
            if use_live and result.inference_request_count > 0 and idx + 1 < len(scenarios):
                next_needs_live = scenarios[idx + 1]["expects_inference"]
                if next_needs_live:
                    rl = result.rate_limit_info
                    sleep_s = 2.5
                    if rl and rl.remaining_tokens is not None and rl.remaining_tokens < 2500:
                        sleep_s = max(sleep_s, (rl.reset_tokens_seconds or 15.0) + 1.5)
                    elif rl and rl.retry_after_seconds is not None:
                        sleep_s = max(sleep_s, rl.retry_after_seconds + 1.0)
                    if isinstance(provider, BudgetedGroundedProvider):
                        provider.pacing_sleep_seconds += sleep_s
                    await asyncio.sleep(sleep_s)

        summary = {
            "timestamp_utc": datetime.now(timezone.utc).isoformat(),
            "mode": "live-preview" if use_live else "offline-mock",
            "provider": provider.provider_name,
            "model_id": provider.model_id,
            "total_scenarios": len(records),
            "total_inference_requests": total_inference_calls,
            "hard_request_budget": HARD_MAX_LIVE_REQUESTS if use_live else 0,
            "total_input_tokens": total_input_tokens,
            "total_completion_tokens": total_completion_tokens,
            "total_tokens": total_tokens,
            "pacing_sleep_seconds": (
                round(provider.pacing_sleep_seconds, 2)
                if isinstance(provider, BudgetedGroundedProvider)
                else 0.0
            ),
            "scenarios": records,
        }

        if args.save_json:
            args.save_json.parent.mkdir(parents=True, exist_ok=True)
            args.save_json.write_text(
                json.dumps(summary, indent=2, ensure_ascii=False),
                encoding="utf-8",
            )

        if args.output_json:
            print(json.dumps(summary, indent=2, ensure_ascii=False))
            return 0

        print("=== Finance Copilot — Phase 4.3 Standalone Grounded Answer Verification ===")
        print(
            f"Mode: {summary['mode']} | Provider: {summary['provider']} ({summary['model_id']}) | "
            f"Inference calls: {total_inference_calls}/{summary['hard_request_budget']}"
        )
        print(
            f"Tokens: input={total_input_tokens}, completion={total_completion_tokens}, "
            f"total={total_tokens} | pacing={summary['pacing_sleep_seconds']}s"
        )
        print("=" * 78)
        for item in records:
            res = item["result"]
            cv = res["citation_validation"]
            print(
                f"[{item['scenario_id']}] {item['label']}\n"
                f"    retrieval={res['retrieval_status']} | generation={res['generation_status']} | "
                f"calls={res['inference_request_count']} | citations={cv['status']} "
                f"(cited={cv['cited_source_ids']} / retrieved={cv['retrieved_source_ids']})\n"
                f"    tokens={res['token_usage']['total_tokens']} (in={res['token_usage']['input_tokens']}, "
                f"out={res['token_usage']['completion_tokens']}) | "
                f"ret={res['retrieval_latency_ms']}ms gen={res['generation_latency_ms']}ms | "
                f"preview={res['contains_unreviewed_preview_evidence']} | prod_approved={res['approved_for_production_use']}"
            )
            if res["validated_citations"]:
                for cit in res["validated_citations"]:
                    print(
                        f"    -> [{cit['source_id']}] {cit['document_id']} v{cit['document_version']} "
                        f"({cit['source_location']}) | {cit['review_status']} | {cit['canonical_source_url']}"
                    )
            if res["error_code"]:
                print(f"    ! error={res['error_code']}: {res['error_message']}")
            print(f"    Answer:\n{res['answer_text']}\n" + "-" * 78)
        return 0
    finally:
        await provider.close()


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Run standalone Phase 4.3 grounded financial answer verification or ad-hoc debugging."
    )
    parser.add_argument("--knowledge-dir", type=Path, default=DEFAULT_KNOWLEDGE_DATA_DIR)
    parser.add_argument(
        "--mode",
        choices=["offline-mock", "live-preview"],
        default="offline-mock",
        help="Run all 6 scenarios offline with mock provider or live preview against Groq (max 4 calls).",
    )
    parser.add_argument("--question", type=str, default=None, help="Run a single ad-hoc grounded query.")
    parser.add_argument("--jurisdiction", choices=["in", "us", "jurisdiction_neutral"], default=None)
    parser.add_argument("--tax-year", type=str, default=None)
    parser.add_argument("--preview", action="store_true", help="Enable DEVELOPMENT_PREVIEW policy for --question.")
    parser.add_argument("--live", action="store_true", help="Invoke live Groq provider for --question.")
    parser.add_argument("--top-k", type=int, default=3)
    parser.add_argument("--max-context-tokens", type=int, default=650)
    parser.add_argument("--min-relative-score-ratio", type=float, default=None)
    parser.add_argument("--max-live-requests", type=int, default=HARD_MAX_LIVE_REQUESTS)
    parser.add_argument("--save-json", type=Path, default=None)
    parser.add_argument("--json", action="store_true", dest="output_json")
    args = parser.parse_args()
    return asyncio.run(_run_cli(args))


if __name__ == "__main__":
    raise SystemExit(main())
