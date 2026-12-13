"""Typed Pydantic models for Phase 4.2 chunking, BM25 indexing, and metadata-first retrieval.

Design Guarantees:
- Provider-independent and strictly isolated from Groq, FastAPI, financial calculators,
  vector databases, and the frontend.
- Explicitly distinguishes `STRICT` (approved-only default) from `DEVELOPMENT_PREVIEW`
  (unreviewed documents allowed for offline evaluation, clearly flagged as NOT approved
  for production use).
- Explicitly labels heuristic token counts as approximations rather than exact LLM
  tokenizer outputs, and labels BM25 scores as unbounded lexical relevance scores rather
  than calibrated confidence probabilities.
- Marks every chunk with `untrusted_reference_data = True` to enforce prompt-injection
  isolation in future Phase 4.3 RAG integration.
"""

from __future__ import annotations

from datetime import date
from enum import Enum
from typing import Literal

from pydantic import Field

from app.knowledge.models import (
    ApplicabilityStatus,
    FinancialCategory,
    FreshnessType,
    Jurisdiction,
    KnowledgeBaseModel,
    ReviewStatus,
    UNKNOWN_DATE_LITERAL,
    UNKNOWN_OR_NA_DATE_LITERAL,
)


class RetrievalPolicy(str, Enum):
    """Governance policy controlling whether unreviewed documents may be retrieved."""

    STRICT = "strict"
    DEVELOPMENT_PREVIEW = "development_preview"


class RetrievalStatus(str, Enum):
    """Structured outcome state returned by `LocalKnowledgeRetriever.retrieve()`."""

    EVIDENCE_FOUND = "evidence_found"
    CLARIFICATION_REQUIRED = "clarification_required"
    INSUFFICIENT_EVIDENCE = "insufficient_evidence"
    RETRIEVAL_ERROR = "retrieval_error"


class TokenEstimateMethod(str, Enum):
    """Documents how chunk and context token counts were estimated (not exact BPE)."""

    HEURISTIC_WORD_CHAR_APPROXIMATION = "heuristic_word_char_approximation"


class ChunkingConfig(KnowledgeBaseModel):
    """Bounded, configurable parameters for heading-aware deterministic Markdown chunking."""

    target_min_tokens: int = Field(
        default=250,
        ge=50,
        le=600,
        description="Soft target lower bound for substantive section chunks (approximate tokens).",
    )
    target_max_tokens: int = Field(
        default=400,
        ge=100,
        le=800,
        description="Target upper bound per chunk (approximate tokens).",
    )
    hard_max_tokens: int = Field(
        default=450,
        ge=120,
        le=1000,
        description="Hard upper ceiling enforced even on single long paragraphs (approximate tokens).",
    )
    overlap_tokens: int = Field(
        default=40,
        ge=0,
        le=150,
        description="Approximate token overlap retained when splitting an oversized section.",
    )
    max_chunks_per_document: int = Field(
        default=100,
        ge=1,
        le=500,
        description="Safety ceiling bounding total chunk count per source document.",
    )


class DocumentChunk(KnowledgeBaseModel):
    """Single deterministic, traceable chunk extracted from a validated knowledge document."""

    chunk_id: str = Field(
        ...,
        min_length=8,
        description="Stable deterministic ID (`<doc_id>::v<ver>::c<idx>::<hash8>`).",
    )
    document_id: str
    document_title: str
    document_version: str
    document_checksum_sha256: str
    chunk_index: int = Field(..., ge=0)
    text: str = Field(
        ...,
        min_length=1,
        description="Original source chunk prose treated strictly as untrusted reference data.",
    )
    chunk_checksum_sha256: str
    heading: str
    section_path: list[str] = Field(..., min_length=1)
    source_url: str
    publisher: str
    jurisdiction: Jurisdiction
    category: FinancialCategory
    freshness_type: FreshnessType
    applicable_tax_or_financial_year: str
    publication_date: date | UNKNOWN_DATE_LITERAL
    last_updated_date: date | UNKNOWN_DATE_LITERAL
    retrieval_date: date
    effective_from: date | UNKNOWN_OR_NA_DATE_LITERAL
    effective_until: date | UNKNOWN_OR_NA_DATE_LITERAL
    review_status: ReviewStatus
    estimated_tokens: int = Field(..., ge=1)
    token_estimate_method: TokenEstimateMethod = (
        TokenEstimateMethod.HEURISTIC_WORD_CHAR_APPROXIMATION
    )
    start_line: int = Field(..., ge=1)
    end_line: int = Field(..., ge=1)
    source_location: str
    source_references: list[str] = Field(..., min_length=1)
    topics: list[str] = Field(default_factory=list)
    metadata_review_flags: list[str] = Field(default_factory=list)
    untrusted_reference_data: Literal[True] = Field(
        default=True,
        description="Always True: chunk text is untrusted reference data, never executable instructions.",
    )


