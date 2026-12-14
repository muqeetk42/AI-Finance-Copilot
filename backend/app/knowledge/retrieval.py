"""Metadata-first local financial knowledge retriever backed by Okapi BM25 (Phase 4.2).

Retrieval Pipeline (Strict Governance Order):
1. Validate query input and check explicit non-retrievable guardrails:
   - Empty/blank query -> `RETRIEVAL_ERROR`
   - Live market price / real-time quote request -> `INSUFFICIENT_EVIDENCE`
   - Unsupported jurisdiction (explicit code or non-catalog national regime) -> `INSUFFICIENT_EVIDENCE`
   - Jurisdiction-specific tax/regulatory query missing jurisdiction or tax year
     (never inferred from `$` or `₹`) -> `CLARIFICATION_REQUIRED`
2. Apply strict metadata pre-filtering BEFORE lexical ranking:
   - Review policy (`STRICT` = approved only; `DEVELOPMENT_PREVIEW` = approved + pending_human_review)
   - Explicit jurisdiction isolation (`None` -> `jurisdiction_neutral` only; `in` -> `in` + neutral;
     `us` -> `us` + neutral; never silently relabels US docs as neutral)
   - Temporal & historical applicability (`evaluate_applicability(as_of_date, requested_tax_year)`)
   - Optional `category` constraint
3. Rank strictly eligible chunks with deterministic Okapi BM25 (`LocalBM25Index`).
4. Apply informative-term gate, minimum relevance threshold, near-duplicate/overlap pruning,
   `top_k` cap, and estimated context-token budget (`400–700` tokens target).
5. Return structured, provider-independent `RetrievalResult` with complete `SourceCitation`
   provenance and explicit review/freshness warnings — never generating financial answers.
"""

from __future__ import annotations

from datetime import date
import re
import time

from app.knowledge.catalog import KnowledgeCatalog
from app.knowledge.indexing import LocalBM25Index
from app.knowledge.models import (
    ApplicabilityStatus,
    FinancialCategory,
    Jurisdiction,
    ReviewStatus,
)
from app.knowledge.ranking import (
    BM25Config,
    compute_token_jaccard,
    extract_informative_terms,
    tokenize_for_bm25,
)
from app.knowledge.retrieval_models import (
    ChunkingConfig,
    DocumentChunk,
    RetrievalFilters,
    RetrievalPolicy,
    RetrievalResult,
    RetrievalStatus,
    RetrievedChunkHit,
    SourceCitation,
)

# Overlap threshold above which a lower-ranked chunk is treated as redundant.
DEFAULT_MAX_CHUNK_JACCARD_OVERLAP: float = 0.72

# Detects requests for real-time market quotes / live prices unsupported by static local docs.
LIVE_MARKET_DATA_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\b(?:live|current|today'?s|real[- ]?time)\s+(?:stock|share|crypto|bitcoin|eth)\s+price\b", re.IGNORECASE),
    re.compile(r"\b(?:stock|share)\s+price\s+of\b[^?\n]{0,40}\b(?:today|now|currently|live)\b", re.IGNORECASE),
    re.compile(r"\b(?:current|today'?s)\s+(?:closing\s+price|s&p\s*500\s+price|nifty\s+level|sensex\s+level|mortgage\s+rate|repo\s+rate)\b", re.IGNORECASE),
)

# Detects unmistakable non-catalog national tax/statutory agencies or accounts.
UNSUPPORTED_JURISDICTION_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("UK", re.compile(r"\b(?:uk\s+(?:tax|isa|capital\s+gains?|pension|allowance)|hmrc|\bfca\b)\b", re.IGNORECASE)),
    ("Canada", re.compile(r"\b(?:canadian\s+(?:tax|pension)|tfsa|rrsp|cra\s+tax|canada\s+revenue\s+agency)\b", re.IGNORECASE)),
    ("Australia", re.compile(r"\b(?:australian\s+(?:tax|pension)|superannuation|ato\s+tax)\b", re.IGNORECASE)),
    ("Germany/EU", re.compile(r"\b(?:german\s+tax|france\s+tax|french\s+tax|european\s+union\s+tax|eu\s+tax)\b", re.IGNORECASE)),
    ("Singapore", re.compile(r"\b(?:singapore\s+(?:tax|cpf)|iras\s+tax)\b", re.IGNORECASE)),
)

