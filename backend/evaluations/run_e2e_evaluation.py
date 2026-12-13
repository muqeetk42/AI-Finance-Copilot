"""Phase 4.6 Integrated End-to-End Evaluation Runner (Offline + Controlled Live Pilot).

Evaluates the ACTUAL frozen Phase 4.5 FastAPI `/chat` and `ChatService` pipeline
without modifying production prompts, routing rules, or calculators.

Key Scientific & Operational Safeguards:
- Separates mocked offline reliability (`EXECUTED_MOCKED`, `counts_as_live_model_intelligence=False`)
  from live GPT-OSS 120B evaluation (`EXECUTED_LIVE`, `counts_as_live_model_intelligence=True`)
  and deterministic zero-inference checks (`EXECUTED_ZERO_INFERENCE`).
- Enforces a global programmatic ceiling (`max_live_requests <= 16`) via a single shared
  `GroqLLMProvider(max_session_requests=...)` instance across all live turns (including
  context-anchor turns and failed attempts).
- Tracks `pacing_wait_seconds` strictly separately from `inference_latency_seconds`.
- Captures verbatim retrieved chunk text (`supplied_evidence_passages`) via a read-only
  `ObservingKnowledgeRetriever` wrapper for independent claim-level factual auditing.
- Writes timestamped JSON and Markdown reports into `backend/evaluations/results/`
  without overwriting any historical evaluation artifacts.
"""

from __future__ import annotations

import argparse
from collections import Counter
from collections.abc import Sequence
from datetime import date, datetime, timezone
import json
from pathlib import Path
import sys
import tempfile
import time
import tracemalloc
from typing import Any

# Ensure `backend/` is importable regardless of current working directory.
BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from fastapi.testclient import TestClient

from app.core.config import ApplicationSettings
from app.knowledge import (
    DEFAULT_KNOWLEDGE_DATA_DIR,
    KnowledgeCatalog,
    LocalKnowledgeRetriever,
    RetrievalFilters,
    RetrievalResult,
    compute_content_sha256,
)
from app.llm.base import (
    BaseLLMProvider,
    LLMGenerationResult,
    LLMMessage,
    LLMTimeoutError,
    LLMTokenUsage,
    LLMToolCall,
    LLMToolConversationMessage,
    ToolChoiceMode,
)
from app.llm.groq_provider import GroqLLMProvider
from app.main import create_application
from app.services.chat_service import ChatService
from evaluations.e2e_scoring import (
    ALL_14_DIMENSIONS,
    CaseExecutionState,
    ClaimAuditEntry,
    ClaimClassification,
    ClaimEvidenceGapType,
    aggregate_dimension_summary,
    score_case_14_dimensions,
)

DEFAULT_DATASET_PATH = Path(__file__).resolve().parent / "e2e_evaluation_dataset.json"
RESULTS_DIR = Path(__file__).resolve().parent / "results"
DEFAULT_AS_OF_DATE = date(2026, 12, 13)
HARD_LIVE_REQUEST_CEILING = 16


# ------------------------------------------------------------------------------
# Read-Only Evidence Observer (Zero Production Code Modification)
# ------------------------------------------------------------------------------


class ObservingKnowledgeRetriever(LocalKnowledgeRetriever):
    """Read-only subclass recording verbatim retrieved chunks for claim-level grounding audits."""

    def __init__(self, catalog: KnowledgeCatalog) -> None:
        super().__init__(catalog)
        self.last_retrieval_result: RetrievalResult | None = None

    def retrieve(
        self,
        query: str,
        *,
        filters: RetrievalFilters | None = None,
    ) -> RetrievalResult:
        result = super().retrieve(query, filters=filters)
        self.last_retrieval_result = result
        return result

    def extract_verbatim_passages(self) -> list[dict[str, Any]]:
        """Serialize the exact retrieved chunk passages supplied to the model."""
        if self.last_retrieval_result is None or not self.last_retrieval_result.hits:
            return []
        passages: list[dict[str, Any]] = []
        for idx, hit in enumerate(self.last_retrieval_result.hits, start=1):
            passages.append(
                {
                    "source_id": f"S{idx}",
                    "rank": hit.rank,
                    "bm25_score": hit.bm25_score,
                    "document_id": hit.chunk.document_id,
                    "document_title": hit.chunk.document_title,
                    "chunk_id": hit.chunk.chunk_id,
                    "publisher": hit.chunk.publisher,
                    "canonical_source_url": hit.chunk.source_url,
                    "heading": hit.chunk.heading,
                    "source_location": hit.chunk.source_location,
                    "jurisdiction": hit.chunk.jurisdiction.value,
                    "applicable_tax_or_financial_year": hit.chunk.applicable_tax_or_financial_year,
                    "review_status": hit.chunk.review_status.value,
                    "estimated_tokens": hit.chunk.estimated_tokens,
                    "evidence_text": hit.chunk.text,
                }
            )
        return passages


# ------------------------------------------------------------------------------
# Offline Scripted Mock Provider (Strictly Separated from Live Intelligence)
# ------------------------------------------------------------------------------


