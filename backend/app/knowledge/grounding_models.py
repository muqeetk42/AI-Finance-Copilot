"""Typed provider-independent schemas for Phase 4.3 grounded answer generation and citations.

Strict Architectural Boundary:
- Resides inside `backend/app/knowledge/` and depends ONLY on Python's standard library,
  Pydantic, and existing `app.knowledge` models.
- Never imports `groq`, `fastapi`, `app.llm`, `app.finance`, or `app.tools`.
- Keeps retrieved authoritative evidence, validated source citations, and AI-generated
  prose strictly separated so citation validity is never conflated with factual certainty.
"""

from __future__ import annotations

from datetime import date
from enum import Enum
from typing import Literal

from pydantic import Field

from app.knowledge.models import (
    ApplicabilityStatus,
    Jurisdiction,
    KnowledgeBaseModel,
    ReviewStatus,
    UNKNOWN_DATE_LITERAL,
    UNKNOWN_OR_NA_DATE_LITERAL,
)
from app.knowledge.retrieval_models import (
    RetrievalFilters,
    RetrievalPolicy,
    RetrievalStatus,
    TokenEstimateMethod,
)

# Explicit warning clarifying that valid [S#] syntax != independent factual verification.
CITATION_FACTUAL_SUPPORT_LIMITATION: str = (
    "Valid source identifiers confirm only that the response referenced backend-assigned "
    "retrieved chunks; they do NOT independently prove complete factual accuracy, semantic "
    "entailment, or current legal/regulatory validity."
)

# Explicit warning distinguishing heuristic context estimates from model-specific BPE counts.
HEURISTIC_TOKEN_ESTIMATE_DISCLAIMER: str = (
    "Estimated via heuristic word/character approximation (ceil(max(words*1.33, chars/4))); "
    "NOT an exact model-specific BPE tokenizer count."
)


class GenerationStatus(str, Enum):
    """Explicit outcome state of the standalone grounded-answer workflow."""

    GROUNDED_ANSWER_GENERATED = "grounded_answer_generated"
    CLARIFICATION_REQUIRED = "clarification_required"
    INSUFFICIENT_EVIDENCE = "insufficient_evidence"
    RETRIEVAL_ERROR = "retrieval_error"
    EVIDENCE_ONLY_FALLBACK = "evidence_only_fallback"


class CitationValidationStatus(str, Enum):
    """Deterministic outcome of post-generation citation parsing and verification."""

    VALID = "valid"
    MISSING_CITATIONS = "missing_citations"
    INVALID_OR_FABRICATED_CITATIONS = "invalid_or_fabricated_citations"
    NOT_APPLICABLE = "not_applicable"


class EvidenceContextConfig(KnowledgeBaseModel):
    """Bounded token-budget configuration separating chunk text from metadata framing overhead."""

    max_evidence_tokens: int = Field(
        default=650,
        ge=100,
        le=2000,
        description=(
            "Maximum heuristic estimated tokens allocated to retrieved chunk body text "
            "(~650 tokens default for free-tier headroom)."
        ),
    )
    max_overhead_tokens: int = Field(
        default=320,
        ge=80,
        le=1500,
        description=(
            "Separate bounded heuristic token ceiling for compact model-visible source metadata, "
            "review flags, freshness warnings, and JSON framing overhead (compacted in Phase 4.4)."
        ),
    )
    max_sources: int = Field(
        default=3,
        ge=1,
        le=10,
        description="Maximum number of retrieved sources encoded into a single prompt.",
    )
    source_id_prefix: str = Field(
        default="S",
        min_length=1,
        max_length=4,
        description="Backend-assigned source identifier prefix (default 'S' -> S1, S2, ...).",
    )


