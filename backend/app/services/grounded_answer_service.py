"""Standalone grounded financial answer generation service (Phase 4.3).

Coordinates our existing metadata-first `LocalKnowledgeRetriever`, deterministic
`build_evidence_context`, swappable `BaseLLMProvider` (`generate_response` only —
zero tool execution, zero retries, strictly max 1 inference call per question),
and deterministic `[S#]` citation validation (`validate_answer_citations`).

Architectural Boundaries:
- Standalone service: NOT wired into FastAPI `/chat` or the frontend yet.
- Keeps `backend/app/knowledge/` strictly decoupled from Groq and FastAPI.
- Never invokes the LLM for `CLARIFICATION_REQUIRED`, `INSUFFICIENT_EVIDENCE`,
  or `RETRIEVAL_ERROR` retrieval states (`inference_request_count == 0`).
- Never silently strips fabricated/malformed citations while presenting unverified
  prose as grounded; falls back cleanly to deterministic evidence-only output.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import date
import logging
import time

from app.core.prompts import FINANCIAL_COPILOT_GROUNDED_SYSTEM_PROMPT
from app.knowledge.citations import (
    build_evidence_only_fallback_text,
    validate_answer_citations,
)
from app.knowledge.context_builder import build_evidence_context
from app.knowledge.grounding_models import (
    BuiltEvidenceContext,
    CITATION_FACTUAL_SUPPORT_LIMITATION,
    CitationValidationReport,
    CitationValidationStatus,
    EvidenceContextConfig,
    EvidenceSourceRecord,
    GenerationStatus,
    GroundedAnswerResult,
    GroundedRateLimitSnapshot,
    GroundedTokenUsage,
)
from app.knowledge.grounding_verifier import (
    GROUNDING_VERIFICATION_LIMITATION_NOTE,
    GroundingVerificationStatus,
    verify_grounded_answer,
)
from app.knowledge.retrieval import LocalKnowledgeRetriever
from app.knowledge.retrieval_models import (
    RetrievalFilters,
    RetrievalPolicy,
    RetrievalStatus,
)
from app.llm.base import (
    BaseLLMProvider,
    LLMRateLimitInfo,
    LLMProviderError,
)

# Log sanitized operational events only — never credentials, raw headers, or internal reasoning.
logger = logging.getLogger("finance_copilot.services.grounded_answer")

# Hard upper bound on question length validated at the standalone service boundary.
MAX_GROUNDED_QUESTION_CHARS: int = 2000

# Mandatory preview notice prepended deterministically whenever unreviewed sources are used.
PREVIEW_ANSWER_BANNER: str = (
    "[DEVELOPMENT PREVIEW — UNREVIEWED SOURCES: One or more cited documents are in "
    "'pending_human_review' status and are NOT approved for production financial guidance.]"
)

# Mandatory historical-year notice prepended deterministically when historical archives are cited.
HISTORICAL_ANSWER_BANNER: str = (
    "[HISTORICAL TAX-YEAR REFERENCE: Cited evidence matches an explicitly requested past "
    "tax year and must NOT be treated as current regulation.]"
)


def _to_rate_limit_snapshot(
    info: LLMRateLimitInfo | None,
) -> GroundedRateLimitSnapshot | None:
    """Translate provider `LLMRateLimitInfo` into a decoupled Pydantic snapshot."""
    if info is None or not info.has_any_data:
        return None
    return GroundedRateLimitSnapshot(
        limit_requests=info.limit_requests,
        remaining_requests=info.remaining_requests,
        limit_tokens=info.limit_tokens,
        remaining_tokens=info.remaining_tokens,
        reset_requests_seconds=info.reset_requests_seconds,
        reset_tokens_seconds=info.reset_tokens_seconds,
        retry_after_seconds=info.retry_after_seconds,
    )


def _format_date_str(value: date | str) -> str:
    return value.isoformat() if isinstance(value, date) else str(value)


def _collect_applicable_dates_summary(
    sources: list[EvidenceSourceRecord],
) -> list[dict[str, str]]:
    """Build compact per-source temporal metadata summaries for structured inspection."""
    return [
        {
            "source_id": rec.source_id,
            "document_id": rec.document_id,
            "jurisdiction": rec.jurisdiction.value,
            "applicable_tax_or_financial_year": rec.applicable_tax_or_financial_year,
            "publication_date": _format_date_str(rec.publication_date),
            "last_updated_date": _format_date_str(rec.last_updated_date),
            "effective_from": _format_date_str(rec.effective_from),
            "effective_until": _format_date_str(rec.effective_until),
            "applicability_status": rec.applicability_status.value,
            "review_status": rec.review_status.value,
        }
        for rec in sources
    ]


def _build_default_factual_limitations(
    *,
    contains_preview: bool,
    contains_historical: bool,
    has_ai_prose: bool,
) -> list[str]:
    """Assemble explicit, honest factual-verification disclosures for every response."""
    limitations: list[str] = [
        "Educational information only — not personalized financial, investment, tax, or legal advice.",
        CITATION_FACTUAL_SUPPORT_LIMITATION,
    ]
    if contains_preview:
        limitations.append(
            "One or more retrieved documents remain in 'pending_human_review' status and have "
            "not been human-approved for production regulatory reliance."
        )
    if contains_historical:
        limitations.append(
            "Historical tax-year references reflect past statutory rules for the requested year "
            "and must not be treated as current tax law."
        )
    if has_ai_prose:
        limitations.append(
            "AI-synthesized explanations are separate from deterministic financial calculators "
            "and have not been independently verified against official live updates."
        )
    return limitations


class GroundedAnswerService:
    """Standalone single-request grounded financial answer orchestrator (Phase 4.3)."""

    def __init__(
        self,
        *,
        retriever: LocalKnowledgeRetriever,
        llm_provider: BaseLLMProvider,
        context_config: EvidenceContextConfig | None = None,
        system_prompt: str = FINANCIAL_COPILOT_GROUNDED_SYSTEM_PROMPT,
        on_evidence_context_built: Callable[[BuiltEvidenceContext], None] | None = None,
    ) -> None:
        self._retriever = retriever
        self._llm_provider = llm_provider
        self._context_config = context_config or EvidenceContextConfig()
        self._system_prompt = system_prompt
        # Purely observational read-only hook (Phase 5.0 FC-006) capturing exact post-budget
        # BuiltEvidenceContext without altering prompts, retrieval, or generation behaviour.
        self._on_evidence_context_built = on_evidence_context_built

    @property
    def retriever(self) -> LocalKnowledgeRetriever:
        return self._retriever

    @property
    def llm_provider(self) -> BaseLLMProvider:
        return self._llm_provider

    def retrieve_evidence_only_without_inference(
        self,
        question: str,
        *,
        filters: RetrievalFilters | None = None,
        reason: str,
        error_code: str = "rate_limit_quota_exhausted",
    ) -> GroundedAnswerResult:
        """Perform deterministic metadata-filtered retrieval & evidence-only fallback with 0 LLM calls.

        Used by COMBINED routes (FC-009) when an earlier subtask hit a provider rate limit or
        exhausted remaining request/token quota so no second upstream call is attempted while
        eligible local reference evidence is still preserved cleanly.
        """
        overall_start = time.perf_counter()
        active_filters = filters or RetrievalFilters(policy=RetrievalPolicy.STRICT)

        def _total_ms() -> float:
            return round((time.perf_counter() - overall_start) * 1000.0, 3)

        cleaned_question = question.strip() if isinstance(question, str) else ""
        if not cleaned_question:
            return GroundedAnswerResult(
                question="",
                answer_text="Unable to process an empty question.",
                answer_is_ai_generated=False,
                retrieval_status=RetrievalStatus.RETRIEVAL_ERROR,
                generation_status=GenerationStatus.RETRIEVAL_ERROR,
                policy_used=active_filters.policy,
                sources_human_approved=False,
                grounding_verification_status=GroundingVerificationStatus.NOT_APPLICABLE.value,
                approved_for_production_use=False,
                contains_unreviewed_preview_evidence=False,
                contains_historical_evidence=False,
                citation_validation=CitationValidationReport(
                    status=CitationValidationStatus.NOT_APPLICABLE,
                    is_valid=False,
                ),
                applied_filters=active_filters,
                inference_request_count=0,
                total_latency_ms=_total_ms(),
                error_code="invalid_question",
                error_message="Question cannot be empty or whitespace.",
                factual_verification_limitations=_build_default_factual_limitations(
                    contains_preview=False,
                    contains_historical=False,
                    has_ai_prose=False,
                ),
            )

        retrieval_result = self._retriever.retrieve(cleaned_question, filters=active_filters)
        if retrieval_result.status != RetrievalStatus.EVIDENCE_FOUND or not retrieval_result.hits:
            fallback_status = (
                GenerationStatus.CLARIFICATION_REQUIRED
                if retrieval_result.status == RetrievalStatus.CLARIFICATION_REQUIRED
                else (
                    GenerationStatus.RETRIEVAL_ERROR
                    if retrieval_result.status == RetrievalStatus.RETRIEVAL_ERROR
                    else GenerationStatus.INSUFFICIENT_EVIDENCE
                )
            )
            detail_reason = (
                retrieval_result.clarification_reason
                or retrieval_result.insufficient_evidence_reason
                or retrieval_result.error_message
                or reason
            )
            return GroundedAnswerResult(
                question=cleaned_question,
                answer_text=detail_reason,
                answer_is_ai_generated=False,
                retrieval_status=retrieval_result.status,
                generation_status=fallback_status,
                policy_used=active_filters.policy,
                sources_human_approved=False,
                grounding_verification_status=GroundingVerificationStatus.NOT_APPLICABLE.value,
                approved_for_production_use=False,
                contains_unreviewed_preview_evidence=False,
                contains_historical_evidence=False,
                citation_validation=CitationValidationReport(
                    status=CitationValidationStatus.NOT_APPLICABLE,
                    is_valid=False,
                ),
                applied_filters=active_filters,
                clarification_reason=retrieval_result.clarification_reason,
                missing_information_fields=list(retrieval_result.missing_information_fields),
                insufficient_evidence_reason=retrieval_result.insufficient_evidence_reason,
                inference_request_count=0,
                retrieval_latency_ms=retrieval_result.latency_ms,
                total_latency_ms=_total_ms(),
                error_code=error_code,
                error_message=reason,
                factual_verification_limitations=_build_default_factual_limitations(
                    contains_preview=False,
                    contains_historical=False,
                    has_ai_prose=False,
                ),
            )

        built_context = build_evidence_context(
            question=cleaned_question,
            retrieval_result=retrieval_result,
            config=self._context_config,
        )
        if self._on_evidence_context_built is not None:
            self._on_evidence_context_built(built_context)

        sources_approved = (
            active_filters.policy == RetrievalPolicy.STRICT
            and not built_context.contains_unreviewed_preview_evidence
        )
        fallback_text = build_evidence_only_fallback_text(
            reason=reason,
            retrieved_sources=built_context.sources,
            contains_preview_evidence=built_context.contains_unreviewed_preview_evidence,
        )
        return GroundedAnswerResult(
            question=cleaned_question,
            answer_text=fallback_text,
            answer_is_ai_generated=False,
            retrieval_status=retrieval_result.status,
            generation_status=GenerationStatus.EVIDENCE_ONLY_FALLBACK,
            policy_used=active_filters.policy,
            sources_human_approved=sources_approved,
            grounding_verification_status=GroundingVerificationStatus.EVIDENCE_ONLY_NO_SYNTHESIS.value,
            approved_for_production_use=False,
            contains_unreviewed_preview_evidence=built_context.contains_unreviewed_preview_evidence,
            contains_historical_evidence=built_context.contains_historical_evidence,
            retrieved_evidence=built_context.sources,
            validated_citations=[],
            citation_validation=CitationValidationReport(
                status=CitationValidationStatus.NOT_APPLICABLE,
                is_valid=False,
                retrieved_source_ids=[s.source_id for s in built_context.sources],
                uncited_retrieved_source_ids=[s.source_id for s in built_context.sources],
                validation_issues=[reason],
            ),
            applied_filters=active_filters,
            jurisdictions_in_evidence=built_context.jurisdictions_present,
            applicable_dates_and_years=_collect_applicable_dates_summary(built_context.sources),
            preview_and_governance_notices=list(retrieval_result.governance_notices),
            inference_request_count=0,
            retrieval_latency_ms=retrieval_result.latency_ms,
            total_latency_ms=_total_ms(),
            context_token_estimates={
                "evidence_text": built_context.estimated_evidence_text_tokens,
                "metadata_and_framing_overhead": built_context.estimated_overhead_tokens,
                "total": built_context.estimated_total_context_tokens,
            },
            error_code=error_code,
            error_message=reason,
            factual_verification_limitations=_build_default_factual_limitations(
                contains_preview=built_context.contains_unreviewed_preview_evidence,
                contains_historical=built_context.contains_historical_evidence,
                has_ai_prose=False,
            ),
        )

    async def generate_grounded_answer(
        self,
        question: str,
        *,
        filters: RetrievalFilters | None = None,
    ) -> GroundedAnswerResult:
        """Execute deterministic retrieval -> bounded evidence framing -> single LLM call -> citation check.

        Strict Guarantees:
        - Default retrieval policy is `RetrievalPolicy.STRICT` (approved docs only).
        - Zero LLM inference calls when retrieval returns clarification, insufficient
          evidence, or error.
        - Maximum 1 LLM inference call per question (`generate_response`, zero tools,
          zero automatic retries).
        - Provider failures, empty/truncated replies, or invalid/missing citations all
          fall back safely to deterministic evidence-only output.
        """
        overall_start = time.perf_counter()
        active_filters = filters or RetrievalFilters(policy=RetrievalPolicy.STRICT)

        def _total_ms() -> float:
            return round((time.perf_counter() - overall_start) * 1000.0, 3)

        # Step 1: Validate user question cleanly before retrieval or inference.
        cleaned_question = question.strip() if isinstance(question, str) else ""
        if not cleaned_question:
            return GroundedAnswerResult(
                question=question if isinstance(question, str) else "",
                answer_text="Unable to process an empty question. Please enter a financial question.",
                answer_is_ai_generated=False,
                retrieval_status=RetrievalStatus.RETRIEVAL_ERROR,
                generation_status=GenerationStatus.RETRIEVAL_ERROR,
                policy_used=active_filters.policy,
                approved_for_production_use=False,
                contains_unreviewed_preview_evidence=False,
                contains_historical_evidence=False,
                citation_validation=CitationValidationReport(
                    status=CitationValidationStatus.NOT_APPLICABLE,
                    is_valid=False,
                ),
                applied_filters=active_filters,
                inference_request_count=0,
                total_latency_ms=_total_ms(),
                error_code="invalid_question",
                error_message="Question cannot be empty or whitespace.",
                factual_verification_limitations=_build_default_factual_limitations(
                    contains_preview=False,
                    contains_historical=False,
                    has_ai_prose=False,
                ),
            )

        if len(cleaned_question) > MAX_GROUNDED_QUESTION_CHARS:
            return GroundedAnswerResult(
                question=cleaned_question[:200] + "...",
                answer_text=(
                    f"Question exceeds the maximum supported length of "
                    f"{MAX_GROUNDED_QUESTION_CHARS} characters. Please shorten your question."
                ),
                answer_is_ai_generated=False,
                retrieval_status=RetrievalStatus.RETRIEVAL_ERROR,
                generation_status=GenerationStatus.RETRIEVAL_ERROR,
                policy_used=active_filters.policy,
                approved_for_production_use=False,
                contains_unreviewed_preview_evidence=False,
                contains_historical_evidence=False,
                citation_validation=CitationValidationReport(
                    status=CitationValidationStatus.NOT_APPLICABLE,
                    is_valid=False,
                ),
                applied_filters=active_filters,
                inference_request_count=0,
                total_latency_ms=_total_ms(),
                error_code="question_too_long",
                error_message=(
                    f"Question length ({len(cleaned_question)}) exceeds "
                    f"MAX_GROUNDED_QUESTION_CHARS ({MAX_GROUNDED_QUESTION_CHARS})."
                ),
                factual_verification_limitations=_build_default_factual_limitations(
                    contains_preview=False,
                    contains_historical=False,
                    has_ai_prose=False,
                ),
            )

        # Step 2: Run existing deterministic metadata-first local retrieval.
        retrieval_result = self._retriever.retrieve(
            cleaned_question,
            filters=active_filters,
        )

        # Step 3a: Zero-inference path — Clarification Required.
        if retrieval_result.status == RetrievalStatus.CLARIFICATION_REQUIRED:
            clarification_text = (
                "Clarification Needed Before Answering:\n"
                f"{retrieval_result.clarification_reason or 'Additional jurisdiction or tax-year context is required.'}"
            )
            return GroundedAnswerResult(
                question=cleaned_question,
                answer_text=clarification_text,
                answer_is_ai_generated=False,
                retrieval_status=retrieval_result.status,
                generation_status=GenerationStatus.CLARIFICATION_REQUIRED,
                policy_used=active_filters.policy,
                approved_for_production_use=False,
                contains_unreviewed_preview_evidence=False,
                contains_historical_evidence=False,
                citation_validation=CitationValidationReport(
                    status=CitationValidationStatus.NOT_APPLICABLE,
                    is_valid=False,
                ),
                applied_filters=active_filters,
                clarification_reason=retrieval_result.clarification_reason,
                missing_information_fields=list(retrieval_result.missing_information_fields),
                inference_request_count=0,
                retrieval_latency_ms=retrieval_result.latency_ms,
                total_latency_ms=_total_ms(),
                factual_verification_limitations=_build_default_factual_limitations(
                    contains_preview=False,
                    contains_historical=False,
                    has_ai_prose=False,
                ),
            )

        # Step 3b: Zero-inference path — Insufficient Evidence (strict unreviewed, expired year, unsupported country, etc.).
        if retrieval_result.status == RetrievalStatus.INSUFFICIENT_EVIDENCE:
            limitation_reason = (
                retrieval_result.insufficient_evidence_reason
                or "No eligible authoritative reference documents were available to support a grounded answer."
            )
            abstain_text = (
                "Insufficient Grounded Evidence:\n"
                f"{limitation_reason}\n"
                "No AI generation was performed so unverified claims are not presented as grounded."
            )
            return GroundedAnswerResult(
                question=cleaned_question,
                answer_text=abstain_text,
                answer_is_ai_generated=False,
                retrieval_status=retrieval_result.status,
                generation_status=GenerationStatus.INSUFFICIENT_EVIDENCE,
                policy_used=active_filters.policy,
                approved_for_production_use=False,
                contains_unreviewed_preview_evidence=False,
                contains_historical_evidence=False,
                citation_validation=CitationValidationReport(
                    status=CitationValidationStatus.NOT_APPLICABLE,
                    is_valid=False,
                ),
                applied_filters=active_filters,
                insufficient_evidence_reason=limitation_reason,
                inference_request_count=0,
                retrieval_latency_ms=retrieval_result.latency_ms,
                total_latency_ms=_total_ms(),
                factual_verification_limitations=_build_default_factual_limitations(
                    contains_preview=False,
                    contains_historical=False,
                    has_ai_prose=False,
                ),
            )

        # Step 3c: Zero-inference path — Retrieval Error (tampered catalog, etc.).
        if retrieval_result.status == RetrievalStatus.RETRIEVAL_ERROR or not retrieval_result.hits:
            safe_error = (
                retrieval_result.error_message
                or "Knowledge retrieval encountered an internal validation error."
            )
            return GroundedAnswerResult(
                question=cleaned_question,
                answer_text=(
                    "Knowledge Retrieval Unavailable:\n"
                    f"{safe_error}"
                ),
                answer_is_ai_generated=False,
                retrieval_status=RetrievalStatus.RETRIEVAL_ERROR,
                generation_status=GenerationStatus.RETRIEVAL_ERROR,
                policy_used=active_filters.policy,
                approved_for_production_use=False,
                contains_unreviewed_preview_evidence=False,
                contains_historical_evidence=False,
                citation_validation=CitationValidationReport(
                    status=CitationValidationStatus.NOT_APPLICABLE,
                    is_valid=False,
                ),
                applied_filters=active_filters,
                inference_request_count=0,
                retrieval_latency_ms=retrieval_result.latency_ms,
                total_latency_ms=_total_ms(),
                error_code="retrieval_error",
                error_message=safe_error,
                factual_verification_limitations=_build_default_factual_limitations(
                    contains_preview=False,
                    contains_historical=False,
                    has_ai_prose=False,
                ),
            )

        # Step 4: Construct bounded, JSON-escaped evidence context with S1..Sn identifiers.
        built_context = build_evidence_context(
            question=cleaned_question,
            retrieval_result=retrieval_result,
            config=self._context_config,
        )
        if self._on_evidence_context_built is not None:
            self._on_evidence_context_built(built_context)
        if not built_context.sources:
            return GroundedAnswerResult(
                question=cleaned_question,
                answer_text=(
                    "Insufficient Grounded Evidence:\n"
                    "Eligible chunks could not fit within the configured evidence context budget."
                ),
                answer_is_ai_generated=False,
                retrieval_status=retrieval_result.status,
                generation_status=GenerationStatus.INSUFFICIENT_EVIDENCE,
                policy_used=active_filters.policy,
                approved_for_production_use=False,
                contains_unreviewed_preview_evidence=False,
                contains_historical_evidence=False,
                citation_validation=CitationValidationReport(
                    status=CitationValidationStatus.NOT_APPLICABLE,
                    is_valid=False,
                ),
                applied_filters=active_filters,
                insufficient_evidence_reason="Retrieved chunks exceeded configured context budget.",
                inference_request_count=0,
                retrieval_latency_ms=retrieval_result.latency_ms,
                total_latency_ms=_total_ms(),
                factual_verification_limitations=_build_default_factual_limitations(
                    contains_preview=False,
                    contains_historical=False,
                    has_ai_prose=False,
                ),
            )

        context_token_estimates = {
            "evidence_text": built_context.estimated_evidence_text_tokens,
            "metadata_and_framing_overhead": built_context.estimated_overhead_tokens,
            "total": built_context.estimated_total_context_tokens,
        }
        applicable_dates_summary = _collect_applicable_dates_summary(built_context.sources)
        governance_notices = list(retrieval_result.governance_notices)
        if built_context.dropped_source_count > 0:
            governance_notices.append(
                f"CONTEXT_BUDGET_TRIMMED: {built_context.dropped_source_count} lower-ranked "
                "chunk(s) omitted to stay within separate evidence and overhead budgets."
            )

        # Step 5: Execute strictly ONE non-tool LLM inference call (no retries, no tools).
        gen_start = time.perf_counter()
        try:
            llm_result = await self._llm_provider.generate_response(
                user_message=built_context.prompt_user_message,
                system_prompt=self._system_prompt,
                conversation_history=(),
            )
        except LLMProviderError as provider_error:
            gen_latency_ms = round((time.perf_counter() - gen_start) * 1000.0, 3)
            logger.warning(
                "Grounded answer LLM call failed with sanitized code '%s'.",
                provider_error.error_code,
            )
            fallback_text = build_evidence_only_fallback_text(
                reason=provider_error.public_message,
                retrieved_sources=built_context.sources,
                contains_preview_evidence=built_context.contains_unreviewed_preview_evidence,
            )
            return GroundedAnswerResult(
                question=cleaned_question,
                answer_text=fallback_text,
                answer_is_ai_generated=False,
                retrieval_status=retrieval_result.status,
                generation_status=GenerationStatus.EVIDENCE_ONLY_FALLBACK,
                policy_used=active_filters.policy,
                sources_human_approved=(
                    active_filters.policy == RetrievalPolicy.STRICT
                    and not built_context.contains_unreviewed_preview_evidence
                ),
                grounding_verification_status=GroundingVerificationStatus.EVIDENCE_ONLY_NO_SYNTHESIS.value,
                approved_for_production_use=False,
                contains_unreviewed_preview_evidence=built_context.contains_unreviewed_preview_evidence,
                contains_historical_evidence=built_context.contains_historical_evidence,
                retrieved_evidence=built_context.sources,
                validated_citations=[],
                citation_validation=CitationValidationReport(
                    status=CitationValidationStatus.NOT_APPLICABLE,
                    is_valid=False,
                    retrieved_source_ids=[s.source_id for s in built_context.sources],
                    uncited_retrieved_source_ids=[s.source_id for s in built_context.sources],
                    validation_issues=[
                        f"Generation failed before citation validation ({provider_error.error_code})."
                    ],
                ),
                applied_filters=active_filters,
                jurisdictions_in_evidence=built_context.jurisdictions_present,
                applicable_dates_and_years=applicable_dates_summary,
                preview_and_governance_notices=governance_notices,
                provider=self._llm_provider.provider_name,
                model_id=self._llm_provider.model_id,
                is_mock=self._llm_provider.is_mock,
                inference_request_count=1,
                retrieval_latency_ms=retrieval_result.latency_ms,
                generation_latency_ms=gen_latency_ms,
                total_latency_ms=_total_ms(),
                context_token_estimates=context_token_estimates,
                rate_limit_info=_to_rate_limit_snapshot(provider_error.rate_limit_info),
                error_code=provider_error.error_code,
                error_message=provider_error.public_message,
                factual_verification_limitations=_build_default_factual_limitations(
                    contains_preview=built_context.contains_unreviewed_preview_evidence,
                    contains_historical=built_context.contains_historical_evidence,
                    has_ai_prose=False,
                ),
            )
        except Exception as unexpected_exc:
            gen_latency_ms = round((time.perf_counter() - gen_start) * 1000.0, 3)
            logger.warning(
                "Unexpected non-provider error during grounded generation (type=%s).",
                type(unexpected_exc).__name__,
            )
            safe_msg = "An unexpected error prevented AI answer synthesis; showing retrieved evidence only."
            fallback_text = build_evidence_only_fallback_text(
                reason=safe_msg,
                retrieved_sources=built_context.sources,
                contains_preview_evidence=built_context.contains_unreviewed_preview_evidence,
            )
            return GroundedAnswerResult(
                question=cleaned_question,
                answer_text=fallback_text,
                answer_is_ai_generated=False,
                retrieval_status=retrieval_result.status,
                generation_status=GenerationStatus.EVIDENCE_ONLY_FALLBACK,
                policy_used=active_filters.policy,
                sources_human_approved=(
                    active_filters.policy == RetrievalPolicy.STRICT
                    and not built_context.contains_unreviewed_preview_evidence
                ),
                grounding_verification_status=GroundingVerificationStatus.EVIDENCE_ONLY_NO_SYNTHESIS.value,
                approved_for_production_use=False,
                contains_unreviewed_preview_evidence=built_context.contains_unreviewed_preview_evidence,
                contains_historical_evidence=built_context.contains_historical_evidence,
                retrieved_evidence=built_context.sources,
                validated_citations=[],
                citation_validation=CitationValidationReport(
                    status=CitationValidationStatus.NOT_APPLICABLE,
                    is_valid=False,
                    retrieved_source_ids=[s.source_id for s in built_context.sources],
                    uncited_retrieved_source_ids=[s.source_id for s in built_context.sources],
                    validation_issues=[safe_msg],
                ),
                applied_filters=active_filters,
                jurisdictions_in_evidence=built_context.jurisdictions_present,
                applicable_dates_and_years=applicable_dates_summary,
                preview_and_governance_notices=governance_notices,
                provider=self._llm_provider.provider_name,
                model_id=self._llm_provider.model_id,
                is_mock=self._llm_provider.is_mock,
                inference_request_count=1,
                retrieval_latency_ms=retrieval_result.latency_ms,
                generation_latency_ms=gen_latency_ms,
                total_latency_ms=_total_ms(),
                context_token_estimates=context_token_estimates,
                error_code="unexpected_generation_error",
                error_message=safe_msg,
                factual_verification_limitations=_build_default_factual_limitations(
                    contains_preview=built_context.contains_unreviewed_preview_evidence,
                    contains_historical=built_context.contains_historical_evidence,
                    has_ai_prose=False,
                ),
            )

        gen_latency_ms = round(llm_result.latency_seconds * 1000.0, 3)
        token_usage = GroundedTokenUsage(
            input_tokens=llm_result.token_usage.input_tokens,
            completion_tokens=llm_result.token_usage.completion_tokens,
            total_tokens=llm_result.token_usage.total_tokens,
        )
        rate_limit_snapshot = _to_rate_limit_snapshot(llm_result.rate_limit_info)
        raw_ai_text = llm_result.content.strip() if isinstance(llm_result.content, str) else ""

        # Step 6: Reject empty or truncated AI completions conservatively -> evidence-only fallback.
        if not raw_ai_text or llm_result.was_truncated:
            reason_code = "empty_response" if not raw_ai_text else "response_truncated"
            reason_msg = (
                "The AI provider returned an empty answer; displaying retrieved evidence only."
                if not raw_ai_text
                else (
                    "The AI answer was truncated at the completion token limit (finish_reason='length') "
                    "and may have omitted required caveats or citations; displaying retrieved evidence only."
                )
            )
            fallback_text = build_evidence_only_fallback_text(
                reason=reason_msg,
                retrieved_sources=built_context.sources,
                contains_preview_evidence=built_context.contains_unreviewed_preview_evidence,
            )
            return GroundedAnswerResult(
                question=cleaned_question,
                answer_text=fallback_text,
                answer_is_ai_generated=False,
                retrieval_status=retrieval_result.status,
                generation_status=GenerationStatus.EVIDENCE_ONLY_FALLBACK,
                policy_used=active_filters.policy,
                sources_human_approved=(
                    active_filters.policy == RetrievalPolicy.STRICT
                    and not built_context.contains_unreviewed_preview_evidence
                ),
                grounding_verification_status=GroundingVerificationStatus.EVIDENCE_ONLY_NO_SYNTHESIS.value,
                approved_for_production_use=False,
                contains_unreviewed_preview_evidence=built_context.contains_unreviewed_preview_evidence,
                contains_historical_evidence=built_context.contains_historical_evidence,
                retrieved_evidence=built_context.sources,
                validated_citations=[],
                citation_validation=CitationValidationReport(
                    status=CitationValidationStatus.NOT_APPLICABLE,
                    is_valid=False,
                    retrieved_source_ids=[s.source_id for s in built_context.sources],
                    uncited_retrieved_source_ids=[s.source_id for s in built_context.sources],
                    validation_issues=[reason_msg],
                ),
                applied_filters=active_filters,
                jurisdictions_in_evidence=built_context.jurisdictions_present,
                applicable_dates_and_years=applicable_dates_summary,
                preview_and_governance_notices=governance_notices,
                provider=llm_result.provider,
                model_id=llm_result.model_id,
                is_mock=llm_result.is_mock,
                finish_reason=llm_result.finish_reason,
                was_truncated=llm_result.was_truncated,
                inference_request_count=1,
                token_usage=token_usage,
                retrieval_latency_ms=retrieval_result.latency_ms,
                generation_latency_ms=gen_latency_ms,
                total_latency_ms=_total_ms(),
                context_token_estimates=context_token_estimates,
                rate_limit_info=rate_limit_snapshot,
                error_code=reason_code,
                error_message=reason_msg,
                factual_verification_limitations=_build_default_factual_limitations(
                    contains_preview=built_context.contains_unreviewed_preview_evidence,
                    contains_historical=built_context.contains_historical_evidence,
                    has_ai_prose=False,
                ),
            )

        # Step 7: Parse and strictly validate all inline [S#] citations against supplied sources.
        citation_report = validate_answer_citations(
            answer_text=raw_ai_text,
            retrieved_sources=built_context.sources,
            require_at_least_one_citation=True,
        )
        sources_approved = (
            active_filters.policy == RetrievalPolicy.STRICT
            and not built_context.contains_unreviewed_preview_evidence
        )

        # If citation validation fails, NEVER silently strip invalid IDs and show ungrounded prose!
        if not citation_report.is_valid:
            failure_reason = (
                "Citation validation failed ("
                + citation_report.status.value
                + "): "
                + "; ".join(citation_report.validation_issues)
            )
            fallback_text = build_evidence_only_fallback_text(
                reason=failure_reason,
                retrieved_sources=built_context.sources,
                contains_preview_evidence=built_context.contains_unreviewed_preview_evidence,
            )
            return GroundedAnswerResult(
                question=cleaned_question,
                answer_text=fallback_text,
                answer_is_ai_generated=False,
                retrieval_status=retrieval_result.status,
                generation_status=GenerationStatus.EVIDENCE_ONLY_FALLBACK,
                policy_used=active_filters.policy,
                sources_human_approved=sources_approved,
                grounding_verification_status=GroundingVerificationStatus.FAILED_VERIFICATION_FALLBACK.value,
                grounding_verification_issues=list(citation_report.validation_issues),
                approved_for_production_use=False,
                contains_unreviewed_preview_evidence=built_context.contains_unreviewed_preview_evidence,
                contains_historical_evidence=built_context.contains_historical_evidence,
                retrieved_evidence=built_context.sources,
                validated_citations=[],
                citation_validation=citation_report,
                applied_filters=active_filters,
                jurisdictions_in_evidence=built_context.jurisdictions_present,
                applicable_dates_and_years=applicable_dates_summary,
                preview_and_governance_notices=governance_notices,
                provider=llm_result.provider,
                model_id=llm_result.model_id,
                is_mock=llm_result.is_mock,
                finish_reason=llm_result.finish_reason,
                was_truncated=llm_result.was_truncated,
                inference_request_count=1,
                token_usage=token_usage,
                retrieval_latency_ms=retrieval_result.latency_ms,
                generation_latency_ms=gen_latency_ms,
                total_latency_ms=_total_ms(),
                context_token_estimates=context_token_estimates,
                rate_limit_info=rate_limit_snapshot,
                error_code=citation_report.status.value,
                error_message=failure_reason,
                factual_verification_limitations=_build_default_factual_limitations(
                    contains_preview=built_context.contains_unreviewed_preview_evidence,
                    contains_historical=built_context.contains_historical_evidence,
                    has_ai_prose=False,
                ),
            )

        # Step 7b (Phase 5.2, FC-004): Conservative runtime factual-grounding verification
        # strictly against the exact post-budget, post-clipping `built_context.sources`.
        # Detects cross-source misattribution, unsupported numerical/percentage claims,
        # contradictions, unsupported investment guarantees, and uncited material assertions.
        grounding_report = verify_grounded_answer(
            answer_text=raw_ai_text,
            supplied_sources=built_context.sources,
            citation_report=citation_report,
        )
        if not grounding_report.is_verified_consistent:
            issue_details = [issue.detail for issue in grounding_report.issues]
            primary_issue_type = grounding_report.issues[0].issue_type
            failure_reason = (
                f"Runtime grounding verification failed ({primary_issue_type}): "
                + "; ".join(issue_details)
            )
            logger.warning(
                "Grounded AI answer rejected by runtime verifier (issue_type=%s, issues=%d).",
                primary_issue_type,
                len(issue_details),
            )
            fallback_text = build_evidence_only_fallback_text(
                reason=failure_reason,
                retrieved_sources=built_context.sources,
                contains_preview_evidence=built_context.contains_unreviewed_preview_evidence,
            )
            return GroundedAnswerResult(
                question=cleaned_question,
                answer_text=fallback_text,
                answer_is_ai_generated=False,
                retrieval_status=retrieval_result.status,
                generation_status=GenerationStatus.EVIDENCE_ONLY_FALLBACK,
                policy_used=active_filters.policy,
                sources_human_approved=sources_approved,
                grounding_verification_status=grounding_report.status.value,
                grounding_verification_issues=issue_details,
                approved_for_production_use=False,
                contains_unreviewed_preview_evidence=built_context.contains_unreviewed_preview_evidence,
                contains_historical_evidence=built_context.contains_historical_evidence,
                retrieved_evidence=built_context.sources,
                validated_citations=[],
                citation_validation=citation_report,
                applied_filters=active_filters,
                jurisdictions_in_evidence=built_context.jurisdictions_present,
                applicable_dates_and_years=applicable_dates_summary,
                preview_and_governance_notices=governance_notices,
                provider=llm_result.provider,
                model_id=llm_result.model_id,
                is_mock=llm_result.is_mock,
                finish_reason=llm_result.finish_reason,
                was_truncated=llm_result.was_truncated,
                inference_request_count=1,
                token_usage=token_usage,
                retrieval_latency_ms=retrieval_result.latency_ms,
                generation_latency_ms=gen_latency_ms,
                total_latency_ms=_total_ms(),
                context_token_estimates=context_token_estimates,
                rate_limit_info=rate_limit_snapshot,
                error_code=primary_issue_type,
                error_message=failure_reason,
                factual_verification_limitations=[
                    *_build_default_factual_limitations(
                        contains_preview=built_context.contains_unreviewed_preview_evidence,
                        contains_historical=built_context.contains_historical_evidence,
                        has_ai_prose=False,
                    ),
                    GROUNDING_VERIFICATION_LIMITATION_NOTE,
                ],
            )

        # Step 8: Assemble final grounded answer with deterministic governance banners when applicable.
        banners: list[str] = []
        if built_context.contains_unreviewed_preview_evidence:
            banners.append(PREVIEW_ANSWER_BANNER)
        if built_context.contains_historical_evidence:
            banners.append(HISTORICAL_ANSWER_BANNER)

        final_answer_text = (
            "\n".join(banners) + "\n\n" + raw_ai_text if banners else raw_ai_text
        )

        # Narrowed production-eligibility signal: holds ONLY when STRICT human-approved sources
        # were used AND conservative runtime grounding checks passed (never independent certification).
        approved_for_prod = (
            sources_approved
            and grounding_report.status == GroundingVerificationStatus.PASSED_CONSERVATIVE_CHECKS
        )

        return GroundedAnswerResult(
            question=cleaned_question,
            answer_text=final_answer_text,
            answer_is_ai_generated=True,
            retrieval_status=retrieval_result.status,
            generation_status=GenerationStatus.GROUNDED_ANSWER_GENERATED,
            policy_used=active_filters.policy,
            sources_human_approved=sources_approved,
            grounding_verification_status=grounding_report.status.value,
            grounding_verification_issues=[],
            approved_for_production_use=approved_for_prod,
            contains_unreviewed_preview_evidence=built_context.contains_unreviewed_preview_evidence,
            contains_historical_evidence=built_context.contains_historical_evidence,
            retrieved_evidence=built_context.sources,
            validated_citations=citation_report.validated_citations,
            citation_validation=citation_report,
            applied_filters=active_filters,
            jurisdictions_in_evidence=built_context.jurisdictions_present,
            applicable_dates_and_years=applicable_dates_summary,
            preview_and_governance_notices=governance_notices,
            provider=llm_result.provider,
            model_id=llm_result.model_id,
            is_mock=llm_result.is_mock,
            finish_reason=llm_result.finish_reason,
            was_truncated=llm_result.was_truncated,
            inference_request_count=1,
            token_usage=token_usage,
            retrieval_latency_ms=retrieval_result.latency_ms,
            generation_latency_ms=gen_latency_ms,
            total_latency_ms=_total_ms(),
            context_token_estimates=context_token_estimates,
            rate_limit_info=rate_limit_snapshot,
            factual_verification_limitations=[
                *_build_default_factual_limitations(
                    contains_preview=built_context.contains_unreviewed_preview_evidence,
                    contains_historical=built_context.contains_historical_evidence,
                    has_ai_prose=True,
                ),
                GROUNDING_VERIFICATION_LIMITATION_NOTE,
            ],
        )