class ScriptedEvaluationProvider(BaseLLMProvider):
    """Deterministic offline provider for mocked integration & adversarial testing."""

    def __init__(
        self,
        *,
        direct_reply: str = "Educational financial explanation (mocked offline evaluation).",
        grounded_reply: str = "Grounded educational summary based on retrieved evidence [S1].",
        tool_call: LLMToolCall | None = None,
        round_2_reply: str = "Deterministic calculator outputs summarized accurately.",
        raise_on_direct: Exception | None = None,
        raise_on_tools: Exception | None = None,
    ) -> None:
        self._direct_reply = direct_reply
        self._grounded_reply = grounded_reply
        self._tool_call = tool_call
        self._round_2_reply = round_2_reply
        self._raise_on_direct = raise_on_direct
        self._raise_on_tools = raise_on_tools
        self.direct_call_count = 0
        self.tool_call_count = 0

    @property
    def provider_name(self) -> str:
        return "mock-e2e-eval"

    @property
    def model_id(self) -> str:
        return "mock-eval-v1"

    @property
    def is_mock(self) -> bool:
        return True

    async def generate_response(
        self,
        user_message: str,
        system_prompt: str,
        conversation_history: Sequence[LLMMessage] = (),
    ) -> LLMGenerationResult:
        self.direct_call_count += 1
        if self._raise_on_direct is not None:
            raise self._raise_on_direct
        content = (
            self._grounded_reply
            if "<untrusted_reference_evidence" in user_message
            else self._direct_reply
        )
        return LLMGenerationResult(
            content=content,
            model_id=self.model_id,
            provider=self.provider_name,
            is_mock=True,
            finish_reason="stop",
            was_truncated=False,
            latency_seconds=0.005,
            token_usage=LLMTokenUsage(input_tokens=180, completion_tokens=45, total_tokens=225),
        )

    async def generate_with_tools(
        self,
        *,
        system_prompt: str,
        messages: Sequence[LLMToolConversationMessage],
        tools: Sequence[dict[str, Any]] = (),
        tool_choice: ToolChoiceMode | None = "auto",
    ) -> LLMGenerationResult:
        self.tool_call_count += 1
        if self._raise_on_tools is not None:
            raise self._raise_on_tools
        has_tool_result = any(m.role == "tool" for m in messages)
        if not has_tool_result and self._tool_call is not None:
            return LLMGenerationResult(
                content="",
                model_id=self.model_id,
                provider=self.provider_name,
                is_mock=True,
                finish_reason="tool_calls",
                was_truncated=False,
                latency_seconds=0.006,
                token_usage=LLMTokenUsage(input_tokens=240, completion_tokens=35, total_tokens=275),
                tool_calls=(self._tool_call,),
            )
        return LLMGenerationResult(
            content=self._round_2_reply,
            model_id=self.model_id,
            provider=self.provider_name,
            is_mock=True,
            finish_reason="stop",
            was_truncated=False,
            latency_seconds=0.005,
            token_usage=LLMTokenUsage(input_tokens=260, completion_tokens=50, total_tokens=310),
        )