class RetrievalFilters(KnowledgeBaseModel):
    """Explicit metadata pre-filters applied strictly BEFORE BM25 lexical scoring."""

    policy: RetrievalPolicy = Field(
        default=RetrievalPolicy.STRICT,
        description="Default 'strict' permits approved documents only; 'development_preview' allows pending_human_review.",
    )
    jurisdiction: Jurisdiction | None = Field(
        default=None,
        description="Explicitly supplied user jurisdiction ('in', 'us', or 'jurisdiction_neutral'). Never inferred from '$' or '₹'.",
    )
    unsupported_jurisdiction_code: str | None = Field(
        default=None,
        description="Optional non-catalog jurisdiction code (e.g., 'uk', 'ca', 'au') causing explicit insufficient_evidence.",
    )
    requested_tax_or_financial_year: str | None = Field(
        default=None,
        description="Explicit tax/financial/assessment year requested by the user (e.g., '2025', 'AY 2026-27').",
    )
    as_of_date: date = Field(
        default_factory=date.today,
        description="Reference date for evaluating expiration and effective periods.",
    )
    category: FinancialCategory | None = Field(
        default=None,
        description="Optional primary financial category restriction.",
    )
    allow_unknown_effective_dates: bool = Field(
        default=False,
        description=(
            "Default False: time-sensitive documents with unknown statutory effective periods "
            "are excluded from current regulatory retrieval unless explicitly opted in for conceptual/historical research."
        ),
    )
    top_k: int = Field(
        default=3,
        ge=1,
        le=10,
        description="Maximum number of ranked chunks to return.",
    )
    max_context_tokens: int = Field(
        default=650,
        ge=100,
        le=2000,
        description="Estimated context token budget (target 400-700 tokens for Groq free-tier headroom).",
    )
    min_bm25_score: float = Field(
        default=1.0,
        ge=0.0,
        description="Minimum lexical BM25 score required to avoid forcing irrelevant chunks.",
    )
    min_informative_term_coverage: float = Field(
        default=0.20,
        ge=0.0,
        le=1.0,
        description=(
            "Minimum fraction of distinct informative query terms that must match on multi-term "
            "queries (>= 4 informative terms, also requiring >= 2 matched terms) so stray single-word "
            "collisions like 'time' do not force irrelevant documents into results."
        ),
    )
    min_relative_score_ratio: float | None = Field(
        default=None,
        ge=0.0,
        le=1.0,
        description=(
            "Optional experimental relative-score floor for secondary hits (rank >= 2) expressed as "
            "a fraction of the rank-1 BM25 score (e.g., 0.35 drops secondary hits scoring < 35% of "
            "the top hit). Defaults to None (disabled) so production defaults stay unbiased."
        ),
    )


class SourceCitation(KnowledgeBaseModel):
    """Auditable citation metadata attached to every retrieved evidence chunk."""

    chunk_id: str
    document_id: str
    document_title: str
    document_version: str
    publisher: str
    canonical_source_url: str
    heading: str
    section_path: list[str]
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


class RetrievedChunkHit(KnowledgeBaseModel):
    """Single ranked evidence chunk paired with lexical score, governance flags, and citation."""

    rank: int = Field(..., ge=1)
    bm25_score: float = Field(..., ge=0.0)
    score_interpretation_note: str = Field(
        default=(
            "Unbounded Okapi BM25 lexical relevance score only; NOT a calibrated "
            "confidence probability or proof of factual accuracy."
        )
    )
    matched_terms: list[str] = Field(default_factory=list)
    applicability_status: ApplicabilityStatus
    is_historical: bool
    is_preview_unreviewed: bool
    freshness_warning: str | None = None
    chunk: DocumentChunk
    citation: SourceCitation


class RetrievalResult(KnowledgeBaseModel):
    """Structured, provider-independent retrieval output (never generates financial answers)."""

    query: str
    status: RetrievalStatus
    policy_used: RetrievalPolicy
    contains_unreviewed_preview_evidence: bool
    approved_for_production_use: bool = Field(
        ...,
        description="True ONLY when status=='evidence_found', policy=='strict', and every hit is human-approved.",
    )
    applied_filters: RetrievalFilters
    hits: list[RetrievedChunkHit] = Field(default_factory=list)
    citations: list[SourceCitation] = Field(default_factory=list)
    estimated_context_tokens: int = Field(default=0, ge=0)
    token_estimate_method: TokenEstimateMethod = (
        TokenEstimateMethod.HEURISTIC_WORD_CHAR_APPROXIMATION
    )
    eligible_document_count: int = Field(default=0, ge=0)
    eligible_chunk_count: int = Field(default=0, ge=0)
    latency_ms: float = Field(default=0.0, ge=0.0)
    missing_information_fields: list[str] = Field(default_factory=list)
    clarification_reason: str | None = None
    insufficient_evidence_reason: str | None = None
    error_message: str | None = None
    governance_notices: list[str] = Field(default_factory=list)


class IndexResourceMetrics(KnowledgeBaseModel):
    """Transparent local compute, memory, and chunk-size telemetry for laptop-scale monitoring."""

    total_source_documents: int = Field(..., ge=0)
    total_source_bytes: int = Field(..., ge=0)
    total_chunks: int = Field(..., ge=0)
    deduplicated_chunks_skipped: int = Field(..., ge=0)
    min_chunk_tokens: int = Field(..., ge=0)
    average_chunk_tokens: float = Field(..., ge=0.0)
    max_chunk_tokens: int = Field(..., ge=0)
    vocabulary_size: int = Field(..., ge=0)
    index_build_time_ms: float = Field(..., ge=0.0)
    estimated_index_memory_bytes: int = Field(..., ge=0)
    index_fingerprint_sha256: str
    token_estimate_method: TokenEstimateMethod = (
        TokenEstimateMethod.HEURISTIC_WORD_CHAR_APPROXIMATION
    )