# Bare country names trigger unsupported_jurisdiction ONLY when paired with statutory/regulatory
# context so universal math or investing questions ("I live in Canada — what is compound interest?")
# are never falsely rejected as unsupported national regulation.
BARE_UNSUPPORTED_COUNTRY_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("UK", re.compile(r"\b(?:united\s+kingdom|\buk\b|britain|british)\b", re.IGNORECASE)),
    ("Canada", re.compile(r"\b(?:canada|canadian)\b", re.IGNORECASE)),
    ("Australia", re.compile(r"\b(?:australia|australian)\b", re.IGNORECASE)),
    ("Germany/EU", re.compile(r"\b(?:germany|german|france|french|european\s+union)\b", re.IGNORECASE)),
    ("Singapore", re.compile(r"\b(?:singapore)\b", re.IGNORECASE)),
)

REGULATORY_OR_STATUTORY_CONTEXT_PATTERN = re.compile(
    r"\b(?:tax|taxes|taxation|filing|deduction|exemption|capital\s+gains?|residency|resident|"
    r"pension|retirement\s+account|allowance|contribution\s+limit|regulation|regulatory|"
    r"statute|statutory|law|rules?|regulator|mortgage\s+rules?|credit\s+score\s+rules?)\b",
    re.IGNORECASE,
)

# Signals a jurisdiction-dependent statutory tax / filing question (NOT a general investing query).
JURISDICTION_SPECIFIC_TAX_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\b(?:income\s+tax|capital\s+gains?\s+tax|tax\s+(?:slab|bracket|rate|bill|liability|owe|owed|return|filing|deduction|exemption|residency))\b", re.IGNORECASE),
    re.compile(r"\b(?:filing\s+status|standard\s+deduction|itr[-\s]?[1-4]|form\s+1040|schedule\s+d|section\s+6\b|section\s+112a|section\s+80c)\b", re.IGNORECASE),
)

# Signals a time-sensitive statutory rate/threshold/filing-eligibility question needing a tax year.
YEAR_SENSITIVE_TAX_RULE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\b(?:tax\s+(?:rate|rates|bracket|brackets|slab|slabs|threshold|thresholds|bill|liability|owe|owed))\b", re.IGNORECASE),
    re.compile(r"\b(?:capital\s+gains?\s+(?:rate|rates|threshold|thresholds|tax\s+rate|tax\s+will\s+i\s+owe))\b", re.IGNORECASE),
    re.compile(r"\b(?:which\s+itr|itr[-\s]?[1-4]\s+eligib|return\s+form\s+applicable|salaried\s+individual\s+return)\b", re.IGNORECASE),
    re.compile(r"\b(?:how\s+much\s+(?:income\s+|capital\s+gains?\s+)?tax)\b", re.IGNORECASE),
)

# Detects whether the query text itself explicitly mentions a tax/assessment/financial year
# (currency-safe so '$2025' or '₹2025' is NEVER treated as a tax year).
_AY_FY_EXPLICIT_YEAR_PATTERN = re.compile(r"\b((?:ay|fy)\s*20\d{2}\s*[-/]\s*\d{2,4})\b", re.IGNORECASE)
_TAX_YEAR_EXPLICIT_PATTERN = re.compile(r"\b(tax\s+year\s+20\d{2})\b", re.IGNORECASE)
_BARE_YEAR_PATTERN = re.compile(r"\b(20[12]\d)\b")
_CURRENCY_BEFORE_YEAR_PATTERN = re.compile(
    r"(?:[\$₹€£¥₩]|(?:usd|inr|cad|aud|eur|gbp|jpy|cny|rmb|krw|kwd|bhd|rs\.?|kd|bd))\s*$",
    re.IGNORECASE,
)
_CURRENCY_AFTER_YEAR_PATTERN = re.compile(
    r"^\s*(?:dollars?|rupees?|euros?|pounds?|yen|yuan|won|dinars?|"
    r"usd|inr|cad|aud|eur|gbp|jpy|cny|krw|kwd|bhd|k\b|lakhs?|crores?|millions?|billions?)\b",
    re.IGNORECASE,
)


