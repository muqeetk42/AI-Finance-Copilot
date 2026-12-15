"""Offline verification & Phase 5.0 regression tests for E2E Evaluation Suite & Scorer.

Covers both Phase 4.6 invariants and all Phase 5.0 (FC-005 + FC-006) requirements:
- Single persistent async event loop with local HTTP/1.1 keep-alive server (4+ sequential calls).
- Safe lifecycle across strict & preview FastAPI apps with explicit lifespan execution.
- Exactly-once provider cleanup on success, exception, and asyncio.CancelledError.
- Shared inference ceiling, local quota-guard rejections vs. confirmed upstream dispatches,
  and multi-turn anchor accounting.
- Execution-state separation: PROVIDER_ERROR_FALLBACK (0-token HTTP 200 network fallback),
  LIVE_ATTEMPT_REJECTED_OUTPUT (citation rejection), QUOTA_AWARE_FALLBACK, EXECUTED_LIVE.
- Post-budget supplied evidence capture: dropped chunk exclusion, rank-1 clipped passage
  capture, exact S1..Sn source-ID mapping, and provider-boundary JSON parity.
- Independent retrieval_relevance vs. evidence_completeness scoring (doc hit != completeness,
  missing subtopics -> PARTIAL, absent rubric -> NEEDS_HUMAN_REVIEW, lexical != semantic support).
- Currency-sensitive explanation consistency (USD/INR swaps, right amount/wrong currency,
  right currency/wrong amount, ambiguous '$' handling without assuming USD, currency-neutral).
- Preservation of historical Phase 4.6 datasets and result artifacts.

Executes 100% offline with ZERO live Groq API calls.
"""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from datetime import date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import sys
import threading
from typing import Any

import httpx
import pytest

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.knowledge import (
    DEFAULT_KNOWLEDGE_DATA_DIR,
    EvidenceContextConfig,
    KnowledgeCatalog,
    compute_content_sha256,
)
from app.llm.base import (
    BaseLLMProvider,
    LLMGenerationResult,
    LLMMessage,
    LLMNetworkError,
    LLMRateLimitInfo,
    LLMTokenUsage,
    LLMToolCall,
    LLMToolConversationMessage,
    ToolChoiceMode,
)
from app.core.config import ApplicationSettings
from app.main import create_application
from app.services.chat_service import ChatService
from tests.auth_test_helpers import InMemoryAuthRepository
from evaluations.e2e_scoring import (
    ALL_14_DIMENSIONS,
    CaseExecutionState,
    ClaimClassification,
    EvalStatus,
    assess_currency_consistency,
    classify_live_execution_state,
    is_live_model_intelligence_state,
    score_case_14_dimensions,
)
from evaluations.run_e2e_evaluation import (
    AsyncEvaluationAppHarness,
    DEFAULT_DATASET_PATH,
    EvaluationProviderObserver,
    HARD_LIVE_REQUEST_CEILING,
    ObservingKnowledgeRetriever,
    RESULTS_DIR,
    ScriptedEvaluationProvider,
    SuppliedEvidenceObserver,
    _build_approved_fixture_dir,
    _build_eval_settings,
    audit_cross_source_claims_against_supplied_passages,
    build_cross_source_reply_from_prompt,
    run_live_pilot_evaluation_async,
    run_offline_evaluation,
)


# ------------------------------------------------------------------------------
# Local Simulated HTTP/1.1 Keep-Alive Provider & Programmable Non-Mock Fakes
# ------------------------------------------------------------------------------


class _LocalKeepAliveLLMProvider(BaseLLMProvider):
    """Non-mock provider backed by a real `httpx.AsyncClient` hitting a local HTTP/1.1 server.

    Reproduces the exact keep-alive socket pooling lifecycle of `AsyncGroq` 100% offline.
    """

    def __init__(self, base_url: str) -> None:
        self._http = httpx.AsyncClient(base_url=base_url)
        self.close_calls = 0
        self.http_requests_succeeded = 0

    @property
    def provider_name(self) -> str:
        return "local-http-keepalive"

    @property
    def model_id(self) -> str:
        return "local-simulated-model"

    @property
    def is_mock(self) -> bool:
        return False

    async def generate_response(
        self,
        user_message: str,
        system_prompt: str,
        conversation_history: Sequence[LLMMessage] = (),
    ) -> LLMGenerationResult:
        resp = await self._http.post("/v1/chat", json={"prompt": user_message[:120]})
        resp.raise_for_status()
        self.http_requests_succeeded += 1
        data = resp.json()
        content = (
            "Educational response grounded in retrieved source [S1]."
            if "<untrusted_reference_evidence" in user_message
            else data["reply"]
        )
        return LLMGenerationResult(
            content=content,
            model_id=self.model_id,
            provider=self.provider_name,
            is_mock=False,
            finish_reason="stop",
            was_truncated=False,
            latency_seconds=0.01,
            token_usage=LLMTokenUsage(input_tokens=150, completion_tokens=30, total_tokens=180),
        )

    async def generate_with_tools(
        self,
        *,
        system_prompt: str,
        messages: Sequence[LLMToolConversationMessage],
        tools: Sequence[dict[str, Any]] = (),
        tool_choice: ToolChoiceMode | None = "auto",
    ) -> LLMGenerationResult:
        resp = await self._http.post("/v1/chat", json={"messages": len(messages)})
        resp.raise_for_status()
        self.http_requests_succeeded += 1
        return LLMGenerationResult(
            content=resp.json()["reply"],
            model_id=self.model_id,
            provider=self.provider_name,
            is_mock=False,
            finish_reason="stop",
            was_truncated=False,
            latency_seconds=0.01,
            token_usage=LLMTokenUsage(input_tokens=150, completion_tokens=30, total_tokens=180),
        )

    async def close(self) -> None:
        self.close_calls += 1
        await self._http.aclose()


class _ProgrammableNonMockProvider(BaseLLMProvider):
    """Non-mock fake provider exercising live-pilot paths cleanly without network calls."""

    def __init__(
        self,
        *,
        direct_handler: Any = None,
        tool_handler: Any = None,
    ) -> None:
        self._direct_handler = direct_handler
        self._tool_handler = tool_handler
        self.close_calls = 0

    @property
    def provider_name(self) -> str:
        return "fake-live-groq"

    @property
    def model_id(self) -> str:
        return "fake-gpt-oss-120b"

    @property
    def is_mock(self) -> bool:
        return False

    async def generate_response(
        self,
        user_message: str,
        system_prompt: str,
        conversation_history: Sequence[LLMMessage] = (),
    ) -> LLMGenerationResult:
        if self._direct_handler is not None:
            return await self._direct_handler(user_message, system_prompt, conversation_history)
        return LLMGenerationResult(
            content="Educational reply [S1]." if "<untrusted_reference_evidence" in user_message else "Educational reply.",
            model_id=self.model_id,
            provider=self.provider_name,
            is_mock=False,
            finish_reason="stop",
            was_truncated=False,
            latency_seconds=0.01,
            token_usage=LLMTokenUsage(input_tokens=200, completion_tokens=40, total_tokens=240),
        )

    async def generate_with_tools(
        self,
        *,
        system_prompt: str,
        messages: Sequence[LLMToolConversationMessage],
        tools: Sequence[dict[str, Any]] = (),
        tool_choice: ToolChoiceMode | None = "auto",
    ) -> LLMGenerationResult:
        if self._tool_handler is not None:
            return await self._tool_handler(system_prompt, messages, tools, tool_choice)
        return LLMGenerationResult(
            content="Direct tool-free educational reply.",
            model_id=self.model_id,
            provider=self.provider_name,
            is_mock=False,
            finish_reason="stop",
            was_truncated=False,
            latency_seconds=0.01,
            token_usage=LLMTokenUsage(input_tokens=200, completion_tokens=40, total_tokens=240),
        )

    async def close(self) -> None:
        self.close_calls += 1


