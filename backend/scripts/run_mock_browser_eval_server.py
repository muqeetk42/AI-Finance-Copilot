"""Offline mocked FastAPI server for Phase 4.6 Section 9 Browser UI Evaluation.

Runs the ACTUAL frozen `create_application()` + `ChatService` + `FinancialQueryRouter`
+ `LocalKnowledgeRetriever` + `FinancialToolOrchestrator` pipeline using a scripted
offline `BaseLLMProvider` and an isolated approved/preview fixture catalog so every
UI state (calculation cards, knowledge source cards, inline citations, historical &
preview warnings, clarification notices, evidence-only fallback, combined partial-success,
mobile layout, New Chat, and mid-flight stale-response protection) can be verified in
a real browser while consuming ZERO live Groq API calls.
"""

from __future__ import annotations

import argparse
import asyncio
from collections.abc import Sequence
from datetime import date
import json
from pathlib import Path
import sys
import tempfile
from typing import Any

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import uvicorn

from app.core.config import ApplicationSettings
from app.knowledge import KnowledgeCatalog, LocalKnowledgeRetriever, compute_content_sha256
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
from app.main import create_application
from app.services.chat_service import ChatService
from tests.auth_test_helpers import InMemoryAuthRepository

AS_OF_DATE = date(2026, 12, 13)


class BrowserEvalMockProvider(BaseLLMProvider):
    """Scripted offline provider exercising every Phase 4.5 UI surface deterministically."""

    @property
    def provider_name(self) -> str:
        return "mock-browser-eval"

    @property
    def model_id(self) -> str:
        return "mock-ui-verifier-v1"

    @property
    def is_mock(self) -> bool:
        # False so the real UI renders grounded/AI/preview/fallback badges exactly as in live mode.
        return False

    async def generate_response(
        self,
        user_message: str,
        system_prompt: str,
        conversation_history: Sequence[LLMMessage] = (),
    ) -> LLMGenerationResult:
        lowered = user_message.lower()

        # Simulate upstream HTTP 429 with Retry-After header for browser error-banner verification.
        if "rate_limit_demo" in lowered:
            raise LLMRateLimitError(
                "The AI service rate limit has been reached. Please wait a moment and try again.",
                rate_limit_info=LLMRateLimitInfo(retry_after_seconds=12.0),
            )

        # Deliberate delay to test mid-flight New Chat AbortController / stale-response guard.
        if "delayed_stale_test" in lowered:
            await asyncio.sleep(2.5)
            return LLMGenerationResult(
                content="STALE_LEAK_SHOULD_NEVER_APPEAR",
                model_id=self.model_id,
                provider=self.provider_name,
                is_mock=False,
                finish_reason="stop",
                was_truncated=False,
                latency_seconds=2.5,
                token_usage=LLMTokenUsage(input_tokens=50, completion_tokens=10, total_tokens=60),
            )

        # Trigger fabricated [S99] citation -> real Evidence-Only Fallback UI!
        if "fallback_demo" in lowered or "fabricated" in lowered:
            return LLMGenerationResult(
                content="Diversification guarantees 25% annual returns [S99].",
                model_id=self.model_id,
                provider=self.provider_name,
                is_mock=False,
                finish_reason="stop",
                was_truncated=False,
                latency_seconds=0.02,
                token_usage=LLMTokenUsage(input_tokens=200, completion_tokens=25, total_tokens=225),
            )

        # Historical Tax Year 2025 US capital gains grounded reply with inline [S1] chip.
        if "tax year 2025" in lowered or "capital gains" in lowered:
            return LLMGenerationResult(
                content=(
                    "For **Tax Year 2025**, U.S. long-term capital gains tax brackets for married "
                    "filing jointly were **0%** up to $96,700 taxable income and **15%** up to "
                    "$600,050 taxable income [S1]. Always verify current tax-year statutes before filing."
                ),
                model_id=self.model_id,
                provider=self.provider_name,
                is_mock=False,
                finish_reason="stop",
                was_truncated=False,
                latency_seconds=0.02,
                token_usage=LLMTokenUsage(input_tokens=260, completion_tokens=60, total_tokens=320),
            )

        # Diversification preview grounded reply with [S1] inside **bold** matching supplied S1.
        if "<untrusted_reference_evidence" in user_message:
            return LLMGenerationResult(
                content=(
                    "**Diversification spreads money across asset classes [S1]** and industry sectors "
                    "to reduce single-holding risk [S1]. Narrowly focused funds concentrating on one "
                    "sector may not provide broad diversification [S1]."
                ),
                model_id=self.model_id,
                provider=self.provider_name,
                is_mock=False,
                finish_reason="stop",
                was_truncated=False,
                latency_seconds=0.02,
                token_usage=LLMTokenUsage(input_tokens=300, completion_tokens=65, total_tokens=365),
            )

        return LLMGenerationResult(
            content="Hello! Finance Copilot is an experimental financial education assistant.",
            model_id=self.model_id,
            provider=self.provider_name,
            is_mock=False,
            finish_reason="stop",
            was_truncated=False,
            latency_seconds=0.01,
            token_usage=LLMTokenUsage(input_tokens=100, completion_tokens=20, total_tokens=120),
        )

    async def generate_with_tools(
        self,
        *,
        system_prompt: str,
        messages: Sequence[LLMToolConversationMessage],
        tools: Sequence[dict[str, Any]] = (),
        tool_choice: ToolChoiceMode | None = "auto",
    ) -> LLMGenerationResult:
        has_tool_result = any(m.role == "tool" for m in messages)
        last_user = next((m.content or "" for m in reversed(messages) if m.role == "user"), "")
        lowered = last_user.lower()

        if not has_tool_result:
            if "emergency fund" in lowered and ("2500" in system_prompt or "2,500" in system_prompt):
                tc = LLMToolCall(
                    tool_call_id="ui_eval_ef_1",
                    tool_name="calculate_emergency_fund",
                    raw_arguments_json=(
                        '{"essential_monthly_expenses":"2500.00","target_months":6,"existing_savings":"4000.00"}'
                    ),
                )
            elif "emi" in lowered or "15,000" in lowered or "15000" in lowered:
                tc = LLMToolCall(
                    tool_call_id="ui_eval_emi_1",
                    tool_name="calculate_loan_emi",
                    raw_arguments_json=(
                        '{"principal":"15000","nominal_annual_rate_percent":"8","duration_months":36}'
                    ),
                )
            else:
                tc = LLMToolCall(
                    tool_call_id="ui_eval_ci_1",
                    tool_name="calculate_compound_interest",
                    raw_arguments_json=(
                        '{"principal":"1000","nominal_annual_rate_percent":"5",'
                        '"duration_years":"3","compounding_frequency":"annually"}'
                    ),
                )
            return LLMGenerationResult(
                content="",
                model_id=self.model_id,
                provider=self.provider_name,
                is_mock=False,
                finish_reason="tool_calls",
                was_truncated=False,
                latency_seconds=0.015,
                token_usage=LLMTokenUsage(input_tokens=250, completion_tokens=30, total_tokens=280),
                tool_calls=(tc,),
            )

        if "emergency fund" in lowered:
            return LLMGenerationResult(
                content=(
                    "Based on your saved USD **2,500.00** monthly essential expenses and USD **4,000.00** "
                    "existing liquid savings, a 6-month emergency fund target is USD **15,000.00** with a "
                    "remaining funding gap of USD **11,000.00**."
                ),
                model_id=self.model_id,
                provider=self.provider_name,
                is_mock=False,
                finish_reason="stop",
                was_truncated=False,
                latency_seconds=0.015,
                token_usage=LLMTokenUsage(input_tokens=280, completion_tokens=45, total_tokens=325),
            )

        return LLMGenerationResult(
            content=(
                "The deterministic calculator returns a monthly EMI of **$470.05** with "
                "theoretical total interest of **$1,921.64** over 36 months."
            ),
            model_id=self.model_id,
            provider=self.provider_name,
            is_mock=False,
            finish_reason="stop",
            was_truncated=False,
            latency_seconds=0.015,
            token_usage=LLMTokenUsage(input_tokens=280, completion_tokens=45, total_tokens=325),
        )