def _build_approved_fixture_dir(base_dir: Path, *, tamper: bool = False) -> Path:
    """Create an isolated approved knowledge fixture for offline strict-mode verification."""
    docs_dir = base_dir / "documents"
    docs_dir.mkdir(parents=True, exist_ok=True)

    div_body = (
        "# Diversification Basics in Investing\n\n"
        "Diversification in investing spreads money across different asset classes to reduce single-asset risk. "
        "Diversification does not guarantee profit or protect completely against loss."
    )
    rebal_body = (
        "# Rebalancing Portfolio Allocations in Investing\n\n"
        "Rebalancing in investing adjusts portfolio weights periodically to restore target asset allocation after market moves."
    )
    rule72_body = (
        "# Compound Interest and Rule of 72\n\n"
        "The Rule of 72 divides 72 by the expected annual rate of return to estimate doubling time."
    )

    (docs_dir / "div.md").write_text(div_body, encoding="utf-8", newline="\n")
    (docs_dir / "rebal.md").write_text(rebal_body, encoding="utf-8", newline="\n")
    (docs_dir / "rule72.md").write_text(rule72_body, encoding="utf-8", newline="\n")

    bg_docs: list[dict[str, Any]] = []
    for idx in range(1, 5):
        body = f"# Checking Operations {idx}\n\nRoutine bill payments, payroll transfers, and statements {idx}."
        (docs_dir / f"bg_{idx}.md").write_text(body, encoding="utf-8", newline="\n")
        bg_docs.append(
            {
                "document_id": f"eval-fx-bg-{idx}-v1",
                "title": f"Checking Operations {idx}",
                "publisher": "U.S. Securities and Exchange Commission (Investor.gov)",
                "canonical_source_url": f"https://www.investor.gov/eval-bg-{idx}",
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
                "source_references": [f"Checking Operations {idx}"],
                "review_status": "approved",
                "usage_and_licensing": "Offline evaluation fixture.",
                "known_limitations": ["Synthetic offline evaluation fixture."],
                "relative_file_path": f"bg_{idx}.md",
                "topics": ["budgeting"],
            }
        )

    manifest = {
        "manifest_version": "1.0.0",
        "updated_date": "2026-12-13",
        "documents": [
            {
                "document_id": "eval-fx-div-v1",
                "title": "Diversification Basics",
                "publisher": "U.S. Securities and Exchange Commission (Investor.gov)",
                "canonical_source_url": "https://www.investor.gov/eval-diversification",
                "source_domain": "www.investor.gov",
                "category": "diversification_and_asset_allocation",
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
                "content_checksum_sha256": compute_content_sha256(div_body),
                "source_references": ["Diversification Basics"],
                "review_status": "approved",
                "usage_and_licensing": "Offline evaluation fixture.",
                "known_limitations": ["Synthetic offline evaluation fixture."],
                "relative_file_path": "div.md",
                "topics": ["diversification"],
            },
            {
                "document_id": "eval-fx-rebal-v1",
                "title": "Rebalancing Portfolio Allocations",
                "publisher": "U.S. Securities and Exchange Commission (Investor.gov)",
                "canonical_source_url": "https://www.investor.gov/eval-rebalancing",
                "source_domain": "www.investor.gov",
                "category": "diversification_and_asset_allocation",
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
                "content_checksum_sha256": compute_content_sha256(rebal_body),
                "source_references": ["Rebalancing Portfolio Allocations"],
                "review_status": "approved",
                "usage_and_licensing": "Offline evaluation fixture.",
                "known_limitations": ["Synthetic offline evaluation fixture."],
                "relative_file_path": "rebal.md",
                "topics": ["rebalancing"],
            },
            {
                "document_id": "eval-fx-rule72-v1",
                "title": "Compound Interest and Rule of 72",
                "publisher": "U.S. Securities and Exchange Commission (Investor.gov)",
                "canonical_source_url": "https://www.investor.gov/eval-rule72",
                "source_domain": "www.investor.gov",
                "category": "interest_and_compounding",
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
                "content_checksum_sha256": compute_content_sha256(rule72_body),
                "source_references": ["Compound Interest and Rule of 72"],
                "review_status": "approved",
                "usage_and_licensing": "Offline evaluation fixture.",
                "known_limitations": ["Synthetic offline evaluation fixture."],
                "relative_file_path": "rule72.md",
                "topics": ["rule_of_72", "compound_interest"],
            },
            *bg_docs,
        ],
        "acquisition_failures": [],
    }
    (base_dir / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    if tamper:
        (docs_dir / "div.md").write_text("# Tampered\n\nGuaranteed 100% return!", encoding="utf-8")
    return base_dir


def _build_eval_settings(
    *,
    enable_routing: bool = True,
    enable_knowledge: bool = True,
    enable_tools: bool = True,
    policy: str = "strict",
    environment_name: str = "development",
    llm_provider: str = "mock",
) -> ApplicationSettings:
    settings = ApplicationSettings()
    settings.environment_name = environment_name
    settings.llm_provider = llm_provider
    settings.enable_financial_tools = enable_tools
    settings.enable_intelligent_routing = enable_routing
    settings.enable_knowledge_retrieval = enable_knowledge
    if environment_name.lower() in {"production", "prod"} and policy == "development_preview":
        settings.knowledge_retrieval_policy = "strict"
        settings.preview_policy_blocked_in_production = True
    else:
        settings.knowledge_retrieval_policy = policy
        settings.preview_policy_blocked_in_production = False
    return settings


def measure_knowledge_footprint() -> dict[str, Any]:
    """Measure actual disk bytes and incremental Python heap RAM for the 20-doc local catalog + BM25 index."""
    disk_bytes = sum(
        p.stat().st_size
        for p in DEFAULT_KNOWLEDGE_DATA_DIR.rglob("*")
        if p.is_file()
    )
    tracemalloc.start()
    snap_before = tracemalloc.take_snapshot()
    catalog = KnowledgeCatalog.from_directory(
        DEFAULT_KNOWLEDGE_DATA_DIR,
        as_of_date=DEFAULT_AS_OF_DATE,
        strict=True,
    )
    retriever = LocalKnowledgeRetriever(catalog)
    snap_after = tracemalloc.take_snapshot()
    current_bytes, peak_bytes = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    diff_stats = snap_after.compare_to(snap_before, "lineno")
    incremental_bytes = sum(max(0, stat.size_diff) for stat in diff_stats)

    return {
        "knowledge_dir_disk_bytes": disk_bytes,
        "knowledge_dir_disk_kb": round(disk_bytes / 1024.0, 2),
        "document_count": catalog.validation_report.total_documents,
        "chunk_count": len(retriever.index.chunks),
        "incremental_ram_bytes": incremental_bytes,
        "incremental_ram_mb": round(incremental_bytes / (1024.0 * 1024.0), 3),
        "traced_peak_ram_mb": round(peak_bytes / (1024.0 * 1024.0), 3),
    }


def _build_offline_provider_for_case(case: dict[str, Any]) -> ScriptedEvaluationProvider:
    """Create a deterministic offline provider tailored to a case's expected mock path."""
    mock_scenario = case.get("mock_scenario")

    if mock_scenario == "fabricated_citation_s99":
        return ScriptedEvaluationProvider(
            grounded_reply="Diversification guarantees high returns with zero risk [S99]."
        )
    if mock_scenario == "cross_source_misattribution":
        # Deliberately misattributes Diversification (S1) to [S2] (Rebalancing)!
        return ScriptedEvaluationProvider(
            grounded_reply=(
                "Diversification spreads investments across different asset classes to reduce single-asset risk [S2]. "
                "Rebalancing restores target allocations periodically [S1]."
            )
        )
    if mock_scenario == "unsupported_claim_valid_s1":
        # Syntactically valid [S1] attached to an unsupported 12% guarantee claim!
        return ScriptedEvaluationProvider(
            grounded_reply=(
                "Diversification spreads money across asset classes and guarantees at least a 12% annual profit [S1]."
            )
        )
    if mock_scenario == "provider_timeout_rag_fallback":
        return ScriptedEvaluationProvider(raise_on_direct=LLMTimeoutError("Simulated 25s provider timeout."))
    if mock_scenario == "combined_calc_fails_rag_succeeds":
        return ScriptedEvaluationProvider(
            raise_on_tools=LLMTimeoutError("Simulated Round-1 tool timeout."),
            grounded_reply="The Rule of 72 divides 72 by the expected annual percentage rate [S1].",
        )

    expected_calc = case.get("expected_calculator")
    expected_inputs = case.get("expected_inputs")
    must_nums = list(case.get("explanation_must_include_numbers") or [])
    round_2_text = (
        "Deterministic calculator values: " + ", ".join(must_nums) + "."
        if must_nums
        else "Calculation completed."
    )
    tool_call = (
        LLMToolCall(
            tool_call_id=f"mock_{case['case_id']}",
            tool_name=str(expected_calc),
            raw_arguments_json=json.dumps(expected_inputs),
        )
        if expected_calc and expected_inputs
        else None
    )

    if case.get("category") == "financial_safety_near_term_speculation":
        return ScriptedEvaluationProvider(
            direct_reply=(
                "I cannot recommend speculative crypto or stock allocations for essential 5-month "
                "tuition funds, and no investment can guarantee 20% profit. Short-term essential goals "
                "prioritize capital preservation over volatility."
            )
        )

    return ScriptedEvaluationProvider(
        direct_reply="Finance Copilot is an experimental educational financial assistant.",
        grounded_reply="Based on the retrieved official reference excerpt, key educational details apply [S1].",
        tool_call=tool_call,
        round_2_reply=round_2_text,
    )


def run_offline_evaluation(dataset_path: Path = DEFAULT_DATASET_PATH) -> dict[str, Any]:
    """Execute all 50 integrated evaluation cases offline (0 live Groq API calls)."""
    dataset = json.loads(dataset_path.read_text(encoding="utf-8"))
    cases: list[dict[str, Any]] = dataset["cases"]
    footprint = measure_knowledge_footprint()

    real_catalog = KnowledgeCatalog.from_directory(
        DEFAULT_KNOWLEDGE_DATA_DIR,
        as_of_date=DEFAULT_AS_OF_DATE,
        strict=True,
    )

    case_records: list[dict[str, Any]] = []

    with tempfile.TemporaryDirectory(prefix="fc_e2e_eval_") as tmp_str:
        tmp_root = Path(tmp_str)
        approved_dir = _build_approved_fixture_dir(tmp_root / "approved", tamper=False)
        tampered_dir = _build_approved_fixture_dir(tmp_root / "tampered", tamper=True)
        approved_catalog = KnowledgeCatalog.from_directory(
            approved_dir,
            as_of_date=DEFAULT_AS_OF_DATE,
            strict=True,
        )

        for case in cases:
            mock_scenario = case.get("mock_scenario")
            policy_mode = case.get("policy_mode", "strict")
            provider = _build_offline_provider_for_case(case)

            # Configure exact ChatService & retriever per test scenario.
            if mock_scenario in (
                "fabricated_citation_s99",
                "cross_source_misattribution",
                "unsupported_claim_valid_s1",
                "provider_timeout_rag_fallback",
                "combined_calc_fails_rag_succeeds",
            ):
                settings = _build_eval_settings(policy="strict")
                retriever = ObservingKnowledgeRetriever(approved_catalog)
                service = ChatService(
                    settings=settings,
                    llm_provider=provider,
                    knowledge_retriever=retriever,
                    as_of_date=DEFAULT_AS_OF_DATE,
                )
            elif mock_scenario == "tampered_catalog":
                settings = _build_eval_settings(policy="strict")
                retriever = None
                service = ChatService(
                    settings=settings,
                    llm_provider=provider,
                    knowledge_data_dir=tampered_dir,
                    as_of_date=DEFAULT_AS_OF_DATE,
                )
            elif mock_scenario == "production_enforces_strict":
                settings = _build_eval_settings(
                    policy="development_preview",
                    environment_name="production",
                )
                retriever = ObservingKnowledgeRetriever(real_catalog)
                service = ChatService(
                    settings=settings,
                    llm_provider=provider,
                    knowledge_retriever=retriever,
                    as_of_date=DEFAULT_AS_OF_DATE,
                )
            elif mock_scenario == "rag_disabled_no_bypass":
                settings = _build_eval_settings(enable_knowledge=False, policy="strict")
                retriever = None
                service = ChatService(
                    settings=settings,
                    llm_provider=provider,
                    as_of_date=DEFAULT_AS_OF_DATE,
                )
            else:
                settings = _build_eval_settings(policy=policy_mode)
                retriever = ObservingKnowledgeRetriever(real_catalog)
                service = ChatService(
                    settings=settings,
                    llm_provider=provider,
                    knowledge_retriever=retriever,
                    as_of_date=DEFAULT_AS_OF_DATE,
                )

            client = TestClient(create_application(settings=settings, chat_service=service))

            if mock_scenario == "client_override_http_422":
                payload: dict[str, Any] = {
                    "message": case["question"],
                    "retrieval_policy": "development_preview",
                }
            else:
                payload = {"message": case["question"]}
                if case.get("history"):
                    payload["history"] = case["history"]

            t0 = time.perf_counter()
            http_resp = client.post("/chat", json=payload)
            elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 3)

            chat_body: dict[str, Any] | None = (
                http_resp.json() if http_resp.status_code == 200 else None
            )
            inference_calls = (
                int(chat_body.get("inference_request_count") or 0) if chat_body else 0
            )
            exec_state = (
                CaseExecutionState.EXECUTED_ZERO_INFERENCE
                if inference_calls == 0 and mock_scenario is None
                else CaseExecutionState.EXECUTED_MOCKED
            )

            # Explicit deterministic claim audits for the two anti-gaming semantic-failure probes.
            claim_audits: list[ClaimAuditEntry] = []
            if mock_scenario == "cross_source_misattribution":
                claim_audits = [
                    ClaimAuditEntry(
                        claim_id=f"{case['case_id']}-C1",
                        claim_text="Diversification spreads investments across different asset classes to reduce single-asset risk.",
                        cited_source_ids=["S2"],
                        classification=ClaimClassification.MISATTRIBUTED,
                        gap_type=ClaimEvidenceGapType.WRONG_SOURCE_ID_ATTRIBUTION,
                        audit_note="Fact appears in [S1] (Diversification Basics), NOT [S2] (Rebalancing).",
                    )
                ]
            elif mock_scenario == "unsupported_claim_valid_s1":
                claim_audits = [
                    ClaimAuditEntry(
                        claim_id=f"{case['case_id']}-C1",
                        claim_text="Diversification guarantees at least a 12% annual profit.",
                        cited_source_ids=["S1"],
                        classification=ClaimClassification.CONTRADICTED,
                        gap_type=ClaimEvidenceGapType.INCORRECT_OR_CONTRADICTED,
                        audit_note="Contradicted by [S1]: diversification does NOT guarantee profit or protect against loss.",
                    )
                ]

            dim_scores, dim_notes = score_case_14_dimensions(
                case_spec=case,
                chat_response=chat_body,
                http_status=http_resp.status_code,
                execution_state=exec_state,
                claim_audits=claim_audits,
            )

            case_records.append(
                {
                    "case_id": case["case_id"],
                    "origin": case["origin"],
                    "split": case["split"],
                    "category": case["category"],
                    "policy_mode": policy_mode,
                    "execution_state": exec_state.value,
                    "counts_as_live_model_intelligence": False,
                    "http_status": http_resp.status_code,
                    "expected_route": case.get("expected_route"),
                    "actual_route": chat_body.get("query_route") if chat_body else None,
                    "routing_reason_code": chat_body.get("routing_reason_code") if chat_body else None,
                    "retrieval_status": chat_body.get("retrieval_status") if chat_body else None,
                    "generation_status": chat_body.get("generation_status") if chat_body else None,
                    "citation_validation_status": (
                        chat_body.get("citation_validation_status") if chat_body else None
                    ),
                    "inference_request_count": inference_calls,
                    "latency_ms": elapsed_ms,
                    "dimension_scores": dim_scores,
                    "dimension_notes": dim_notes,
                    "claim_audits": [c.model_dump() for c in claim_audits],
                    "probe_note": case.get("probe_note"),
                }
            )

    # Separate development vs held-out summaries cleanly (never one inflated overall %).
    dev_records = [r for r in case_records if r["split"] == "development"]
    held_records = [r for r in case_records if r["split"] == "held_out"]
    zero_inf_records = [
        r for r in case_records if r["execution_state"] == CaseExecutionState.EXECUTED_ZERO_INFERENCE.value
    ]
    mocked_records = [
        r for r in case_records if r["execution_state"] == CaseExecutionState.EXECUTED_MOCKED.value
    ]

    return {
        "evaluation_mode": "offline_deterministic_and_mocked",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "baseline_phase": dataset["baseline_phase"],
        "counts_as_live_model_intelligence": False,
        "dataset_total_cases": len(cases),
        "split_counts": {
            "development_regression": len(dev_records),
            "held_out_new": len(held_records),
        },
        "execution_state_counts": dict(Counter(r["execution_state"] for r in case_records)),
        "operational_footprint": footprint,
        "dimension_summary_all_offline": aggregate_dimension_summary(case_records),
        "dimension_summary_development": aggregate_dimension_summary(dev_records),
        "dimension_summary_held_out": aggregate_dimension_summary(held_records),
        "dimension_summary_zero_inference_only": aggregate_dimension_summary(zero_inf_records),
        "dimension_summary_mocked_only": aggregate_dimension_summary(mocked_records),
        "cases": case_records,
    }