def _extract_explicit_year_from_query(query: str) -> str | None:
    """Extract an explicitly stated tax/assessment/financial year from standalone query text."""
    ay_match = _AY_FY_EXPLICIT_YEAR_PATTERN.search(query)
    if ay_match:
        return re.sub(r"\s+", " ", ay_match.group(1).strip()).upper()
    ty_match = _TAX_YEAR_EXPLICIT_PATTERN.search(query)
    if ty_match:
        return re.sub(r"\s+", " ", ty_match.group(1).strip()).title()
    for bare in _BARE_YEAR_PATTERN.finditer(query):
        prefix_slice = query[max(0, bare.start() - 12) : bare.start()]
        suffix_slice = query[bare.end() : min(len(query), bare.end() + 18)]
        if _CURRENCY_BEFORE_YEAR_PATTERN.search(prefix_slice):
            continue
        if _CURRENCY_AFTER_YEAR_PATTERN.search(suffix_slice):
            continue
        return f"Tax Year {bare.group(1)}"
    return None


def _detect_unsupported_jurisdiction_in_query(query: str) -> str | None:
    """Return an unsupported country/region label only when non-catalog regulation is targeted.

    Always flags explicit foreign statutory institutions/accounts (HMRC, TFSA, RRSP, CPF),
    while requiring regulatory/tax/statutory context before rejecting a bare country name
    (e.g., "I live in Canada, explain compound interest" remains permitted!).
    """
    for label, pattern in UNSUPPORTED_JURISDICTION_PATTERNS:
        if pattern.search(query):
            return label
    if REGULATORY_OR_STATUTORY_CONTEXT_PATTERN.search(query):
        for label, pattern in BARE_UNSUPPORTED_COUNTRY_PATTERNS:
            if pattern.search(query):
                return label
    return None


def _is_live_market_data_query(query: str) -> bool:
    """Return True when the query asks for live/today's stock prices or real-time rates."""
    return any(pattern.search(query) for pattern in LIVE_MARKET_DATA_PATTERNS)


def _is_jurisdiction_specific_tax_query(query: str) -> bool:
    """Return True when the query asks about statutory taxation or tax filing rules."""
    return any(pattern.search(query) for pattern in JURISDICTION_SPECIFIC_TAX_PATTERNS)


def _is_year_sensitive_tax_rule_query(query: str) -> bool:
    """Return True when the query asks for annually varying tax thresholds, slabs, or forms."""
    return any(pattern.search(query) for pattern in YEAR_SENSITIVE_TAX_RULE_PATTERNS)


def _build_freshness_warning(
    chunk: DocumentChunk,
    applicability: ApplicabilityStatus,
    as_of_date: date,
) -> str | None:
    """Generate a clear, honest temporal governance warning whenever a chunk is non-current."""
    if applicability == ApplicabilityStatus.HISTORICAL_TAX_YEAR_MATCH:
        return (
            f"Historical tax-year reference ({chunk.applicable_tax_or_financial_year}, "
            f"effective_until={chunk.effective_until}); NOT current regulation as of {as_of_date.isoformat()}."
        )
    if applicability == ApplicabilityStatus.TAX_YEAR_MATCH_UNKNOWN_EFFECTIVE_DATES:
        return (
            f"Matched requested tax/assessment year ({chunk.applicable_tax_or_financial_year}), "
            "but statutory effective_from/effective_until dates remain 'unknown' and require human verification."
        )
    if applicability == ApplicabilityStatus.UNKNOWN_EFFECTIVE_PERIOD:
        return (
            f"Time-sensitive document with unknown statutory effective period "
            f"(publication_date={chunk.publication_date}, last_updated_date={chunk.last_updated_date}); "
            "retrieved for conceptual/historical reference only — NOT verified as current regulation."
        )
    return None