def _create_browser_eval_catalog(base_dir: Path) -> KnowledgeCatalog:
    """Build an isolated fixture catalog containing preview + historical docs (no Rule of 72 doc for combined partial-success!)."""
    docs_dir = base_dir / "documents"
    docs_dir.mkdir(parents=True, exist_ok=True)

    div_body = (
        "# Asset Allocation and Diversification\n\n"
        "### What is diversification?\n\n"
        "Diversification spreads investments across different asset classes and industry sectors "
        "such as consumer goods, health care, and technology to reduce single-holding risk.\n\n"
        "### Narrowly focused funds\n\n"
        "A narrowly focused mutual fund or ETF concentrating on one sector may not provide broad "
        "diversification; review top holdings carefully."
    )
    irs_2025_body = (
        "# U.S. Federal Capital Gains Thresholds (Tax Year 2025)\n\n"
        "For Tax Year 2025, long-term capital gains tax rate thresholds for married filing jointly "
        "apply 0% up to $96,700 taxable income and 15% up to $600,050 taxable income."
    )

    (docs_dir / "div.md").write_text(div_body, encoding="utf-8", newline="\n")
    (docs_dir / "irs_2025.md").write_text(irs_2025_body, encoding="utf-8", newline="\n")

    bg_docs: list[dict[str, Any]] = []
    for idx in range(1, 5):
        body = (
            f"# Checking Guide {idx}\n\n"
            f"Routine monthly utility bill payments, payroll direct deposits, debit card reconciliation, "
            f"and household checking account statements {idx}."
        )
        (docs_dir / f"bg_{idx}.md").write_text(body, encoding="utf-8", newline="\n")
        bg_docs.append(
            {
                "document_id": f"ui-bg-{idx}-v1",
                "title": f"Checking Guide {idx}",
                "publisher": "U.S. Securities and Exchange Commission (Investor.gov)",
                "canonical_source_url": f"https://www.investor.gov/ui-bg-{idx}",
                "source_domain": "www.investor.gov",
                "category": "personal_budgeting_and_saving",
                "content_type": "official_html_excerpt",
                "language": "en",
                "jurisdiction": "jurisdiction_neutral",
                "freshness_type": "evergreen",
                "applicable_tax_or_financial_year": "not_applicable",
                "publication_date": "unknown",
                "last_updated_date": "unknown",
                "retrieval_date": "2026-12-12",
                "effective_from": "not_applicable",
                "effective_until": "not_applicable",
                "version": "1.0.0",
                "content_checksum_sha256": compute_content_sha256(body),
                "source_references": [f"Checking Guide {idx}"],
                "review_status": "pending_human_review",
                "usage_and_licensing": "Offline browser evaluation fixture.",
                "known_limitations": ["Synthetic offline browser evaluation fixture."],
                "relative_file_path": f"bg_{idx}.md",
                "topics": ["budgeting"],
            }
        )

    manifest = {
        "manifest_version": "1.0.0",
        "updated_date": "2026-12-13",
        "documents": [
            {
                "document_id": "ui-sec-div-v1",
                "title": "Asset Allocation and Diversification",
                "publisher": "U.S. Securities and Exchange Commission (Investor.gov)",
                "canonical_source_url": "https://www.investor.gov/introduction-investing/getting-started/asset-allocation",
                "source_domain": "www.investor.gov",
                "category": "diversification_and_asset_allocation",
                "content_type": "official_html_excerpt",
                "language": "en",
                "jurisdiction": "jurisdiction_neutral",
                "freshness_type": "evergreen",
                "applicable_tax_or_financial_year": "not_applicable",
                "publication_date": "unknown",
                "last_updated_date": "unknown",
                "retrieval_date": "2026-12-12",
                "effective_from": "not_applicable",
                "effective_until": "not_applicable",
                "version": "1.0.0",
                "content_checksum_sha256": compute_content_sha256(div_body),
                "source_references": ["What is diversification?"],
                "review_status": "pending_human_review",
                "usage_and_licensing": "Offline browser evaluation fixture.",
                "known_limitations": ["Synthetic offline browser evaluation fixture."],
                "relative_file_path": "div.md",
                "topics": ["diversification"],
            },
            {
                "document_id": "ui-irs-2025-v1",
                "title": "Topic 409 — Capital Gains and Losses (Tax Year 2025)",
                "publisher": "U.S. Internal Revenue Service (IRS)",
                "canonical_source_url": "https://www.irs.gov/taxtopics/tc409",
                "source_domain": "www.irs.gov",
                "category": "taxation_and_jurisdiction",
                "content_type": "official_html_excerpt",
                "language": "en",
                "jurisdiction": "us",
                "freshness_type": "time_sensitive",
                "applicable_tax_or_financial_year": "Tax Year 2025",
                "publication_date": "2025-01-20",
                "last_updated_date": "2025-11-09",
                "retrieval_date": "2026-12-12",
                "effective_from": "2025-01-01",
                "effective_until": "2025-12-31",
                "version": "1.0.0",
                "content_checksum_sha256": compute_content_sha256(irs_2025_body),
                "source_references": ["IRS Topic 409"],
                "review_status": "approved",
                "usage_and_licensing": "Offline browser evaluation fixture.",
                "known_limitations": ["Synthetic offline browser evaluation fixture."],
                "relative_file_path": "irs_2025.md",
                "topics": ["capital_gains", "tax_year_2025"],
            },
            *bg_docs,
        ],
        "acquisition_failures": [],
    }
    (base_dir / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return KnowledgeCatalog.from_directory(base_dir, as_of_date=AS_OF_DATE, strict=True)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Start local mock AI backend server for browser smoke verification (0 Groq calls)."
    )
    parser.add_argument(
        "--use-real-postgres",
        action="store_true",
        help="Use PostgreSQL via backend/.env DATABASE_URL instead of the in-memory test repository.",
    )
    args = parser.parse_args()

    tmp_dir = Path(tempfile.mkdtemp(prefix="fc_browser_ui_eval_"))
    catalog = _create_browser_eval_catalog(tmp_dir)
    retriever = LocalKnowledgeRetriever(catalog)

    settings = ApplicationSettings()
    settings.llm_provider = "mock"
    settings.enable_financial_tools = True
    settings.enable_intelligent_routing = True
    settings.enable_knowledge_retrieval = True
    settings.knowledge_retrieval_policy = "development_preview"
    settings.preview_policy_blocked_in_production = False

    provider = BrowserEvalMockProvider()
    service = ChatService(
        settings=settings,
        llm_provider=provider,
        knowledge_retriever=retriever,
        as_of_date=AS_OF_DATE,
    )
    if args.use_real_postgres:
        if not settings.database_configured:
            raise RuntimeError(
                "DATABASE_URL is not configured; cannot start --use-real-postgres mock server."
            )
        app = create_application(settings=settings, chat_service=service)
    else:
        app = create_application(
            settings=settings,
            chat_service=service,
            auth_repository=InMemoryAuthRepository(),
        )
    uvicorn.run(app, host="localhost", port=8000)


if __name__ == "__main__":
    main()