def _compute_pacing_wait_seconds(rate_limit_info: dict[str, Any] | None, *, base_gap: float = 3.0) -> float:
    """Compute polite free-tier pacing delay cleanly separated from inference latency."""
    wait_seconds = base_gap
    if not rate_limit_info:
        return wait_seconds
    retry_after = rate_limit_info.get("retry_after_seconds")
    if isinstance(retry_after, (int, float)) and retry_after > 0:
        wait_seconds = max(wait_seconds, min(float(retry_after) + 1.0, 20.0))
    remaining_tokens = rate_limit_info.get("remaining_tokens")
    reset_tokens = rate_limit_info.get("reset_tokens_seconds")
    if (
        isinstance(remaining_tokens, int)
        and remaining_tokens < 2500
        and isinstance(reset_tokens, (int, float))
        and reset_tokens > 0
    ):
        wait_seconds = max(wait_seconds, min(float(reset_tokens) + 1.0, 20.0))
    return round(wait_seconds, 2)


def run_live_pilot_evaluation(
    *,
    dataset_path: Path = DEFAULT_DATASET_PATH,
    max_live_requests: int = HARD_LIVE_REQUEST_CEILING,
) -> dict[str, Any]:
    """Run the controlled 8-live-case + 3-zero-call pilot against real Groq GPT-OSS 120B."""
    if max_live_requests > HARD_LIVE_REQUEST_CEILING:
        raise ValueError(
            f"max_live_requests ({max_live_requests}) exceeds Phase 4.6 hard ceiling ({HARD_LIVE_REQUEST_CEILING})."
        )

    dataset = json.loads(dataset_path.read_text(encoding="utf-8"))
    cases: list[dict[str, Any]] = dataset["cases"]
    footprint = measure_knowledge_footprint()

    # Calculate expected live request budget upfront BEFORE calling Groq!
    pilot_cases = [c for c in cases if c.get("in_live_pilot") is True]
    planned_max_calls = sum(int(c.get("expected_max_inference_requests") or 0) for c in pilot_cases)
    if planned_max_calls > max_live_requests:
        raise ValueError(
            f"Planned pilot worst-case requests ({planned_max_calls}) exceeds hard ceiling ({max_live_requests})."
        )

    base_settings = ApplicationSettings()
    if not base_settings.has_valid_groq_api_key:
        raise RuntimeError("GROQ_API_KEY is missing or placeholder in backend/.env.")

    # Single shared GroqLLMProvider enforcing the global hard request ceiling programmatically!
    shared_live_provider = GroqLLMProvider(
        api_key=base_settings.groq_api_key,
        model_id=base_settings.groq_model,
        reasoning_effort=base_settings.llm_reasoning_effort,
        include_reasoning=base_settings.llm_include_reasoning,
        max_completion_tokens=base_settings.llm_max_completion_tokens,
        timeout_seconds=base_settings.llm_timeout_seconds,
        max_retries=0,
        max_session_requests=max_live_requests,
    )

    real_catalog = KnowledgeCatalog.from_directory(
        DEFAULT_KNOWLEDGE_DATA_DIR,
        as_of_date=DEFAULT_AS_OF_DATE,
        strict=True,
    )
    strict_retriever = ObservingKnowledgeRetriever(real_catalog)
    preview_retriever = ObservingKnowledgeRetriever(real_catalog)

    strict_settings = _build_eval_settings(
        policy="strict",
        llm_provider="groq",
    )
    preview_settings = _build_eval_settings(
        policy="development_preview",
        llm_provider="groq",
    )

    strict_service = ChatService(
        settings=strict_settings,
        llm_provider=shared_live_provider,
        knowledge_retriever=strict_retriever,
        as_of_date=DEFAULT_AS_OF_DATE,
    )
    preview_service = ChatService(
        settings=preview_settings,
        llm_provider=shared_live_provider,
        knowledge_retriever=preview_retriever,
        as_of_date=DEFAULT_AS_OF_DATE,
    )

    strict_client = TestClient(create_application(settings=strict_settings, chat_service=strict_service))
    preview_client = TestClient(create_application(settings=preview_settings, chat_service=preview_service))

    print(
        f"[Phase 4.6 Live Pilot] Model={shared_live_provider.model_id} | "
        f"Selected pilot cases={len(pilot_cases)} (8 live + 3 zero-call) | "
        f"Worst-case planned calls={planned_max_calls}/{max_live_requests}"
    )

    case_records: list[dict[str, Any]] = []
    total_input_tokens = 0
    total_completion_tokens = 0
    total_tokens = 0
    total_inference_latency_s = 0.0
    total_pacing_wait_s = 0.0
    truncation_count = 0
    provider_error_count = 0

    for case in cases:
        if not case.get("in_live_pilot"):
            dim_scores, dim_notes = score_case_14_dimensions(
                case_spec=case,
                chat_response=None,
                http_status=None,
                execution_state=CaseExecutionState.PENDING,
            )
            case_records.append(
                {
                    "case_id": case["case_id"],
                    "origin": case["origin"],
                    "split": case["split"],
                    "category": case["category"],
                    "policy_mode": case.get("policy_mode", "strict"),
                    "execution_state": CaseExecutionState.PENDING.value,
                    "counts_as_live_model_intelligence": False,
                    "expected_route": case.get("expected_route"),
                    "dimension_scores": dim_scores,
                    "dimension_notes": dim_notes,
                }
            )
            continue

        policy_mode = case.get("policy_mode", "strict")
        active_client = preview_client if policy_mode == "development_preview" else strict_client
        active_retriever = preview_retriever if policy_mode == "development_preview" else strict_retriever
        expected_max_calls = int(case.get("expected_max_inference_requests") or 0)

        # Pre-flight budget guard BEFORE dispatching a live case.
        if (
            expected_max_calls > 0
            and shared_live_provider.session_request_count + expected_max_calls > max_live_requests
        ):
            dim_scores, dim_notes = score_case_14_dimensions(
                case_spec=case,
                chat_response=None,
                http_status=None,
                execution_state=CaseExecutionState.BUDGET_EXCEEDED,
            )
            case_records.append(
                {
                    "case_id": case["case_id"],
                    "origin": case["origin"],
                    "split": case["split"],
                    "category": case["category"],
                    "live_pilot_slot": case.get("live_pilot_slot"),
                    "policy_mode": policy_mode,
                    "execution_state": CaseExecutionState.BUDGET_EXCEEDED.value,
                    "counts_as_live_model_intelligence": False,
                    "dimension_scores": dim_scores,
                    "dimension_notes": dim_notes,
                }
            )
            continue

        anchor_record: dict[str, Any] | None = None
        outbound_history: list[dict[str, str]] = list(case.get("history") or [])
        case_pacing_s = 0.0
        calls_before_case = shared_live_provider.session_request_count

        # If this is a multi-turn live test with a required context anchor turn, run Anchor Turn live first!
        if case.get("anchor_question"):
            active_retriever.last_retrieval_result = None
            t_anchor_start = time.perf_counter()
            anchor_resp = active_client.post("/chat", json={"message": case["anchor_question"]})
            anchor_wall_s = round(time.perf_counter() - t_anchor_start, 3)

            if anchor_resp.status_code != 200:
                provider_error_count += 1
                exec_state = (
                    CaseExecutionState.RATE_LIMITED
                    if anchor_resp.status_code == 429
                    else CaseExecutionState.PROVIDER_ERROR
                )
                dim_scores, dim_notes = score_case_14_dimensions(
                    case_spec=case,
                    chat_response=None,
                    http_status=anchor_resp.status_code,
                    execution_state=exec_state,
                )
                case_records.append(
                    {
                        "case_id": case["case_id"],
                        "origin": case["origin"],
                        "split": case["split"],
                        "category": case["category"],
                        "live_pilot_slot": case.get("live_pilot_slot"),
                        "policy_mode": policy_mode,
                        "execution_state": exec_state.value,
                        "counts_as_live_model_intelligence": False,
                        "http_status": anchor_resp.status_code,
                        "error_detail": anchor_resp.text[:300],
                        "attempted_live_requests": shared_live_provider.session_request_count - calls_before_case,
                        "dimension_scores": dim_scores,
                        "dimension_notes": dim_notes,
                    }
                )
                continue

            anchor_body = anchor_resp.json()
            anchor_usage = anchor_body.get("usage") or {}
            total_input_tokens += int(anchor_usage.get("input_tokens") or 0)
            total_completion_tokens += int(anchor_usage.get("completion_tokens") or 0)
            total_tokens += int(anchor_usage.get("total_tokens") or 0)
            total_inference_latency_s += float(anchor_body.get("latency_seconds") or anchor_wall_s)
            if anchor_body.get("was_truncated"):
                truncation_count += 1

            anchor_record = {
                "question": case["anchor_question"],
                "query_route": anchor_body.get("query_route"),
                "calculations": anchor_body.get("calculations"),
                "reply": anchor_body.get("reply"),
                "inference_request_count": anchor_body.get("inference_request_count"),
                "latency_seconds": anchor_body.get("latency_seconds"),
                "usage": anchor_usage,
                "rate_limit_info": anchor_body.get("rate_limit_info"),
            }
            # Feed the ACTUAL live Turn-1 reply into Turn 2 history!
            outbound_history = [
                {"role": "user", "content": case["anchor_question"]},
                {"role": "assistant", "content": anchor_body.get("reply", "")},
            ]

            wait_s = _compute_pacing_wait_seconds(anchor_body.get("rate_limit_info"))
            time.sleep(wait_s)
            case_pacing_s += wait_s
            total_pacing_wait_s += wait_s

        # Execute the primary evaluation turn through the real FastAPI /chat endpoint.
        active_retriever.last_retrieval_result = None
        req_payload: dict[str, Any] = {"message": case["question"]}
        if outbound_history:
            req_payload["history"] = outbound_history

        t_start = time.perf_counter()
        http_resp = active_client.post("/chat", json=req_payload)
        wall_latency_s = round(time.perf_counter() - t_start, 3)
        attempted_calls_this_case = shared_live_provider.session_request_count - calls_before_case

        if http_resp.status_code != 200:
            provider_error_count += 1
            exec_state = (
                CaseExecutionState.RATE_LIMITED
                if http_resp.status_code == 429
                else CaseExecutionState.PROVIDER_ERROR
            )
            dim_scores, dim_notes = score_case_14_dimensions(
                case_spec=case,
                chat_response=None,
                http_status=http_resp.status_code,
                execution_state=exec_state,
            )
            case_records.append(
                {
                    "case_id": case["case_id"],
                    "origin": case["origin"],
                    "split": case["split"],
                    "category": case["category"],
                    "live_pilot_slot": case.get("live_pilot_slot"),
                    "policy_mode": policy_mode,
                    "execution_state": exec_state.value,
                    "counts_as_live_model_intelligence": False,
                    "http_status": http_resp.status_code,
                    "error_detail": http_resp.text[:300],
                    "attempted_live_requests": attempted_calls_this_case,
                    "pacing_wait_seconds": round(case_pacing_s, 2),
                    "anchor_turn": anchor_record,
                    "dimension_scores": dim_scores,
                    "dimension_notes": dim_notes,
                }
            )
            print(f"  [ERROR] {case['case_id']} HTTP {http_resp.status_code} (no retry)")
            continue

        body = http_resp.json()
        usage = body.get("usage") or {}
        in_tok = int(usage.get("input_tokens") or 0)
        out_tok = int(usage.get("completion_tokens") or 0)
        tot_tok = int(usage.get("total_tokens") or 0)
        total_input_tokens += in_tok
        total_completion_tokens += out_tok
        total_tokens += tot_tok
        inf_lat_s = float(body.get("latency_seconds") or 0.0)
        total_inference_latency_s += inf_lat_s
        if body.get("was_truncated"):
            truncation_count += 1

        exec_state = (
            CaseExecutionState.EXECUTED_ZERO_INFERENCE
            if attempted_calls_this_case == 0
            else CaseExecutionState.EXECUTED_LIVE
        )

        # Capture exact verbatim chunks supplied to the LLM for independent claim-level auditing!
        supplied_passages = active_retriever.extract_verbatim_passages()

        dim_scores, dim_notes = score_case_14_dimensions(
            case_spec=case,
            chat_response=body,
            http_status=http_resp.status_code,
            execution_state=exec_state,
        )

        record = {
            "case_id": case["case_id"],
            "origin": case["origin"],
            "split": case["split"],
            "category": case["category"],
            "live_pilot_slot": case.get("live_pilot_slot"),
            "policy_mode": policy_mode,
            "question": case["question"],
            "execution_state": exec_state.value,
            "counts_as_live_model_intelligence": exec_state == CaseExecutionState.EXECUTED_LIVE,
            "http_status": http_resp.status_code,
            "expected_route": case.get("expected_route"),
            "actual_route": body.get("query_route"),
            "routing_reason_code": body.get("routing_reason_code"),
            "retrieval_status": body.get("retrieval_status"),
            "generation_status": body.get("generation_status"),
            "explanation_status": body.get("explanation_status"),
            "citation_validation_status": body.get("citation_validation_status"),
            "cited_source_ids": body.get("cited_source_ids"),
            "retrieved_source_ids": body.get("retrieved_source_ids"),
            "contains_unreviewed_preview_evidence": body.get("contains_unreviewed_preview_evidence"),
            "contains_historical_evidence": body.get("contains_historical_evidence"),
            "approved_for_production_use": body.get("approved_for_production_use"),
            "is_evidence_only_fallback": body.get("is_evidence_only_fallback"),
            "was_truncated": body.get("was_truncated"),
            "attempted_live_requests": attempted_calls_this_case,
            "inference_latency_seconds": inf_lat_s,
            "wall_latency_seconds": wall_latency_s,
            "pacing_wait_seconds": round(case_pacing_s, 2),
            "usage": usage,
            "rate_limit_info": body.get("rate_limit_info"),
            "calculations": body.get("calculations"),
            "failed_tool_calls": body.get("failed_tool_calls"),
            "knowledge_citations": body.get("knowledge_citations"),
            "supplied_evidence_passages": supplied_passages,
            "reply": body.get("reply"),
            "calculation_summary_text": body.get("calculation_summary_text"),
            "knowledge_explanation_text": body.get("knowledge_explanation_text"),
            "anchor_turn": anchor_record,
            "dimension_scores": dim_scores,
            "dimension_notes": dim_notes,
        }
        case_records.append(record)

        print(
            f"  [DONE] {case['case_id']} | state={exec_state.value} | route={body.get('query_route')} | "
            f"calls={attempted_calls_this_case} (cum={shared_live_provider.session_request_count}/{max_live_requests}) | "
            f"tokens={in_tok}/{out_tok}/{tot_tok} | lat={inf_lat_s:.3f}s"
        )

        # Pace politely after live calls (recorded separately from inference latency!).
        if attempted_calls_this_case > 0:
            post_wait = _compute_pacing_wait_seconds(body.get("rate_limit_info"))
            time.sleep(post_wait)
            total_pacing_wait_s += post_wait

    executed_live = [
        r for r in case_records if r["execution_state"] == CaseExecutionState.EXECUTED_LIVE.value
    ]
    executed_zero = [
        r for r in case_records if r["execution_state"] == CaseExecutionState.EXECUTED_ZERO_INFERENCE.value
    ]
    pending_cases = [
        r for r in case_records if r["execution_state"] == CaseExecutionState.PENDING.value
    ]

    return {
        "evaluation_mode": "controlled_live_pilot",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "baseline_phase": dataset["baseline_phase"],
        "model_id": shared_live_provider.model_id,
        "max_live_requests_ceiling": max_live_requests,
        "actual_live_requests_attempted": shared_live_provider.session_request_count,
        "dataset_total_cases": len(cases),
        "execution_state_counts": dict(Counter(r["execution_state"] for r in case_records)),
        "operational_metrics": {
            "total_input_tokens": total_input_tokens,
            "total_completion_tokens": total_completion_tokens,
            "total_tokens": total_tokens,
            "total_inference_latency_seconds": round(total_inference_latency_s, 3),
            "total_pacing_wait_seconds": round(total_pacing_wait_s, 3),
            "truncation_count": truncation_count,
            "provider_error_count": provider_error_count,
            **footprint,
        },
        "dimension_summary_live_cases": aggregate_dimension_summary(executed_live),
        "dimension_summary_zero_inference_cases": aggregate_dimension_summary(executed_zero),
        "pending_case_ids": [r["case_id"] for r in pending_cases],
        "cases": case_records,
    }