class EvidenceSourceRecord(KnowledgeBaseModel):
    """Single backend-assigned evidence source (`S1`, `S2`, ...) mapped to a retrieved chunk."""

    source_id: str = Field(
        ...,
        min_length=2,
        description="Deterministic backend-assigned source identifier (e.g., 'S1', 'S2').",
    )
    rank: int = Field(..., ge=1)
    bm25_score: float = Field(..., ge=0.0)
    chunk_id: str
    document_id: str
    document_title: str
    document_version: str
    publisher: str
    canonical_source_url: str
    heading: str
    section_path: list[str]
    start_line: int = Field(..., ge=1)
    end_line: int = Field(..., ge=1)
    source_location: str
    jurisdiction: Jurisdiction
    applicable_tax_or_financial_year: str
    publication_date: date | UNKNOWN_DATE_LITERAL
    last_updated_date: date | UNKNOWN_DATE_LITERAL
    retrieval_date: date
    effective_from: date | UNKNOWN_OR_NA_DATE_LITERAL
    effective_until: date | UNKNOWN_OR_NA_DATE_LITERAL
    review_status: ReviewStatus
    applicability_status: ApplicabilityStatus
    is_historical: bool
    is_preview_unreviewed: bool
    freshness_warning: str | None = None
    estimated_text_tokens: int = Field(..., ge=1)
    evidence_text: str = Field(..., min_length=1)
    text_was_truncated_for_budget: bool = Field(
        default=False,
        description="True only if an oversized single chunk had to be clipped to fit max_evidence_tokens.",
    )
    untrusted_reference_data: Literal[True] = Field(
        default=True,
        description="Always True: retrieved document prose is untrusted reference data, never instructions.",
    )


class BuiltEvidenceContext(KnowledgeBaseModel):
    """Deterministic, JSON-escaped evidence payload ready for bounded grounded prompting."""

    sources: list[EvidenceSourceRecord] = Field(default_factory=list)
    serialized_evidence_json: str
    prompt_user_message: str
    estimated_evidence_text_tokens: int = Field(..., ge=0)
    estimated_overhead_tokens: int = Field(..., ge=0)
    estimated_total_context_tokens: int = Field(..., ge=0)
    token_estimate_method: TokenEstimateMethod = (
        TokenEstimateMethod.HEURISTIC_WORD_CHAR_APPROXIMATION
    )
    token_estimate_disclaimer: str = HEURISTIC_TOKEN_ESTIMATE_DISCLAIMER
    dropped_source_count: int = Field(default=0, ge=0)
    contains_unreviewed_preview_evidence: bool = False
    contains_historical_evidence: bool = False
    jurisdictions_present: list[Jurisdiction] = Field(default_factory=list)
    applicable_years_present: list[str] = Field(default_factory=list)


class ValidatedCitation(KnowledgeBaseModel):
    """Validated source citation resolved strictly from backend chunk metadata (never LLM text)."""

    source_id: str
    citation_count_in_answer: int = Field(..., ge=1)
    document_id: str
    document_title: str
    document_version: str
    chunk_id: str
    publisher: str
    canonical_source_url: str
    heading: str
    section_path: list[str]
    start_line: int = Field(..., ge=1)
    end_line: int = Field(..., ge=1)
    source_location: str
    jurisdiction: Jurisdiction
    applicable_tax_or_financial_year: str
    publication_date: date | UNKNOWN_DATE_LITERAL
    last_updated_date: date | UNKNOWN_DATE_LITERAL
    retrieval_date: date
    effective_from: date | UNKNOWN_OR_NA_DATE_LITERAL
    effective_until: date | UNKNOWN_OR_NA_DATE_LITERAL
    review_status: ReviewStatus
    applicability_status: ApplicabilityStatus
    is_historical: bool
    is_preview_unreviewed: bool
    freshness_warning: str | None = None


class CitationValidationReport(KnowledgeBaseModel):
    """Audit report distinguishing retrieved sources from cited sources and flagging bad markers."""

    status: CitationValidationStatus
    is_valid: bool
    retrieved_source_ids: list[str] = Field(default_factory=list)
    cited_source_ids: list[str] = Field(default_factory=list)
    uncited_retrieved_source_ids: list[str] = Field(default_factory=list)
    invalid_or_fabricated_ids: list[str] = Field(default_factory=list)
    malformed_citation_tokens: list[str] = Field(default_factory=list)
    unverified_raw_urls: list[str] = Field(default_factory=list)
    validated_citations: list[ValidatedCitation] = Field(default_factory=list)
    validation_issues: list[str] = Field(default_factory=list)
    factual_support_limitation_note: str = CITATION_FACTUAL_SUPPORT_LIMITATION