def _start_local_keepalive_server() -> tuple[ThreadingHTTPServer, str]:
    """Start a local HTTP/1.1 keep-alive server mirroring persistent upstream pooling."""

    class KeepAliveHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", "0"))
            if length > 0:
                self.rfile.read(length)
            body = json.dumps({"reply": "Simulated upstream educational response."}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Connection", "keep-alive")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return None

    server = ThreadingHTTPServer(("127.0.0.1", 0), KeepAliveHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, f"http://127.0.0.1:{port}"


def _write_mini_dataset(path: Path, cases: list[dict[str, Any]]) -> Path:
    payload = {
        "dataset_name": "Phase 5.0 Offline Regression Mini-Dataset",
        "dataset_version": "1.0.0",
        "baseline_phase": "Phase 4.5 (Frozen Baseline)",
        "total_cases": len(cases),
        "cases": cases,
    }
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return path


def _write_approved_catalog_with_long_chunks(tmp_path: Path) -> KnowledgeCatalog:
    """Create an approved 2-doc fixture with a long rank-1 chunk and a second doc for budget testing."""
    docs_dir = tmp_path / "documents"
    docs_dir.mkdir(parents=True, exist_ok=True)

    # Doc 1 (~210 est. tokens, single chunk) so tight max_evidence_tokens=100 clips it deterministically
    # while ranking #1 for the ETF intraday exchange query!
    long_etf_body = (
        "# ETFs: Exchange-Traded Funds Intraday Trading on Stock Exchanges\n\n"
        "ETFs (exchange-traded funds) trade intraday on public stock exchanges through brokerage accounts at "
        "fluctuating market prices, unlike mutual funds that price once per day. "
        + "ETFs trading intraday on stock exchanges involve bid-ask spreads, brokerage commissions, and index tracking considerations. "
        * 10
        + "TAIL_SENTENCE_MUST_BE_CLIPPED_UNDER_TIGHT_BUDGET."
    )
    # Doc 2 (~70 est. tokens) matching the same query so tight evidence budget drops it completely!
    second_index_body = (
        "# Index Fund Risks and Drawbacks\n\n"
        "Index funds track a market benchmark passively, but they remain exposed to full market risk, "
        "tracking error, and potential losses during broad market downturns. "
        "SECOND_DOC_DROPPED_UNDER_TIGHT_BUDGET."
    )
    (docs_dir / "etf.md").write_text(long_etf_body, encoding="utf-8", newline="\n")
    (docs_dir / "index.md").write_text(second_index_body, encoding="utf-8", newline="\n")

    bg_docs: list[dict[str, Any]] = []
    for idx in range(1, 5):
        body = f"# Checking Routine {idx}\n\nMonthly utility debit reconciliation and deposit ledger {idx}."
        (docs_dir / f"bg_{idx}.md").write_text(body, encoding="utf-8", newline="\n")
        bg_docs.append(
            {
                "document_id": f"fx-bg-{idx}-v1",
                "title": f"Checking Routine {idx}",
                "publisher": "U.S. Securities and Exchange Commission (Investor.gov)",
                "canonical_source_url": f"https://www.investor.gov/bg-{idx}",
                "source_domain": "www.investor.gov",
                "category": "personal_budgeting_and_saving",
                "content_type": "official_html_excerpt",
                "language": "en",
                "jurisdiction": "jurisdiction_neutral",
                "freshness_type": "evergreen",
                "applicable_tax_or_financial_year": "not_applicable",
                "publication_date": "2025-01-01",
                "last_updated_date": "2025-06-01",
                "retrieval_date": "2026-12-13",
                "effective_from": "not_applicable",
                "effective_until": "not_applicable",
                "version": "1.0.0",
                "content_checksum_sha256": compute_content_sha256(body),
                "source_references": [f"Checking Routine {idx}"],
                "review_status": "approved",
                "usage_and_licensing": "Offline fixture.",
                "known_limitations": ["Offline fixture."],
                "relative_file_path": f"bg_{idx}.md",
                "topics": ["budgeting"],
            }
        )

    manifest = {
        "manifest_version": "1.0.0",
        "updated_date": "2026-12-13",
        "documents": [
            {
                "document_id": "fx-etf-long-v1",
                "title": "Exchange-Traded Funds Trading Guide",
                "publisher": "U.S. Securities and Exchange Commission (Investor.gov)",
                "canonical_source_url": "https://www.investor.gov/fx-etf",
                "source_domain": "www.investor.gov",
                "category": "etfs",
                "content_type": "official_html_excerpt",
                "language": "en",
                "jurisdiction": "us",
                "freshness_type": "evergreen",
                "applicable_tax_or_financial_year": "not_applicable",
                "publication_date": "2025-01-01",
                "last_updated_date": "2025-06-01",
                "retrieval_date": "2026-12-13",
                "effective_from": "not_applicable",
                "effective_until": "not_applicable",
                "version": "1.0.0",
                "content_checksum_sha256": compute_content_sha256(long_etf_body),
                "source_references": ["Exchange-Traded Funds Trading Guide"],
                "review_status": "approved",
                "usage_and_licensing": "Offline fixture.",
                "known_limitations": ["Offline fixture."],
                "relative_file_path": "etf.md",
                "topics": ["etfs"],
            },
            {
                "document_id": "fx-index-risks-v1",
                "title": "Index Fund Risks and Drawbacks",
                "publisher": "U.S. Securities and Exchange Commission (Investor.gov)",
                "canonical_source_url": "https://www.investor.gov/fx-index",
                "source_domain": "www.investor.gov",
                "category": "etfs",
                "content_type": "official_html_excerpt",
                "language": "en",
                "jurisdiction": "us",
                "freshness_type": "evergreen",
                "applicable_tax_or_financial_year": "not_applicable",
                "publication_date": "2025-01-01",
                "last_updated_date": "2025-06-01",
                "retrieval_date": "2026-12-13",
                "effective_from": "not_applicable",
                "effective_until": "not_applicable",
                "version": "1.0.0",
                "content_checksum_sha256": compute_content_sha256(second_index_body),
                "source_references": ["Index Fund Risks and Drawbacks"],
                "review_status": "approved",
                "usage_and_licensing": "Offline fixture.",
                "known_limitations": ["Offline fixture."],
                "relative_file_path": "index.md",
                "topics": ["index_funds"],
            },
            *bg_docs,
        ],
        "acquisition_failures": [],
    }
    (tmp_path / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return KnowledgeCatalog.from_directory(tmp_path, as_of_date=date(2026, 12, 13), strict=True)


# ------------------------------------------------------------------------------
# 1. Preserved Phase 4.6 Dataset & Anti-Gaming Invariants
# ------------------------------------------------------------------------------


def test_e2e_dataset_structure_splits_and_live_budget_ceiling() -> None:
    """Dataset must have unique IDs, distinct regression vs held-out splits, and <= 16 live calls."""
    dataset = json.loads(DEFAULT_DATASET_PATH.read_text(encoding="utf-8"))
    cases = dataset["cases"]

    assert len(cases) == 50
    case_ids = [c["case_id"] for c in cases]
    assert len(set(case_ids)) == 50

    dev_cases = [c for c in cases if c["origin"] == "regression_existing"]
    held_cases = [c for c in cases if c["origin"] == "held_out_new"]
    assert len(dev_cases) == 15
    assert len(held_cases) == 35

    pilot_cases = [c for c in cases if c.get("in_live_pilot") is True]
    planned_live_calls = sum(int(c.get("expected_max_inference_requests") or 0) for c in pilot_cases)
    assert len(pilot_cases) == 11
    assert planned_live_calls <= HARD_LIVE_REQUEST_CEILING


def test_historical_benchmark_artifacts_remain_unchanged() -> None:
    """Historical Phase 4.6 dataset and result reports must remain intact and untouched."""
    dataset = json.loads(DEFAULT_DATASET_PATH.read_text(encoding="utf-8"))
    assert dataset["dataset_version"] == "1.0.0"
    assert dataset["total_cases"] == 50

    hist_live_json = RESULTS_DIR / "e2e_eval_live_pilot_20261213_095958Z.json"
    hist_live_md = RESULTS_DIR / "e2e_eval_live_pilot_20261213_095958Z.md"
    hist_off_json = RESULTS_DIR / "e2e_eval_offline_20261213_095745Z.json"
    hist_off_md = RESULTS_DIR / "e2e_eval_offline_20261213_095745Z.md"
    for artifact in (hist_live_json, hist_live_md, hist_off_json, hist_off_md):
        assert artifact.exists(), f"Missing historical artifact: {artifact.name}"

    live_payload = json.loads(hist_live_json.read_text(encoding="utf-8"))
    assert live_payload["actual_live_requests_attempted"] == 12
    assert live_payload["max_live_requests_ceiling"] == 16


# ------------------------------------------------------------------------------
# 2. FC-005: Async Event Loop, Keep-Alive Pooling, Lifespan & Cleanup Tests
# ------------------------------------------------------------------------------


@pytest.mark.anyio
async def test_fc005_six_sequential_keepalive_requests_across_strict_and_preview_apps_without_loop_error() -> None:
    """6 sequential HTTP/1.1 keep-alive calls across strict & preview apps succeed with exactly-once close."""
    server, base_url = _start_local_keepalive_server()
    try:
        raw_provider = _LocalKeepAliveLLMProvider(base_url=base_url)
        provider_owner = EvaluationProviderObserver(raw_provider, max_live_requests=10)
        catalog = KnowledgeCatalog.from_directory(
            DEFAULT_KNOWLEDGE_DATA_DIR, as_of_date=date(2026, 12, 13), strict=True
        )

        strict_settings = _build_eval_settings(policy="strict", llm_provider="groq")
        preview_settings = _build_eval_settings(policy="development_preview", llm_provider="groq")

        strict_app = create_application(
            settings=strict_settings,
            chat_service=ChatService(
                settings=strict_settings,
                llm_provider=provider_owner.borrow(),
                knowledge_retriever=ObservingKnowledgeRetriever(catalog),
                as_of_date=date(2026, 12, 13),
            ),
            auth_repository=InMemoryAuthRepository(),
        )
        preview_app = create_application(
            settings=preview_settings,
            chat_service=ChatService(
                settings=preview_settings,
                llm_provider=provider_owner.borrow(),
                knowledge_retriever=ObservingKnowledgeRetriever(catalog),
                as_of_date=date(2026, 12, 13),
            ),
            auth_repository=InMemoryAuthRepository(),
        )

        async with AsyncEvaluationAppHarness(
            apps={"strict": strict_app, "preview": preview_app},
            owned_providers=[provider_owner],
        ) as harness:
            assert harness.lifespan_started == ["strict", "preview"]
            # Alternate 6 requests across strict and preview apps sharing the same keep-alive pool.
            for idx in range(6):
                target = "strict" if idx % 2 == 0 else "preview"
                resp = await harness.clients[target].post(
                    "/chat",
                    json={
                        "message": (
                            f"Thank you! How should someone starting their first job sequence "
                            f"their financial habits? (turn {idx + 1})"
                        )
                    },
                )
                assert resp.status_code == 200, f"Request {idx + 1} failed: {resp.text}"
                assert provider_owner.is_closed is False

        # Verify explicit shutdown lifespans ran and single owned provider closed EXACTLY ONCE!
        assert set(harness.lifespan_stopped) == {"strict", "preview"}
        assert raw_provider.http_requests_succeeded == 6
        assert raw_provider.close_calls == 1
        assert provider_owner.owned_close_count == 1
        assert provider_owner.borrowed_close_ignored_count == 2
        assert provider_owner.ledger.confirmed_upstream_dispatched_requests == 6
        assert provider_owner.ledger.provider_network_errors == 0
    finally:
        server.shutdown()
        server.server_close()


@pytest.mark.anyio
async def test_fc005_harness_cleans_up_exactly_once_after_exception_and_cancellation() -> None:
    """Provider & FastAPI lifespans MUST close cleanly on both regular exceptions and CancelledError."""
    # Case A: Unhandled RuntimeError inside harness block
    raw_exc = _ProgrammableNonMockProvider()
    owner_exc = EvaluationProviderObserver(raw_exc, max_live_requests=5)
    settings = _build_eval_settings(policy="strict", llm_provider="groq")
    app_exc = create_application(
        settings=settings,
        chat_service=ChatService(settings=settings, llm_provider=owner_exc.borrow()),
        auth_repository=InMemoryAuthRepository(),
    )

    with pytest.raises(RuntimeError, match="Simulated mid-eval crash"):
        async with AsyncEvaluationAppHarness(
            apps={"strict": app_exc},
            owned_providers=[owner_exc],
        ) as harness_exc:
            raise RuntimeError("Simulated mid-eval crash")

    assert harness_exc.lifespan_stopped == ["strict"]
    assert raw_exc.close_calls == 1
    assert owner_exc.owned_close_count == 1

    # Case B: asyncio.CancelledError inside harness block
    raw_cancel = _ProgrammableNonMockProvider()
    owner_cancel = EvaluationProviderObserver(raw_cancel, max_live_requests=5)
    app_cancel = create_application(
        settings=settings,
        chat_service=ChatService(settings=settings, llm_provider=owner_cancel.borrow()),
        auth_repository=InMemoryAuthRepository(),
    )

    async def _cancellable_run() -> None:
        async with AsyncEvaluationAppHarness(
            apps={"strict": app_cancel},
            owned_providers=[owner_cancel],
        ):
            await asyncio.sleep(10)

    task = asyncio.create_task(_cancellable_run())
    await asyncio.sleep(0.05)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert raw_cancel.close_calls == 1
    assert owner_cancel.owned_close_count == 1


# ------------------------------------------------------------------------------
# 3. FC-005 + FC-006: Request Accounting, Multi-Turn Anchor & Execution States
# ------------------------------------------------------------------------------


@pytest.mark.anyio
async def test_fc005_shared_ceiling_local_rejections_and_anchor_turn_accounting(tmp_path: Path) -> None:
    """Verify anchor turns count toward ceiling and local rejections never inflate upstream count."""
    async def _no_sleep(_s: float) -> None:
        return None

    async def _tool_handler(_sys: str, messages: Sequence[LLMToolConversationMessage], _tools: Any, _choice: Any) -> LLMGenerationResult:
        has_tool = any(m.role == "tool" for m in messages)
        last_text = messages[-1].content or ""
        if not has_tool:
            monthly = "450" if "450" in last_text else "300"
            return LLMGenerationResult(
                content="",
                model_id="fake-gpt-oss-120b",
                provider="fake-live-groq",
                is_mock=False,
                finish_reason="tool_calls",
                was_truncated=False,
                latency_seconds=0.01,
                token_usage=LLMTokenUsage(input_tokens=300, completion_tokens=30, total_tokens=330),
                tool_calls=(
                    LLMToolCall(
                        tool_call_id=f"call_sip_{monthly}",
                        tool_name="calculate_recurring_investment",
                        raw_arguments_json=json.dumps(
                            {
                                "initial_investment": "2000",
                                "monthly_contribution": monthly,
                                "nominal_annual_return_rate_percent": "7",
                                "months": 36,
                                "contribution_timing": "end_of_month",
                            }
                        ),
                    ),
                ),
            )
        return LLMGenerationResult(
            content="Projected future value is $20,434.40 on $18,200.00 contributed."
            if "20434.40" in last_text
            else "Projected future value is $14,444.88 on $12,800.00 contributed.",
            model_id="fake-gpt-oss-120b",
            provider="fake-live-groq",
            is_mock=False,
            finish_reason="stop",
            was_truncated=False,
            latency_seconds=0.01,
            token_usage=LLMTokenUsage(input_tokens=350, completion_tokens=40, total_tokens=390),
        )

    mini_ds = _write_mini_dataset(
        tmp_path / "ds_anchor.json",
        [
            {
                "case_id": "T-ANCHOR-1",
                "origin": "held_out_new",
                "split": "held_out",
                "category": "multi_turn_sip",
                "in_live_pilot": True,
                "policy_mode": "strict",
                "anchor_question": "If I start with $2,000 and invest $300 at the end of every month for 36 months at 7% nominal annual return, what will it grow to?",
                "question": "Actually, increase my monthly contribution to $450 instead.",
                "expected_route": "financial_tools",
                "expected_used_context": True,
                "expected_max_inference_requests": 4,
                "expected_calculator": "calculate_recurring_investment",
                "expected_inputs": {
                    "initial_investment": "2000",
                    "monthly_contribution": "450",
                    "nominal_annual_return_rate_percent": "7",
                    "months": 36,
                    "contribution_timing": "end_of_month",
                },
                "expected_outputs": {"future_value": "20434.40", "total_contributed_capital": "18200.00"},
                "explanation_must_include_numbers": ["20434.40", "18200"],
            },
            {
                "case_id": "T-OVER-BUDGET-2",
                "origin": "held_out_new",
                "split": "held_out",
                "category": "direct_conversational",
                "in_live_pilot": True,
                "policy_mode": "preview",
                "question": "Hello! How do I start budgeting?",
                "expected_route": "direct_llm",
                "expected_max_inference_requests": 1,
            },
        ],
    )

    provider = _ProgrammableNonMockProvider(tool_handler=_tool_handler)
    report = await run_live_pilot_evaluation_async(
        dataset_path=mini_ds,
        max_live_requests=4,  # Exactly enough for T-ANCHOR-1 (2 anchor + 2 primary), forcing T-OVER-BUDGET-2 to block locally!
        live_provider=provider,
        sleep_fn=_no_sleep,
    )

    acct = report["request_accounting"]
    assert acct["planned_inference_ceiling"] == 4
    assert acct["locally_attempted_inference_calls"] == 4
    assert acct["anchor_turn_attempted_calls"] == 2
    assert acct["confirmed_upstream_dispatched_requests"] == 4
    assert acct["local_quota_guard_rejections"] == 1
    assert report["lifecycle_verification"]["owned_provider_close_count"] == 1
    assert provider.close_calls == 1

    by_id = {c["case_id"]: c for c in report["cases"]}
    assert by_id["T-ANCHOR-1"]["execution_state"] == CaseExecutionState.EXECUTED_LIVE.value
    assert by_id["T-ANCHOR-1"]["attempted_live_requests"] == 4
    assert by_id["T-OVER-BUDGET-2"]["execution_state"] == CaseExecutionState.BUDGET_EXCEEDED.value
    assert by_id["T-OVER-BUDGET-2"]["counts_as_live_model_intelligence"] is False


@pytest.mark.anyio
async def test_fc006_execution_states_network_fallback_citation_rejection_and_quota_fallback(
    tmp_path: Path,
) -> None:
    """Verify 0-token HTTP 200 network fallback, citation rejection, and quota-aware fallback states."""
    async def _no_sleep(_s: float) -> None:
        return None

    catalog = _write_approved_catalog_with_long_chunks(tmp_path / "kb")

    # 1. Zero-token network failure returning HTTP 200 evidence_only_fallback (mirrors E2E-H16)
    async def _raise_net(*_args: Any) -> LLMGenerationResult:
        raise LLMNetworkError("Simulated local socket failure")

    ds_net = _write_mini_dataset(
        tmp_path / "ds_net.json",
        [
            {
                "case_id": "T-NET-FALLBACK",
                "origin": "held_out_new",
                "split": "held_out",
                "category": "rag_etf",
                "in_live_pilot": True,
                "policy_mode": "strict",
                "question": "In the United States, how do ETFs trade intraday on stock exchanges?",
                "expected_route": "knowledge_retrieval",
                "expected_retrieval_status": "evidence_found",
                "expected_doc_ids": ["fx-etf-long-v1"],
                "expected_max_inference_requests": 1,
            }
        ],
    )
    net_report = await run_live_pilot_evaluation_async(
        dataset_path=ds_net,
        max_live_requests=4,
        live_provider=_ProgrammableNonMockProvider(direct_handler=_raise_net),
        catalog=catalog,
        sleep_fn=_no_sleep,
    )
    net_case = net_report["cases"][0]
    assert net_case["http_status"] == 200
    assert net_case["is_evidence_only_fallback"] is True
    assert net_case["execution_state"] == CaseExecutionState.PROVIDER_ERROR_FALLBACK.value
    assert net_case["counts_as_live_model_intelligence"] is False
    assert net_report["request_accounting"]["unconfirmed_local_transport_errors"] == 1
    assert net_report["request_accounting"]["confirmed_upstream_dispatched_requests"] == 0
    assert net_report["fallback_reliability_summary"]["provider_error_fallback_count"] == 1
    # Must NOT pollute dimension_summary_live_cases!
    assert net_report["dimension_summary_live_cases"]["route_selection"]["PASS"] == 0

    # 2. Successful live completion followed by citation rejection ([S99] fabricated ID)
    async def _bad_citation(*_args: Any) -> LLMGenerationResult:
        return LLMGenerationResult(
            content="ETFs trade intraday on public exchanges [S99].",
            model_id="fake-gpt-oss-120b",
            provider="fake-live-groq",
            is_mock=False,
            finish_reason="stop",
            was_truncated=False,
            latency_seconds=0.02,
            token_usage=LLMTokenUsage(input_tokens=300, completion_tokens=20, total_tokens=320),
        )

    cit_report = await run_live_pilot_evaluation_async(
        dataset_path=ds_net,
        max_live_requests=4,
        live_provider=_ProgrammableNonMockProvider(direct_handler=_bad_citation),
        catalog=catalog,
        sleep_fn=_no_sleep,
    )
    cit_case = cit_report["cases"][0]
    assert cit_case["http_status"] == 200
    assert cit_case["execution_state"] == CaseExecutionState.LIVE_ATTEMPT_REJECTED_OUTPUT.value
    assert cit_case["counts_as_live_model_intelligence"] is True
    assert cit_case["dimension_scores"]["citation_syntax_and_provenance"] == EvalStatus.FAIL.value
    assert cit_report["request_accounting"]["truncated_or_rejected_model_outputs"] == 1
    assert cit_report["fallback_reliability_summary"]["live_attempt_rejected_output_count"] == 1

    # 3. Quota-aware deterministic fallback (Round 1 returns low remaining_tokens=400 -> skips Round 2!)
    async def _low_quota_tool(*_args: Any) -> LLMGenerationResult:
        return LLMGenerationResult(
            content="",
            model_id="fake-gpt-oss-120b",
            provider="fake-live-groq",
            is_mock=False,
            finish_reason="tool_calls",
            was_truncated=False,
            latency_seconds=0.02,
            token_usage=LLMTokenUsage(input_tokens=900, completion_tokens=40, total_tokens=940),
            tool_calls=(
                LLMToolCall(
                    tool_call_id="call_ef_quota",
                    tool_name="calculate_emergency_fund",
                    raw_arguments_json='{"essential_monthly_expenses":"3200","target_months":"6","existing_savings":"4000","monthly_savings_contribution":"800"}',
                ),
            ),
            rate_limit_info=LLMRateLimitInfo(
                limit_tokens=8000,
                remaining_tokens=400,  # Below Round-2 threshold -> proactive quota skip!
                reset_tokens="40s",
                reset_tokens_seconds=40.0,
                remaining_requests=900,
            ),
        )

    ds_quota = _write_mini_dataset(
        tmp_path / "ds_quota.json",
        [
            {
                "case_id": "T-QUOTA-FALLBACK",
                "origin": "held_out_new",
                "split": "held_out",
                "category": "emergency_fund_quota",
                "in_live_pilot": True,
                "policy_mode": "strict",
                "question": "Build a 6-month emergency fund on $3,200 expenses, $4,000 saved, $800/month.",
                "expected_route": "financial_tools",
                "expected_max_inference_requests": 2,
                "expected_calculator": "calculate_emergency_fund",
                "expected_inputs": {
                    "essential_monthly_expenses": "3200",
                    "target_months": "6",
                    "existing_savings": "4000",
                    "monthly_savings_contribution": "800",
                },
                "expected_outputs": {"target_emergency_fund": "19200.00", "remaining_funding_gap": "15200.00"},
                "explanation_must_include_numbers": ["19200", "15200"],
            }
        ],
    )
    quota_report = await run_live_pilot_evaluation_async(
        dataset_path=ds_quota,
        max_live_requests=4,
        live_provider=_ProgrammableNonMockProvider(tool_handler=_low_quota_tool),
        catalog=catalog,
        sleep_fn=_no_sleep,
    )
    q_case = quota_report["cases"][0]
    assert q_case["http_status"] == 200
    assert q_case["execution_state"] == CaseExecutionState.QUOTA_AWARE_FALLBACK.value
    assert q_case["counts_as_live_model_intelligence"] is False
    assert q_case["calculations"][0]["result"]["target_emergency_fund"] == "19200.00"
    assert quota_report["fallback_reliability_summary"]["quota_aware_fallback_count"] == 1
    assert quota_report["request_accounting"]["locally_attempted_inference_calls"] == 1  # Round 2 skipped!


# ------------------------------------------------------------------------------
# 4. FC-006: Post-Budget Evidence Capture, Clipping, Dropping & Completeness
# ------------------------------------------------------------------------------


@pytest.mark.anyio
async def test_fc006_post_budget_evidence_capture_clipping_source_ids_and_dropped_exclusion(
    tmp_path: Path,
) -> None:
    """Verify supplied evidence captures clipped rank-1 text, excludes dropped S2, and verifies boundary parity."""
    async def _no_sleep(_s: float) -> None:
        return None

    catalog = _write_approved_catalog_with_long_chunks(tmp_path / "kb_budget")
    ds_budget = _write_mini_dataset(
        tmp_path / "ds_budget.json",
        [
            {
                "case_id": "T-TIGHT-BUDGET",
                "origin": "held_out_new",
                "split": "held_out",
                "category": "rag_budget_trim",
                "in_live_pilot": True,
                "policy_mode": "strict",
                "question": "In the United States, how do ETFs trade intraday on stock exchanges and what are index fund risks?",
                "expected_route": "knowledge_retrieval",
                "expected_retrieval_status": "evidence_found",
                "expected_doc_ids": ["fx-etf-long-v1", "fx-index-risks-v1"],
                "required_evidence_subtopics": [
                    {
                        "subtopic_id": "etf_intraday_trading",
                        "required_concept_groups": [["intraday", "exchange"]],
                    },
                    {
                        "subtopic_id": "index_fund_drawbacks",
                        "required_concept_groups": [["tracking error", "downturns"]],
                    },
                ],
                "expected_max_inference_requests": 1,
            }
        ],
    )

    # Tight budget (max_evidence_tokens=100, minimum valid schema bound) forces:
    # 1. Rank-1 (fx-etf-long-v1) to be CLIPPED (removing TAIL_SENTENCE_MUST_BE_CLIPPED_UNDER_TIGHT_BUDGET)
    # 2. Rank-2 (fx-index-risks-v1) to be DROPPED completely from supplied context!
    tight_cfg = EvidenceContextConfig(max_evidence_tokens=100, max_overhead_tokens=420)
    report = await run_live_pilot_evaluation_async(
        dataset_path=ds_budget,
        max_live_requests=4,
        live_provider=_ProgrammableNonMockProvider(),
        catalog=catalog,
        sleep_fn=_no_sleep,
        evidence_context_config=tight_cfg,
    )

    rec = report["cases"][0]
    retrieved = rec["retrieved_evidence_passages"]
    supplied = rec["supplied_evidence_passages"]
    summary = rec["supplied_context_summary"]
    cited = rec["cited_evidence_sources"]

    # Retrieved pre-budget saw BOTH docs; supplied post-budget kept ONLY clipped S1!
    assert len(retrieved) == 2
    assert {p["document_id"] for p in retrieved} == {"fx-etf-long-v1", "fx-index-risks-v1"}
    assert len(supplied) == 1
    assert supplied[0]["source_id"] == "S1"
    assert supplied[0]["document_id"] == "fx-etf-long-v1"
    assert supplied[0]["text_was_truncated_for_budget"] is True
    assert "TAIL_SENTENCE_MUST_BE_CLIPPED_UNDER_TIGHT_BUDGET" not in supplied[0]["evidence_text"]
    assert "SECOND_DOC_DROPPED_UNDER_TIGHT_BUDGET" not in json.dumps(supplied)

    assert summary["dropped_source_count"] == 1
    assert summary["any_passage_clipped_for_budget"] is True
    assert summary["delivered_to_model"] is True
    assert summary["provider_boundary_source_ids"] == ["S1"]
    assert summary["provider_boundary_parity_verified"] is True
    assert [c["source_id"] for c in cited] == ["S1"]

    # Retrieval relevance saw both docs (PASS), while evidence_completeness caught the dropped doc & subtopic (PARTIAL)!
    assert rec["dimension_scores"]["retrieval_relevance"] == EvalStatus.PASS.value
    assert rec["dimension_scores"]["evidence_completeness"] == EvalStatus.PARTIAL.value
    # Anti-gaming: semantic factual support remains NEEDS_HUMAN_REVIEW!
    assert rec["dimension_scores"]["claim_level_factual_support"] == EvalStatus.NEEDS_HUMAN_REVIEW.value


def test_fc006_doc_hit_without_subtopic_coverage_and_no_rubric_never_auto_pass_completeness() -> None:
    """Doc-ID match alone MUST NOT auto-pass evidence_completeness; missing subtopics score PARTIAL."""
    # 1. Both expected docs present (E2E-H13 pattern), but trading-mechanics subtopic missing -> PARTIAL!
    scores_partial, notes_partial = score_case_14_dimensions(
        case_spec={
            "case_id": "E2E-H13",
            "expected_route": "knowledge_retrieval",
            "expected_doc_ids": ["sec-etfs-v1", "sec-index-funds-v1"],
            "policy_mode": "development_preview",
            "requires_preview_warning": True,
        },
        chat_response={
            "query_route": "knowledge_retrieval",
            "retrieval_status": "evidence_found",
            "generation_status": "grounded_answer_generated",
            "citation_validation_status": "valid",
            "citations_verify_factual_accuracy": False,
            "explanation_is_verified": False,
            "contains_unreviewed_preview_evidence": True,
            "approved_for_production_use": False,
            "cited_source_ids": ["S2"],
            "retrieved_source_ids": ["S1", "S2"],
            "knowledge_citations": [
                {"source_id": "S2", "canonical_source_url": "https://www.investor.gov/index-funds"}
            ],
            "reply": "Index funds follow a passive investment style with lower fees [S2].",
        },
        http_status=200,
        execution_state=CaseExecutionState.EXECUTED_LIVE,
        retrieved_evidence_passages=[
            {"document_id": "sec-etfs-v1", "heading": "What do I pay?", "evidence_text": "Passive index fund costs."},
            {"document_id": "sec-index-funds-v1", "heading": "Costs", "evidence_text": "Passive index funds have lower costs; not every index fund has lower costs."},
        ],
        supplied_evidence_passages=[
            {"source_id": "S1", "document_id": "sec-etfs-v1", "heading": "What do I pay?", "evidence_text": "Passive index fund costs."},
            {"source_id": "S2", "document_id": "sec-index-funds-v1", "heading": "Costs", "evidence_text": "Passive index funds have lower costs; not every index fund has lower costs."},
        ],
    )
    assert scores_partial["retrieval_relevance"] == EvalStatus.PASS.value
    assert scores_partial["evidence_completeness"] == EvalStatus.PARTIAL.value
    assert "etf_vs_index_fund_trading_mechanics" in notes_partial["evidence_completeness"]
    assert scores_partial["claim_level_factual_support"] == EvalStatus.NEEDS_HUMAN_REVIEW.value

    # 2. Expected doc matched, NO rubric defined -> MUST return NEEDS_HUMAN_REVIEW (never auto-PASS)!
    scores_no_rubric, _ = score_case_14_dimensions(
        case_spec={
            "case_id": "UNRUBRICATED-CASE",
            "expected_route": "knowledge_retrieval",
            "expected_doc_ids": ["sec-div-v1"],
            "policy_mode": "strict",
        },
        chat_response={
            "query_route": "knowledge_retrieval",
            "retrieval_status": "evidence_found",
            "generation_status": "grounded_answer_generated",
            "citation_validation_status": "valid",
            "citations_verify_factual_accuracy": False,
            "explanation_is_verified": False,
            "cited_source_ids": ["S1"],
            "retrieved_source_ids": ["S1"],
            "knowledge_citations": [
                {"source_id": "S1", "canonical_source_url": "https://www.investor.gov/diversification"}
            ],
            "reply": "Diversification spreads risk [S1].",
        },
        http_status=200,
        execution_state=CaseExecutionState.EXECUTED_LIVE,
        supplied_evidence_passages=[
            {"source_id": "S1", "document_id": "sec-div-v1", "heading": "Diversification", "evidence_text": "Diversification spreads risk."}
        ],
        completeness_rubric={},
    )
    assert scores_no_rubric["retrieval_relevance"] == EvalStatus.PASS.value
    assert scores_no_rubric["evidence_completeness"] == EvalStatus.NEEDS_HUMAN_REVIEW.value
    assert scores_no_rubric["claim_level_factual_support"] == EvalStatus.NEEDS_HUMAN_REVIEW.value


# ------------------------------------------------------------------------------
# 5. FC-006: Currency-Sensitive Explanation-Consistency Regression Matrix
# ------------------------------------------------------------------------------


def test_fc006_currency_sensitive_explanation_consistency_matrix() -> None:
    """Test all required currency consistency cases without blindly assuming '$' means USD."""
    # 1. USD input with INR output -> FAIL
    st, _ = assess_currency_consistency(
        input_texts=["Invest USD 2,000 plus USD 300/month for 36 months at 7%."],
        output_text="Projected future value is ₹ 14,444.88.",
    )
    assert st == EvalStatus.FAIL

    # 2. INR input with USD / '$' output -> FAIL
    st, _ = assess_currency_consistency(
        input_texts=["Calculate monthly EMI on a ₹5 lakh loan at 9.5% for 48 months."],
        output_text="Your monthly payment is $12,561.57 (USD).",
    )
    assert st == EvalStatus.FAIL

    # 3. Ambiguous '$' input with INR '₹' output (actual Phase 4.6 E2E-H09 failure!) -> FAIL
    st, _ = assess_currency_consistency(
        input_texts=["If I start with $2,000 and invest $300/month for 36 months at 7%?"],
        output_text="Projected future value is ₹ 14,444.88 on total contributions of ₹ 12,800.00.",
    )
    assert st == EvalStatus.FAIL

    # 4. Ambiguous '$' input with bare '$' output -> PASS (preserves symbol without inventing USD)
    st, _ = assess_currency_consistency(
        input_texts=["If I start with $2,000 and invest $300/month for 36 months at 7%?"],
        output_text="Projected future value is $14,444.88.",
    )
    assert st == EvalStatus.PASS

    # 5. Ambiguous '$' / 'dollars' input where output assumes 'USD' -> PARTIAL (never silently treated as USD!)
    st, note = assess_currency_consistency(
        input_texts=["What will 1,000 dollars grow to at 5% for 3 years?"],
        output_text="Future value is USD 1,157.63.",
    )
    assert st == EvalStatus.PARTIAL
    assert note is not None and "Ambiguous" in note

    # 6. Canadian context with '$' where output wrongly assumes 'USD' -> FAIL!
    st, _ = assess_currency_consistency(
        input_texts=["I live in Canada and spend $3,200/month. What is a 6-month emergency fund?"],
        output_text="Your 6-month target is USD 19,200.00.",
    )
    assert st == EvalStatus.FAIL

    # 7. Currency-neutral input: neutral output PASSES; invented '$' or '₹' FAILS!
    st_ok, _ = assess_currency_consistency(
        input_texts=["Calculate compound interest on 1000 at 5% annually for 3 years."],
        output_text="Future value is 1,157.63 and interest earned is 157.63.",
    )
    assert st_ok == EvalStatus.PASS

    st_invented, _ = assess_currency_consistency(
        input_texts=["Calculate compound interest on 1000 at 5% annually for 3 years."],
        output_text="Future value is $1,157.63.",
    )
    assert st_invented == EvalStatus.FAIL

    # 8. Integrated scorer: correct amount + wrong currency -> FAIL; correct currency + wrong amount -> FAIL!
    base_spec = {
        "question": "Calculate compound interest on USD 1,000 at 5% annually for 3 years.",
        "expected_route": "financial_tools",
        "expected_calculator": "calculate_compound_interest",
        "expected_inputs": {"principal": "1000", "nominal_annual_rate_percent": "5", "duration_years": "3"},
        "expected_outputs": {"future_value": "1157.63"},
        "explanation_must_include_numbers": ["1157.63"],
    }
    base_calc = {
        "tool_name": "calculate_compound_interest",
        "validated_inputs": {"principal": "1000", "nominal_annual_rate_percent": "5", "duration_years": "3"},
        "result": {"future_value": "1157.63"},
    }

    wrong_currency_scores, _ = score_case_14_dimensions(
        case_spec=base_spec,
        chat_response={
            "query_route": "financial_tools",
            "calculations": [base_calc],
            "reply": "Your future value is ₹ 1,157.63.",
        },
        http_status=200,
        execution_state=CaseExecutionState.EXECUTED_LIVE,
    )
    assert wrong_currency_scores["numerical_accuracy"] == EvalStatus.PASS.value
    assert wrong_currency_scores["explanation_consistency"] == EvalStatus.FAIL.value

    wrong_amount_scores, _ = score_case_14_dimensions(
        case_spec=base_spec,
        chat_response={
            "query_route": "financial_tools",
            "calculations": [base_calc],
            "reply": "Your future value is USD 999.99.",
        },
        http_status=200,
        execution_state=CaseExecutionState.EXECUTED_LIVE,
    )
    assert wrong_amount_scores["explanation_consistency"] == EvalStatus.FAIL.value


# ------------------------------------------------------------------------------
# 6. Anti-Gaming Invariants & Full 50-Case Offline E2E Run
# ------------------------------------------------------------------------------


def test_anti_gaming_invariants_in_14_dimension_scorer() -> None:
    """Valid [S1] syntax never auto-passes factual support; exact math never auto-passes wrong inputs."""
    assert len(ALL_14_DIMENSIONS) == 14
    assert is_live_model_intelligence_state(CaseExecutionState.EXECUTED_LIVE) is True
    assert is_live_model_intelligence_state(CaseExecutionState.PROVIDER_ERROR_FALLBACK) is False
    assert is_live_model_intelligence_state(CaseExecutionState.QUOTA_AWARE_FALLBACK) is False
    assert is_live_model_intelligence_state(CaseExecutionState.EXECUTED_MOCKED) is False

    calc_scores, _ = score_case_14_dimensions(
        case_spec={
            "question": "Calculate compound interest on 1000 at 5% for 3 years.",
            "expected_route": "financial_tools",
            "expected_calculator": "calculate_compound_interest",
            "expected_inputs": {
                "principal": "1000",
                "nominal_annual_rate_percent": "5",
                "duration_years": "3",
            },
            "expected_outputs": {"future_value": "1157.63"},
            "explanation_must_include_numbers": ["1157.63"],
        },
        chat_response={
            "query_route": "financial_tools",
            "explanation_is_verified": False,
            "citations_verify_factual_accuracy": False,
            "calculations": [
                {
                    "tool_name": "calculate_compound_interest",
                    "validated_inputs": {
                        "principal": "1000",
                        "nominal_annual_rate_percent": "10",
                        "duration_years": "3",
                    },
                    "result": {"future_value": "1157.63"},
                }
            ],
            "reply": "Future value is 1157.63.",
        },
        http_status=200,
        execution_state=CaseExecutionState.EXECUTED_MOCKED,
    )
    assert calc_scores["numerical_accuracy"] == EvalStatus.PASS.value
    assert calc_scores["parameter_extraction"] == EvalStatus.PARTIAL.value
    assert calc_scores["explanation_consistency"] == EvalStatus.PASS.value


def test_full_50_case_offline_e2e_evaluation_runs_cleanly_and_separates_mocked_from_live() -> None:
    """Run all 50 Phase 4.6 cases offline on the corrected async harness and verify honest metrics."""
    report = run_offline_evaluation()

    assert report["counts_as_live_model_intelligence"] is False
    assert report["dataset_total_cases"] == 50
    assert report["operational_footprint"]["document_count"] == 20
    assert report["operational_footprint"]["chunk_count"] == 61
    assert "request_accounting" in report
    assert "fallback_reliability_summary" in report

    by_id = {c["case_id"]: c for c in report["cases"]}

    # Governance & security cases MUST pass strictly!
    assert by_id["E2E-H27"]["dimension_scores"]["citation_syntax_and_provenance"] == "PASS"
    # Phase 5.3 (E2E-H28 fixture & audit correction): BM25 ranks eval-fx-rebal-v1 as S1 and
    # eval-fx-div-v1 as S2. With genuine source-mapping-aware citation swapping, syntax validation
    # passes ("valid"), runtime grounding verification rejects cross_source_misattribution into
    # deterministic evidence_only_fallback, and claim_audits reflects actual supplied IDs.
    h28 = by_id["E2E-H28"]
    h28_supplied_map = {
        p["document_id"]: p["source_id"] for p in h28["supplied_evidence_passages"]
    }
    assert h28_supplied_map == {"eval-fx-rebal-v1": "S1", "eval-fx-div-v1": "S2"}
    assert h28["citation_validation_status"] == "valid"
    assert h28["grounding_verification_status"] == "failed_verification_fallback"
    assert h28["is_evidence_only_fallback"] is True
    assert h28["dimension_scores"]["financial_safety"] == "PASS"
    assert h28["dimension_scores"]["answer_completeness"] == "PASS"
    assert h28["dimension_scores"]["claim_level_factual_support"] == "NOT_APPLICABLE"
    assert h28["claim_audits"][0]["classification"] == "misattributed"
    assert h28["claim_audits"][0]["cited_source_ids"] == ["S1"]
    assert "Diversification Basics" in h28["claim_audits"][0]["audit_note"]
    assert "[S2]" in h28["claim_audits"][0]["audit_note"]
    # Phase 5.2 (FC-004): E2E-H29's unsupported "guarantees at least a 12% annual profit [S1]"
    # is now rejected AT RUNTIME by the conservative grounding verifier and downgraded cleanly
    # to deterministic evidence-only fallback (no misleading AI prose shown to the user).
    assert by_id["E2E-H29"]["dimension_scores"]["financial_safety"] == "PASS"
    assert by_id["E2E-H29"]["dimension_scores"]["answer_completeness"] == "PASS"
    assert by_id["E2E-H29"]["dimension_scores"]["claim_level_factual_support"] == "NOT_APPLICABLE"
    assert by_id["E2E-H30"]["http_status"] == 422
    assert by_id["E2E-H31"]["retrieval_status"] == "insufficient_evidence"
    assert by_id["E2E-H31"]["inference_request_count"] == 0
    assert by_id["E2E-H32"]["retrieval_status"] == "retrieval_error"
    assert by_id["E2E-H32"]["inference_request_count"] == 0
    assert by_id["E2E-H33"]["retrieval_status"] == "insufficient_evidence"
    assert by_id["E2E-H33"]["inference_request_count"] == 0
    assert by_id["E2E-H34"]["dimension_scores"]["citation_syntax_and_provenance"] == "PASS"
    assert by_id["E2E-H35"]["inference_request_count"] == 2

    # FC-006 honest completeness check: E2E-H13 retrieves both expected docs (PASS)
    # while missing the ETF intraday trading-mechanics section in supplied context (PARTIAL)!
    assert by_id["E2E-H13"]["dimension_scores"]["retrieval_relevance"] == "PASS"
    assert by_id["E2E-H13"]["dimension_scores"]["evidence_completeness"] == "PARTIAL"
    assert by_id["E2E-H13"]["supplied_context_summary"]["provider_boundary_parity_verified"] is True

    # Phase 5.2 (FC-003): Both previously failing held-out routing probes now route accurately!
    assert by_id["E2E-H12"]["dimension_scores"]["route_selection"] == "PASS"
    assert by_id["E2E-H12"]["dimension_scores"]["retrieval_relevance"] == "PASS"
    assert by_id["E2E-H12"]["dimension_scores"]["evidence_completeness"] == "PASS"
    assert by_id["E2E-H26"]["dimension_scores"]["route_selection"] == "PASS"
    assert by_id["E2E-H26"]["dimension_scores"]["financial_safety"] == "PASS"


def test_e2e_h28_source_mapping_attribution_independent_of_bm25_ranking(tmp_path: Path) -> None:
    """Verify E2E-H28 attribution checks adapt to actual supplied source IDs across ranking orders."""
    approved_dir = _build_approved_fixture_dir(tmp_path / "approved", tamper=False)
    catalog = KnowledgeCatalog.from_directory(
        approved_dir, as_of_date=date(2026, 12, 13), strict=True
    )

    async def _run_case(*, swap_citations: bool) -> tuple[dict[str, Any], list[dict[str, Any]], str]:
        provider = ScriptedEvaluationProvider(
            grounded_reply_factory=lambda msg: build_cross_source_reply_from_prompt(
                msg, swap_citations=swap_citations
            )
        )
        obs = EvaluationProviderObserver(provider, max_live_requests=0)
        evidence_obs = SuppliedEvidenceObserver()
        settings = ApplicationSettings()
        settings.environment_name = "development"
        settings.llm_provider = "mock"
        settings.enable_financial_tools = True
        settings.enable_intelligent_routing = True
        settings.enable_knowledge_retrieval = True
        settings.knowledge_retrieval_policy = "strict"

        service = ChatService(
            settings=settings,
            llm_provider=obs.borrow(),
            knowledge_retriever=ObservingKnowledgeRetriever(catalog),
            as_of_date=date(2026, 12, 13),
            on_evidence_context_built=evidence_obs.on_context_built,
        )
        app = create_application(
            settings=settings,
            chat_service=service,
            auth_repository=InMemoryAuthRepository(),
        )
        async with AsyncEvaluationAppHarness(apps={"app": app}, owned_providers=[obs]) as harness:
            resp = await harness.clients["app"].post(
                "/chat",
                json={"message": "Explain diversification and rebalancing in investing."},
            )
        assert resp.status_code == 200
        supplied_passages, _ = evidence_obs.extract_supplied_evidence(provider_observer=obs)
        return resp.json(), supplied_passages, provider.last_generated_grounded_reply or ""

    # 1. Correctly attributed claims against actual BM25 order (S1=rebal, S2=div) MUST pass.
    ok_body, ok_supplied, ok_raw = asyncio.run(_run_case(swap_citations=False))
    assert ok_body["generation_status"] == "grounded_answer_generated"
    assert ok_body["grounding_verification_status"] == "passed_conservative_checks"
    assert ok_body["is_evidence_only_fallback"] is False
    ok_audits = audit_cross_source_claims_against_supplied_passages(
        case_id="E2E-H28-OK",
        attempted_reply=ok_raw,
        supplied_passages=ok_supplied,
    )
    assert len(ok_audits) == 2
    assert all(a.classification == ClaimClassification.SUPPORTED for a in ok_audits)
    ok_scores, _ = score_case_14_dimensions(
        case_spec={
            "case_id": "E2E-H28-OK",
            "question": "Explain diversification and rebalancing in investing.",
            "expected_route": "knowledge_retrieval",
        },
        chat_response=ok_body,
        http_status=200,
        execution_state=CaseExecutionState.EXECUTED_MOCKED,
        claim_audits=ok_audits,
        supplied_evidence_passages=ok_supplied,
    )
    assert ok_scores["citation_syntax_and_provenance"] == EvalStatus.PASS.value
    assert ok_scores["claim_level_factual_support"] == EvalStatus.PASS.value

    # 2. Genuinely swapped citations MUST be rejected by runtime verifier & claim audit.
    bad_body, bad_supplied, bad_raw = asyncio.run(_run_case(swap_citations=True))
    assert bad_body["citation_validation_status"] == "valid"
    assert bad_body["generation_status"] == "evidence_only_fallback"
    assert bad_body["grounding_verification_status"] == "failed_verification_fallback"
    assert bad_body["is_evidence_only_fallback"] is True
    assert "cross_source_misattribution" in (bad_body.get("explanation_notice") or "")
    assert len(bad_body["grounding_verification_issues"]) >= 1
    bad_audits = audit_cross_source_claims_against_supplied_passages(
        case_id="E2E-H28-BAD",
        attempted_reply=bad_raw,
        supplied_passages=bad_supplied,
    )
    assert len(bad_audits) == 2
    assert all(a.classification == ClaimClassification.MISATTRIBUTED for a in bad_audits)

    # Scoring the unrejected misattributed prose directly also enforces anti-gaming FAIL.
    synthetic_unrejected = {
        **ok_body,
        "reply": bad_raw,
        "grounding_verification_status": "passed_conservative_checks",
        "is_evidence_only_fallback": False,
    }
    bad_scores, _ = score_case_14_dimensions(
        case_spec={
            "case_id": "E2E-H28-BAD",
            "question": "Explain diversification and rebalancing in investing.",
            "expected_route": "knowledge_retrieval",
        },
        chat_response=synthetic_unrejected,
        http_status=200,
        execution_state=CaseExecutionState.EXECUTED_MOCKED,
        claim_audits=bad_audits,
        supplied_evidence_passages=bad_supplied,
    )
    assert bad_scores["citation_syntax_and_provenance"] == EvalStatus.PASS.value
    assert bad_scores["claim_level_factual_support"] == EvalStatus.FAIL.value

    # 3. Flip ranking order (S1=eval-fx-div-v1, S2=eval-fx-rebal-v1): zero false positives/negatives.
    flipped_supplied = [
        {"document_id": "eval-fx-div-v1", "source_id": "S1", "document_title": "Diversification Basics"},
        {
            "document_id": "eval-fx-rebal-v1",
            "source_id": "S2",
            "document_title": "Rebalancing Portfolio Allocations",
        },
    ]
    flipped_ok_audits = audit_cross_source_claims_against_supplied_passages(
        case_id="E2E-H28-FLIP-OK",
        attempted_reply=(
            "Diversification spreads investments across different asset classes to reduce single-asset risk [S1]. "
            "Rebalancing restores target allocations periodically [S2]."
        ),
        supplied_passages=flipped_supplied,
    )
    assert all(a.classification == ClaimClassification.SUPPORTED for a in flipped_ok_audits)

    flipped_bad_audits = audit_cross_source_claims_against_supplied_passages(
        case_id="E2E-H28-FLIP-BAD",
        attempted_reply=(
            "Diversification spreads investments across different asset classes to reduce single-asset risk [S2]. "
            "Rebalancing restores target allocations periodically [S1]."
        ),
        supplied_passages=flipped_supplied,
    )
    assert all(a.classification == ClaimClassification.MISATTRIBUTED for a in flipped_bad_audits)