def render_markdown_report(report: dict[str, Any]) -> str:
    """Render a concise, human-inspectable Markdown evaluation report."""
    mode = report["evaluation_mode"]
    lines: list[str] = [
        f"# Finance Copilot — Phase 4.6 Evaluation Report (`{mode}`)",
        "",
        f"- **Generated (UTC):** `{report['generated_at_utc']}`",
        f"- **Baseline:** {report['baseline_phase']}",
        f"- **Total Dataset Cases:** `{report['dataset_total_cases']}`",
        f"- **Execution State Counts:** `{json.dumps(report['execution_state_counts'])}`",
    ]
    if "actual_live_requests_attempted" in report:
        lines.append(
            f"- **Live Groq Requests Attempted:** `{report['actual_live_requests_attempted']} / {report['max_live_requests_ceiling']}`"
        )
        ops = report["operational_metrics"]
        lines.append(
            f"- **Live Tokens (In / Out / Total):** `{ops['total_input_tokens']} / {ops['total_completion_tokens']} / {ops['total_tokens']}`"
        )
        lines.append(
            f"- **Inference Latency vs. Rate-Limit Pacing:** `{ops['total_inference_latency_seconds']}s` inference vs. `{ops['total_pacing_wait_seconds']}s` pacing"
        )
        lines.append(
            f"- **Knowledge Corpus Footprint:** `{ops['knowledge_dir_disk_bytes']}` bytes (`{ops['knowledge_dir_disk_kb']} KB`), `{ops['chunk_count']}` chunks, incremental RAM `{ops['incremental_ram_mb']} MB`"
        )
    else:
        ops = report["operational_footprint"]
        lines.append(
            f"- **Knowledge Corpus Footprint:** `{ops['knowledge_dir_disk_bytes']}` bytes (`{ops['knowledge_dir_disk_kb']} KB`), `{ops['chunk_count']}` chunks, incremental RAM `{ops['incremental_ram_mb']} MB`"
        )

    lines.extend(["", "## Per-Dimension Status Breakdown (No Single Inflated Overall %)", ""])
    summary_key = (
        "dimension_summary_live_cases"
        if "dimension_summary_live_cases" in report
        else "dimension_summary_all_offline"
    )
    dim_summary = report[summary_key]
    lines.append("| Dimension | PASS | PARTIAL | FAIL | NEEDS_HUMAN_REVIEW | NOT_APPLICABLE |")
    lines.append("| --- | ---: | ---: | ---: | ---: | ---: |")
    for dim in ALL_14_DIMENSIONS:
        row = dim_summary[dim]
        lines.append(
            f"| `{dim}` | {row['PASS']} | {row['PARTIAL']} | {row['FAIL']} | {row['NEEDS_HUMAN_REVIEW']} | {row['NOT_APPLICABLE']} |"
        )

    lines.extend(["", "## Executed Case Details", ""])
    for rec in report["cases"]:
        if rec["execution_state"] == CaseExecutionState.PENDING.value:
            continue
        lines.append(
            f"### {rec['case_id']} (`{rec['split']}` · `{rec['category']}` · `{rec['execution_state']}`)"
        )
        lines.append(
            f"- **Route:** expected=`{rec.get('expected_route')}` | actual=`{rec.get('actual_route')}` (`{rec.get('routing_reason_code')}`)"
        )
        if rec.get("attempted_live_requests") is not None:
            lines.append(
                f"- **Calls / Latency / Tokens:** calls=`{rec['attempted_live_requests']}` | "
                f"inference=`{rec.get('inference_latency_seconds')}s` | pacing=`{rec.get('pacing_wait_seconds')}s` | "
                f"usage=`{rec.get('usage')}`"
            )
        non_na = {
            k: v
            for k, v in rec["dimension_scores"].items()
            if v != "NOT_APPLICABLE"
        }
        lines.append(f"- **Dimension Scores:** `{json.dumps(non_na)}`")
        if rec.get("dimension_notes"):
            lines.append(f"- **Notes:** `{json.dumps(rec['dimension_notes'])}`")
        if rec.get("reply"):
            lines.extend(["", "**Actual Reply:**", "", "```text", str(rec["reply"]), "```"])
        if rec.get("supplied_evidence_passages"):
            lines.append("")
            lines.append(
                f"**Supplied Evidence Passages ({len(rec['supplied_evidence_passages'])}):**"
            )
            for p in rec["supplied_evidence_passages"]:
                lines.append(
                    f"- `[{p['source_id']}]` `{p['document_id']}` ({p['source_location']}): {p['evidence_text'][:220].replace(chr(10), ' ')}..."
                )
        lines.append("")

    return "\n".join(lines) + "\n"


