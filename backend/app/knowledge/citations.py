"""Deterministic citation extraction, validation, and evidence-only fallback formatting.

Security & Integrity Principles (Phase 4.3):
- Source IDs (`S1`, `S2`, ...) are assigned exclusively in backend code and mapped to
  actual retrieved `EvidenceSourceRecord` metadata.
- Source URLs are resolved strictly from validated backend metadata, never trusted from
  model-generated text.
- Unknown, fabricated, or malformed source IDs (e.g., `[S99]`, `[S0]`, `[Source 2]`),
  invented raw URLs not matching retrieved canonical URLs, or complete omission of
  citations fail validation explicitly rather than being silently stripped.
- Never labels an answer factually verified merely because `[S#]` syntax is valid.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
from datetime import date
import re

from app.knowledge.grounding_models import (
    CitationValidationReport,
    CitationValidationStatus,
    EvidenceSourceRecord,
    ValidatedCitation,
)

# Matches bracketed expressions so we can distinguish genuine citation attempts
# (`[S1]`, `[S1, S2]`, `[S0]`, `[S99]`, `[S-1]`, `[S]`, `[Source 1]`, `[S1a]`, `[1]`)
# from legitimate non-citation financial terms (`[ITR1]`, `[FY2026]`, `[U.S. investors]`, `[S&P 500]`).
_BRACKET_CANDIDATE_PATTERN = re.compile(r"\[([^\[\]\n]{1,64})\]")

# Extracts the alphabetic prefix from a backend-assigned source ID (e.g. "S1" -> "S").
_SOURCE_ID_PREFIX_PATTERN = re.compile(r"^([A-Z]{1,4})[1-9]\d*$")

# Detects raw HTTP/HTTPS URLs emitted inside model prose to prevent hallucinated URL links.
_RAW_URL_PATTERN = re.compile(r"https?://[^\s)\]>\"']+", re.IGNORECASE)


def _build_citation_patterns_for_sources(
    retrieved_sources: Sequence[EvidenceSourceRecord],
) -> tuple[re.Pattern[str], re.Pattern[str]]:
    """Build exact active-prefix source-ID and malformed-citation detectors (Phase 5.2, FC-008).

    Derives the exact backend-assigned source prefix(es) (default `'S'`) from `retrieved_sources`
    so legitimate bracketed financial terms like `[ITR1]`, `[FY2026]`, `[U.S. investors]`, and
    `[S&P 500]` are NEVER falsely rejected, while fabricated/malformed citations (`[S99]`,
    `[S0]`, `[S-1]`, `[S]`, `[S1a]`, `[S 1]`, `[Source 1]`, `[Src 2]`, `[1]`) ARE strictly caught.
    """
    prefixes: set[str] = set()
    for rec in retrieved_sources:
        match = _SOURCE_ID_PREFIX_PATTERN.match(rec.source_id)
        if match:
            prefixes.add(match.group(1))
    if not prefixes:
        prefixes.add("S")

    prefix_alt = "|".join(re.escape(p) for p in sorted(prefixes, key=len, reverse=True))
    valid_id_pat = re.compile(rf"^(?:{prefix_alt})[1-9]\d*$")
    malformed_intent_pat = re.compile(
        rf"^(?:"
        rf"(?:source|src|ref|citation|cite)\s*[#:-]?\s*\d*[a-z]*|"
        rf"(?:{prefix_alt})\s*[-#:]\s*-?\d+[a-z]*|"
        rf"(?:{prefix_alt})\s+\d+[a-z]*|"
        rf"(?:{prefix_alt})0\d*[a-z]*|"
        rf"(?:{prefix_alt})[1-9]\d*[a-z]+|"
        rf"(?:{prefix_alt})|"
        rf"\d+"
        rf")$",
        re.IGNORECASE,
    )
    return valid_id_pat, malformed_intent_pat


def _normalize_url_for_comparison(url: str) -> str:
    """Normalize trailing punctuation and slash differences when checking raw URLs."""
    return url.strip().rstrip(".,;:!?/").lower()


def _format_date_label(value: date | str) -> str:
    return value.isoformat() if isinstance(value, date) else str(value)


def validate_answer_citations(
    *,
    answer_text: str,
    retrieved_sources: Sequence[EvidenceSourceRecord],
    require_at_least_one_citation: bool = True,
) -> CitationValidationReport:
    """Parse and strictly verify inline `[S#]` citations against backend retrieved sources."""
    source_by_id: dict[str, EvidenceSourceRecord] = {
        rec.source_id: rec for rec in retrieved_sources
    }
    retrieved_ids: list[str] = [rec.source_id for rec in retrieved_sources]
    allowed_urls_normalized: set[str] = {
        _normalize_url_for_comparison(rec.canonical_source_url) for rec in retrieved_sources
    }

    valid_citation_counts: Counter[str] = Counter()
    cited_order: list[str] = []
    invalid_or_fabricated: list[str] = []
    malformed_tokens: list[str] = []
    unverified_urls: list[str] = []
    issues: list[str] = []

    valid_id_pattern, malformed_intent_pattern = _build_citation_patterns_for_sources(
        retrieved_sources
    )

    for match in _BRACKET_CANDIDATE_PATTERN.finditer(answer_text):
        raw_bracket = match.group(0)
        inner_text = match.group(1).strip()
        if not inner_text:
            continue

        # Split compound bracket citations such as `[S1, S2]` or `[S1; S2]`.
        parts = [part.strip() for part in re.split(r"[,;]+", inner_text) if part.strip()]
        if not parts:
            continue

        # Only treat this bracket as a citation attempt if a part matches the active
        # backend citation syntax or an unmistakable citation-shaped malformed token
        # (so `[ITR1]`, `[FY2026]`, `[U.S. investors]`, `[S&P 500]` pass cleanly).
        looks_like_citation = any(
            valid_id_pattern.match(part) or malformed_intent_pattern.match(part)
            for part in parts
        )
        if not looks_like_citation:
            continue

        for part in parts:
            if valid_id_pattern.match(part):
                if part in source_by_id:
                    valid_citation_counts[part] += 1
                    if part not in cited_order:
                        cited_order.append(part)
                else:
                    if part not in invalid_or_fabricated:
                        invalid_or_fabricated.append(part)
                    issues.append(
                        f"Fabricated or unknown source identifier '[{part}]' (allowed: {retrieved_ids})."
                    )
            else:
                if raw_bracket not in malformed_tokens:
                    malformed_tokens.append(raw_bracket)
                issues.append(
                    f"Malformed citation marker '{raw_bracket}'; expected backend IDs such as [S1]."
                )

    # Reject hallucinated raw URLs that do not match any retrieved canonical_source_url.
    for url_match in _RAW_URL_PATTERN.finditer(answer_text):
        raw_url = url_match.group(0).rstrip(".,;:!?")
        if _normalize_url_for_comparison(raw_url) not in allowed_urls_normalized:
            if raw_url not in unverified_urls:
                unverified_urls.append(raw_url)
            issues.append(
                f"Answer included an unverified raw URL '{raw_url}' not present in retrieved metadata."
            )

    # Resolve validated citations strictly from backend metadata in appearance order.
    validated_citations: list[ValidatedCitation] = []
    for sid in cited_order:
        rec = source_by_id[sid]
        validated_citations.append(
            ValidatedCitation(
                source_id=rec.source_id,
                citation_count_in_answer=valid_citation_counts[sid],
                document_id=rec.document_id,
                document_title=rec.document_title,
                document_version=rec.document_version,
                chunk_id=rec.chunk_id,
                publisher=rec.publisher,
                canonical_source_url=rec.canonical_source_url,
                heading=rec.heading,
                section_path=list(rec.section_path),
                start_line=rec.start_line,
                end_line=rec.end_line,
                source_location=rec.source_location,
                jurisdiction=rec.jurisdiction,
                applicable_tax_or_financial_year=rec.applicable_tax_or_financial_year,
                publication_date=rec.publication_date,
                last_updated_date=rec.last_updated_date,
                retrieval_date=rec.retrieval_date,
                effective_from=rec.effective_from,
                effective_until=rec.effective_until,
                review_status=rec.review_status,
                applicability_status=rec.applicability_status,
                is_historical=rec.is_historical,
                is_preview_unreviewed=rec.is_preview_unreviewed,
                freshness_warning=rec.freshness_warning,
            )
        )

    uncited_ids = [sid for sid in retrieved_ids if sid not in valid_citation_counts]

    if invalid_or_fabricated or malformed_tokens or unverified_urls:
        return CitationValidationReport(
            status=CitationValidationStatus.INVALID_OR_FABRICATED_CITATIONS,
            is_valid=False,
            retrieved_source_ids=retrieved_ids,
            cited_source_ids=cited_order,
            uncited_retrieved_source_ids=uncited_ids,
            invalid_or_fabricated_ids=invalid_or_fabricated,
            malformed_citation_tokens=malformed_tokens,
            unverified_raw_urls=unverified_urls,
            validated_citations=validated_citations,
            validation_issues=issues,
        )

    if require_at_least_one_citation and retrieved_ids and not cited_order:
        return CitationValidationReport(
            status=CitationValidationStatus.MISSING_CITATIONS,
            is_valid=False,
            retrieved_source_ids=retrieved_ids,
            cited_source_ids=[],
            uncited_retrieved_source_ids=retrieved_ids,
            validation_issues=[
                "Model answer omitted required inline source citations (e.g., [S1]) despite "
                "being supplied with retrieved financial evidence."
            ],
        )

    return CitationValidationReport(
        status=CitationValidationStatus.VALID,
        is_valid=True,
        retrieved_source_ids=retrieved_ids,
        cited_source_ids=cited_order,
        uncited_retrieved_source_ids=uncited_ids,
        validated_citations=validated_citations,
        validation_issues=[],
    )


def build_evidence_only_fallback_text(
    *,
    reason: str,
    retrieved_sources: Sequence[EvidenceSourceRecord],
    contains_preview_evidence: bool,
) -> str:
    """Build a safe, deterministic evidence-only summary when generation or citation validation fails.

    Never emits unverified AI prose; surfaces exact retrieved excerpts, source IDs,
    jurisdiction, applicable dates, review status, and canonical URLs directly from
    validated backend metadata.
    """
    lines: list[str] = [
        "Evidence-Only Fallback (No AI-Synthesized Answer Shown):",
        f"Reason: {reason}",
    ]

    if contains_preview_evidence:
        lines.append(
            "Governance Notice: One or more retrieved excerpts below are in "
            "'pending_human_review' development-preview status and are NOT approved for "
            "production financial guidance."
        )

    lines.append("")
    lines.append("Retrieved Reference Evidence:")

    for rec in retrieved_sources:
        excerpt = rec.evidence_text.strip()
        if len(excerpt) > 360:
            excerpt = excerpt[:357].rstrip() + "..."
        lines.append(
            f"- [{rec.source_id}] {rec.document_title} (v{rec.document_version}) — {rec.publisher}"
        )
        lines.append(
            f"  Section: {rec.source_location} | Jurisdiction: {rec.jurisdiction.value} | "
            f"Tax/FY Year: {rec.applicable_tax_or_financial_year} | "
            f"Review Status: {rec.review_status.value}"
        )
        lines.append(
            f"  Dates: pub={_format_date_label(rec.publication_date)}, "
            f"updated={_format_date_label(rec.last_updated_date)}, "
            f"effective={_format_date_label(rec.effective_from)} to {_format_date_label(rec.effective_until)}"
        )
        if rec.freshness_warning:
            lines.append(f"  Temporal Warning: {rec.freshness_warning}")
        lines.append(f"  Source URL: {rec.canonical_source_url}")
        lines.append(f"  Excerpt: {excerpt}")

    return "\n".join(lines)