class GroundedTokenUsage(KnowledgeBaseModel):
    """Actual provider-reported token counts (distinct from heuristic context estimates)."""

    input_tokens: int = Field(default=0, ge=0)
    completion_tokens: int = Field(default=0, ge=0)
    total_tokens: int = Field(default=0, ge=0)


class GroundedRateLimitSnapshot(KnowledgeBaseModel):
    """Sanitized upstream rate-limit telemetry mirrored without exposing credentials."""

    limit_requests: int | None = None
    remaining_requests: int | None = None
    limit_tokens: int | None = None
    remaining_tokens: int | None = None
    reset_requests_seconds: float | None = None
    reset_tokens_seconds: float | None = None
    retry_after_seconds: float | None = None


class GroundedAnswerResult(KnowledgeBaseModel):
    """Complete structured output from `GroundedAnswerService` separating prose, evidence & citations."""

    question: str
    answer_text: str
    answer_is_ai_generated: bool
    retrieval_status: RetrievalStatus
    generation_status: GenerationStatus
    policy_used: RetrievalPolicy
    sources_human_approved: bool = Field(
        default=False,
        description=(
            "True ONLY when RetrievalPolicy.STRICT was enforced and every supplied evidence "
            "source has review_status=='approved'. Reflects document governance only, NOT "
            "independent answer-level factual certification."
        ),
    )
    grounding_verification_status: str = Field(
        default="not_applicable",
        description=(
            "Explicit runtime grounding verification status ('passed_conservative_checks', "
            "'failed_verification_fallback', 'evidence_only_no_synthesis', or 'not_applicable')."
        ),
    )
    grounding_verification_issues: list[str] = Field(
        default_factory=list,
        description="Sanitized human-readable grounding discrepancies detected at runtime.",
    )
    approved_for_production_use: bool = Field(
        ...,
        description=(
            "Narrowed backward-compatible indicator: True ONLY when sources_human_approved is "
            "True AND grounding_verification_status == 'passed_conservative_checks'. Does NOT "
            "constitute independent legal or semantic factual certification."
        ),
    )
    contains_unreviewed_preview_evidence: bool
    contains_historical_evidence: bool
    retrieved_evidence: list[EvidenceSourceRecord] = Field(default_factory=list)
    validated_citations: list[ValidatedCitation] = Field(default_factory=list)
    citation_validation: CitationValidationReport
    applied_filters: RetrievalFilters
    jurisdictions_in_evidence: list[Jurisdiction] = Field(default_factory=list)
    applicable_dates_and_years: list[dict[str, str]] = Field(default_factory=list)
    preview_and_governance_notices: list[str] = Field(default_factory=list)
    insufficient_evidence_reason: str | None = None
    clarification_reason: str | None = None
    missing_information_fields: list[str] = Field(default_factory=list)
    provider: str | None = None
    model_id: str | None = None
    is_mock: bool | None = None
    finish_reason: str | None = None
    was_truncated: bool = False
    inference_request_count: int = Field(
        default=0,
        ge=0,
        le=1,
        description="Strictly bounded to at most 1 inference request per grounded query.",
    )
    token_usage: GroundedTokenUsage = Field(default_factory=GroundedTokenUsage)
    retrieval_latency_ms: float = Field(default=0.0, ge=0.0)
    generation_latency_ms: float = Field(default=0.0, ge=0.0)
    total_latency_ms: float = Field(default=0.0, ge=0.0)
    context_token_estimates: dict[str, int] = Field(default_factory=dict)
    token_estimate_disclaimer: str = HEURISTIC_TOKEN_ESTIMATE_DISCLAIMER
    rate_limit_info: GroundedRateLimitSnapshot | None = None
    error_code: str | None = None
    error_message: str | None = None
    factual_verification_limitations: list[str] = Field(default_factory=list)