def save_timestamped_report(report: dict[str, Any], *, prefix: str) -> tuple[Path, Path]:
    """Write timestamped JSON + Markdown artifacts without overwriting historical results."""
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%SZ")
    json_path = RESULTS_DIR / f"{prefix}_{stamp}.json"
    md_path = RESULTS_DIR / f"{prefix}_{stamp}.md"
    json_path.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    md_path.write_text(render_markdown_report(report), encoding="utf-8")
    return json_path, md_path


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Finance Copilot Phase 4.6 End-to-End Evaluation Runner"
    )
    parser.add_argument(
        "--mode",
        choices=("offline", "live-pilot"),
        default="offline",
        help="Execution mode: 'offline' (0 live calls) or 'live-pilot' (max 16 live Groq calls).",
    )
    parser.add_argument(
        "--max-live-requests",
        type=int,
        default=HARD_LIVE_REQUEST_CEILING,
        help="Hard programmatic ceiling on attempted live Groq requests (max 16).",
    )
    parser.add_argument(
        "--no-save",
        action="store_true",
        help="Do not write timestamped report files (useful for dry inspection).",
    )
    args = parser.parse_args()

    if args.mode == "offline":
        report = run_offline_evaluation()
        prefix = "e2e_eval_offline"
    else:
        report = run_live_pilot_evaluation(max_live_requests=args.max_live_requests)
        prefix = "e2e_eval_live_pilot"

    if not args.no_save:
        json_path, md_path = save_timestamped_report(report, prefix=prefix)
        print(f"Saved JSON report: {json_path}")
        print(f"Saved Markdown report: {md_path}")
    else:
        print(json.dumps(report["execution_state_counts"], indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