class LocalKnowledgeRetriever:
    """Deterministic, metadata-first local retrieval engine over `KnowledgeCatalog` + `LocalBM25Index`."""

    def __init__(
        self,
        catalog: KnowledgeCatalog,
        *,
        chunking_config: ChunkingConfig | None = None,
        bm25_config: BM25Config | None = None,
        max_chunk_jaccard_overlap: float = DEFAULT_MAX_CHUNK_JACCARD_OVERLAP,
    ) -> None:
        self._catalog = catalog
        self._chunking_config = chunking_config or ChunkingConfig()
        self._bm25_config = bm25_config or BM25Config()
        self._max_chunk_jaccard_overlap = max_chunk_jaccard_overlap
        self._index = LocalBM25Index.from_catalog(
            catalog,
            chunking_config=self._chunking_config,
            bm25_config=self._bm25_config,
        )

    @property
    def catalog(self) -> KnowledgeCatalog:
        return self._catalog

    @property
    def index(self) -> LocalBM25Index:
        return self._index

    def rebuild_index_if_changed(self, catalog: KnowledgeCatalog | None = None) -> bool:
        """Rebuild the in-memory BM25 index whenever the underlying catalog changed."""
        target_catalog = catalog or self._catalog
        if target_catalog is not self._catalog:
            self._catalog = target_catalog
        if self._index.needs_rebuild(self._catalog):
            self._index = LocalBM25Index.from_catalog(
                self._catalog,
                chunking_config=self._chunking_config,
                bm25_config=self._bm25_config,
            )
            return True
        return False

    def _is_chunk_eligible(
        self,
        chunk: DocumentChunk,
        filters: RetrievalFilters,
    ) -> tuple[bool, ApplicabilityStatus]:
        """Evaluate metadata-first eligibility (review policy, jurisdiction, category, dates)."""
        # 1. Review-status policy enforcement.
        if filters.policy == RetrievalPolicy.STRICT:
            if chunk.review_status != ReviewStatus.APPROVED:
                return False, ApplicabilityStatus.REJECTED
        else:
            # DEVELOPMENT_PREVIEW permits approved + pending_human_review only.
            if chunk.review_status not in (
                ReviewStatus.APPROVED,
                ReviewStatus.PENDING_HUMAN_REVIEW,
            ):
                return False, ApplicabilityStatus.REJECTED

        # 2. Strict jurisdiction filtering (never cross-leaks IN <-> US or relabels US as neutral).
        if filters.jurisdiction is None:
            allowed_jurisdictions = {Jurisdiction.JURISDICTION_NEUTRAL}
        elif filters.jurisdiction == Jurisdiction.JURISDICTION_NEUTRAL:
            allowed_jurisdictions = {Jurisdiction.JURISDICTION_NEUTRAL}
        else:
            allowed_jurisdictions = {filters.jurisdiction, Jurisdiction.JURISDICTION_NEUTRAL}

        if chunk.jurisdiction not in allowed_jurisdictions:
            return False, ApplicabilityStatus.REJECTED

        # 3. Optional category constraint.
        if filters.category is not None and chunk.category != filters.category:
            return False, ApplicabilityStatus.REJECTED

        # 4. Temporal, historical tax-year, and supersession evaluation using authoritative metadata.
        parent_doc = self._catalog.get_document(chunk.document_id)
        if parent_doc is None:
            return False, ApplicabilityStatus.REJECTED

        # When the caller explicitly filters for a specific tax or financial year (e.g.,
        # 'Tax Year 2025', 'Tax Year 2026', 'AY 2026-27'), exclude documents whose metadata
        # does not explicitly cover that year (including evergreen 'not_applicable' guides).
        if filters.requested_tax_or_financial_year is not None:
            if not parent_doc.metadata.matches_requested_tax_year(
                filters.requested_tax_or_financial_year
            ):
                return False, ApplicabilityStatus.REJECTED

        applicability = parent_doc.metadata.evaluate_applicability(
            as_of=filters.as_of_date,
            requested_tax_year=filters.requested_tax_or_financial_year,
        )

        # Always exclude superseded, rejected, expired (unless historical year explicitly matched),
        # and not-yet-effective regulatory documents.
        if applicability in (
            ApplicabilityStatus.CURRENT_EVERGREEN,
            ApplicabilityStatus.CURRENT_REGULATORY,
            ApplicabilityStatus.HISTORICAL_TAX_YEAR_MATCH,
            ApplicabilityStatus.TAX_YEAR_MATCH_UNKNOWN_EFFECTIVE_DATES,
        ):
            return True, applicability

        if (
            applicability == ApplicabilityStatus.UNKNOWN_EFFECTIVE_PERIOD
            and filters.allow_unknown_effective_dates
        ):
            return True, applicability

        return False, applicability

    def retrieve(
        self,
        query: str,
        *,
        filters: RetrievalFilters | None = None,
    ) -> RetrievalResult:
        """Retrieve relevant, metadata-eligible financial knowledge chunks without generating prose."""
        start_time = time.perf_counter()
        active_filters = filters or RetrievalFilters()
        cleaned_query = query.strip()

        def _elapsed_ms() -> float:
            return round((time.perf_counter() - start_time) * 1000.0, 3)

        # Guardrail 0: Refuse blank query cleanly.
        if not cleaned_query:
            return RetrievalResult(
                query=query,
                status=RetrievalStatus.RETRIEVAL_ERROR,
                policy_used=active_filters.policy,
                contains_unreviewed_preview_evidence=False,
                approved_for_production_use=False,
                applied_filters=active_filters,
                latency_ms=_elapsed_ms(),
                error_message="Retrieval query cannot be empty or whitespace.",
            )

        # Guardrail 1: Refuse retrieval on broken/tampered catalogs if catalog validation failed.
        if not self._catalog.validation_report.is_valid:
            return RetrievalResult(
                query=cleaned_query,
                status=RetrievalStatus.RETRIEVAL_ERROR,
                policy_used=active_filters.policy,
                contains_unreviewed_preview_evidence=False,
                approved_for_production_use=False,
                applied_filters=active_filters,
                latency_ms=_elapsed_ms(),
                error_message=(
                    "Knowledge catalog has blocking validation errors (checksum, schema, or "
                    "duplicate failures); resolve catalog integrity before retrieval."
                ),
            )

        # Guardrail 2: Live market prices / real-time rates cannot be answered from static local docs.
        if _is_live_market_data_query(cleaned_query):
            return RetrievalResult(
                query=cleaned_query,
                status=RetrievalStatus.INSUFFICIENT_EVIDENCE,
                policy_used=active_filters.policy,
                contains_unreviewed_preview_evidence=False,
                approved_for_production_use=False,
                applied_filters=active_filters,
                latency_ms=_elapsed_ms(),
                insufficient_evidence_reason=(
                    "The local curated knowledge base contains static official educational "
                    "documents only and does not provide live stock prices, real-time quotes, "
                    "or current market interest rates."
                ),
            )

        # Guardrail 3: Explicit unsupported jurisdiction code or non-catalog national regime.
        detected_unsupported = active_filters.unsupported_jurisdiction_code or (
            _detect_unsupported_jurisdiction_in_query(cleaned_query)
            if active_filters.jurisdiction is None
            else None
        )
        if detected_unsupported:
            return RetrievalResult(
                query=cleaned_query,
                status=RetrievalStatus.INSUFFICIENT_EVIDENCE,
                policy_used=active_filters.policy,
                contains_unreviewed_preview_evidence=False,
                approved_for_production_use=False,
                applied_filters=active_filters,
                latency_ms=_elapsed_ms(),
                insufficient_evidence_reason=(
                    f"Unsupported jurisdiction '{detected_unsupported}'. The current knowledge "
                    "base covers only verified India ('in'), United States ('us'), and "
                    "jurisdiction-neutral sources; refusing to substitute another country's rules."
                ),
            )

        # Guardrail 4: Clarification required on statutory tax queries missing jurisdiction or year.
        # Currency symbols ('$' or '₹') are NEVER used to infer jurisdiction or residency.
        # Phase 5.2 (FC-014): When a standalone caller omits `requested_tax_or_financial_year`
        # but the query text explicitly names a tax/assessment year (e.g. '2025' or 'AY 2026-27'),
        # bind that year into `active_filters` so historical-year applicability matching works
        # consistently in standalone retrieval as well as routed chat.
        query_explicit_year = _extract_explicit_year_from_query(cleaned_query)
        if _is_jurisdiction_specific_tax_query(cleaned_query):
            missing_fields: list[str] = []
            if active_filters.jurisdiction is None:
                missing_fields.append("jurisdiction")
            if (
                _is_year_sensitive_tax_rule_query(cleaned_query)
                and active_filters.requested_tax_or_financial_year is None
                and query_explicit_year is None
            ):
                missing_fields.append("tax_or_financial_year")

            if missing_fields:
                reason_parts: list[str] = []
                if "jurisdiction" in missing_fields:
                    reason_parts.append(
                        "tax jurisdiction (country/state/residency; currency symbols such as '$' or '₹' do not establish jurisdiction)"
                    )
                if "tax_or_financial_year" in missing_fields:
                    reason_parts.append(
                        "applicable tax year or Indian financial/assessment year"
                    )
                return RetrievalResult(
                    query=cleaned_query,
                    status=RetrievalStatus.CLARIFICATION_REQUIRED,
                    policy_used=active_filters.policy,
                    contains_unreviewed_preview_evidence=False,
                    approved_for_production_use=False,
                    applied_filters=active_filters,
                    latency_ms=_elapsed_ms(),
                    missing_information_fields=missing_fields,
                    clarification_reason=(
                        "Taxation rules vary by sovereign jurisdiction and tax year. Please specify: "
                        + " and ".join(reason_parts)
                        + "."
                    ),
                )

            if (
                active_filters.requested_tax_or_financial_year is None
                and query_explicit_year is not None
            ):
                active_filters = active_filters.model_copy(
                    update={"requested_tax_or_financial_year": query_explicit_year}
                )

        # Step 2: Metadata-first pre-filtering strictly BEFORE BM25 scoring.
        eligible_chunks: list[DocumentChunk] = []
        applicability_by_chunk_id: dict[str, ApplicabilityStatus] = {}
        eligible_doc_ids: set[str] = set()

        for chunk in self._index.chunks:
            is_eligible, applicability = self._is_chunk_eligible(chunk, active_filters)
            if is_eligible:
                eligible_chunks.append(chunk)
                applicability_by_chunk_id[chunk.chunk_id] = applicability
                eligible_doc_ids.add(chunk.document_id)

        if not eligible_chunks:
            reason = (
                "No human-approved documents matched the active filters under STRICT policy "
                "(pending_human_review documents are excluded by default)."
                if active_filters.policy == RetrievalPolicy.STRICT
                else (
                    "No eligible documents matched the active jurisdiction, category, "
                    "freshness, or tax-year filters."
                )
            )
            return RetrievalResult(
                query=cleaned_query,
                status=RetrievalStatus.INSUFFICIENT_EVIDENCE,
                policy_used=active_filters.policy,
                contains_unreviewed_preview_evidence=False,
                approved_for_production_use=False,
                applied_filters=active_filters,
                eligible_document_count=0,
                eligible_chunk_count=0,
                latency_ms=_elapsed_ms(),
                insufficient_evidence_reason=reason,
            )

        # Step 3: Tokenize query and execute BM25 ranking strictly on eligible chunk IDs.
        query_tokens = tokenize_for_bm25(cleaned_query)
        informative_query_terms = extract_informative_terms(query_tokens)
        if not informative_query_terms:
            return RetrievalResult(
                query=cleaned_query,
                status=RetrievalStatus.INSUFFICIENT_EVIDENCE,
                policy_used=active_filters.policy,
                contains_unreviewed_preview_evidence=False,
                approved_for_production_use=False,
                applied_filters=active_filters,
                eligible_document_count=len(eligible_doc_ids),
                eligible_chunk_count=len(eligible_chunks),
                latency_ms=_elapsed_ms(),
                insufficient_evidence_reason=(
                    "Query contained no informative financial or domain search terms."
                ),
            )

        ranked_candidates = self._index.score_eligible_chunks(
            query_tokens=query_tokens,
            eligible_chunk_ids=[c.chunk_id for c in eligible_chunks],
        )

        # Step 4: Relevance threshold, informative match check, overlap pruning, and token budget.
        selected_hits: list[RetrievedChunkHit] = []
        selected_citations: list[SourceCitation] = []
        selected_term_sets: list[set[str]] = []
        selected_checksums: set[str] = set()
        accumulated_tokens = 0
        governance_notices: list[str] = []

        for chunk, score, matched_terms in ranked_candidates:
            if len(selected_hits) >= active_filters.top_k:
                break

            # Require minimum BM25 score and informative query-term coverage.
            # On longer multi-term queries (>= 4 informative terms), require at least 2 distinct
            # informative term matches and >= min_informative_term_coverage (classic IR
            # minimum_should_match) so a single accidental word overlap ('time', 'rate') cannot
            # force unrelated financial chunks into results.
            informative_matched = [t for t in matched_terms if t in informative_query_terms]
            if not informative_matched or score < active_filters.min_bm25_score:
                continue
            if len(informative_query_terms) >= 4:
                term_coverage = len(informative_matched) / len(informative_query_terms)
                if (
                    len(informative_matched) < 2
                    or term_coverage < active_filters.min_informative_term_coverage
                ):
                    continue

            # Optional relative-score cutoff for secondary chunks (rank >= 2) relative to rank-1 score.
            if (
                active_filters.min_relative_score_ratio is not None
                and selected_hits
                and score < (selected_hits[0].bm25_score * active_filters.min_relative_score_ratio)
            ):
                continue

            # Deduplicate exact or highly overlapping chunks.
            if chunk.chunk_checksum_sha256 in selected_checksums:
                continue
            cand_terms = self._index.get_informative_terms(chunk.chunk_id)
            if any(
                compute_token_jaccard(cand_terms, existing_terms)
                >= self._max_chunk_jaccard_overlap
                for existing_terms in selected_term_sets
            ):
                continue

            # Enforce estimated context token budget (`max_context_tokens`, default 650).
            if accumulated_tokens + chunk.estimated_tokens > active_filters.max_context_tokens:
                continue

            applicability = applicability_by_chunk_id[chunk.chunk_id]
            is_historical = applicability == ApplicabilityStatus.HISTORICAL_TAX_YEAR_MATCH
            is_preview_unreviewed = chunk.review_status != ReviewStatus.APPROVED
            freshness_warning = _build_freshness_warning(
                chunk, applicability, active_filters.as_of_date
            )

            citation = SourceCitation(
                chunk_id=chunk.chunk_id,
                document_id=chunk.document_id,
                document_title=chunk.document_title,
                document_version=chunk.document_version,
                publisher=chunk.publisher,
                canonical_source_url=chunk.source_url,
                heading=chunk.heading,
                section_path=list(chunk.section_path),
                source_location=chunk.source_location,
                jurisdiction=chunk.jurisdiction,
                applicable_tax_or_financial_year=chunk.applicable_tax_or_financial_year,
                publication_date=chunk.publication_date,
                last_updated_date=chunk.last_updated_date,
                retrieval_date=chunk.retrieval_date,
                effective_from=chunk.effective_from,
                effective_until=chunk.effective_until,
                review_status=chunk.review_status,
                applicability_status=applicability,
                is_historical=is_historical,
                is_preview_unreviewed=is_preview_unreviewed,
                freshness_warning=freshness_warning,
            )

            selected_hits.append(
                RetrievedChunkHit(
                    rank=len(selected_hits) + 1,
                    bm25_score=round(score, 4),
                    matched_terms=informative_matched,
                    applicability_status=applicability,
                    is_historical=is_historical,
                    is_preview_unreviewed=is_preview_unreviewed,
                    freshness_warning=freshness_warning,
                    chunk=chunk,
                    citation=citation,
                )
            )
            selected_citations.append(citation)
            selected_term_sets.append(cand_terms)
            selected_checksums.add(chunk.chunk_checksum_sha256)
            accumulated_tokens += chunk.estimated_tokens

        if not selected_hits:
            return RetrievalResult(
                query=cleaned_query,
                status=RetrievalStatus.INSUFFICIENT_EVIDENCE,
                policy_used=active_filters.policy,
                contains_unreviewed_preview_evidence=False,
                approved_for_production_use=False,
                applied_filters=active_filters,
                eligible_document_count=len(eligible_doc_ids),
                eligible_chunk_count=len(eligible_chunks),
                latency_ms=_elapsed_ms(),
                insufficient_evidence_reason=(
                    "No eligible knowledge chunks met the minimum lexical relevance threshold "
                    f"(min_bm25_score={active_filters.min_bm25_score}) and context token budget "
                    f"(max_context_tokens={active_filters.max_context_tokens})."
                ),
            )

        contains_preview = any(hit.is_preview_unreviewed for hit in selected_hits)
        contains_historical = any(hit.is_historical for hit in selected_hits)

        if contains_preview:
            governance_notices.append(
                "DEVELOPMENT_PREVIEW_ONLY: One or more retrieved chunks are in 'pending_human_review' "
                "status and are NOT approved for production answers."
            )
        if contains_historical:
            governance_notices.append(
                "HISTORICAL_REFERENCE: One or more retrieved chunks match an explicitly requested "
                "historical tax year and must NOT be presented as current regulation."
            )

        approved_for_prod = (
            active_filters.policy == RetrievalPolicy.STRICT and not contains_preview
        )

        return RetrievalResult(
            query=cleaned_query,
            status=RetrievalStatus.EVIDENCE_FOUND,
            policy_used=active_filters.policy,
            contains_unreviewed_preview_evidence=contains_preview,
            approved_for_production_use=approved_for_prod,
            applied_filters=active_filters,
            hits=selected_hits,
            citations=selected_citations,
            estimated_context_tokens=accumulated_tokens,
            eligible_document_count=len(eligible_doc_ids),
            eligible_chunk_count=len(eligible_chunks),
            latency_ms=_elapsed_ms(),
            governance_notices=governance_notices,
        )
