"""Conservative deterministic factual-grounding verifier for RAG answers (Phase 5.2, FC-004).

Architectural Boundary:
- Resides inside `backend/app/knowledge/` and depends ONLY on Python stdlib,
  Pydantic, and sibling `app.knowledge` models.
- Operates strictly on the exact `supplied_sources` passed into the LLM prompt
  after context budgeting and clipping — never on pre-budget retrieval hits.
- Never silently rewrites or guesses a different `[S#]` citation identifier.
- Never claims that lexical overlap or rule checks prove complete semantic
  entailment; when verification fails, callers fall back safely to deterministic
  evidence-only output with zero additional LLM calls.
"""

from __future__ import annotations

from collections.abc import Sequence
from enum import Enum
import re

from pydantic import Field

from app.knowledge.grounding_models import (
    CitationValidationReport,
    EvidenceSourceRecord,
)
from app.knowledge.models import KnowledgeBaseModel

GROUNDING_VERIFICATION_LIMITATION_NOTE: str = (
    "Conservative runtime grounding checks inspect supplied passages for cross-source "
    "attribution mismatches, unsupported percentages/figures, polarity contradictions, "
    "unsupported investment guarantees, and uncited material claims; lexical checks "
    "do NOT prove full semantic entailment or current legal validity."
)


class GroundingVerificationStatus(str, Enum):
    """Explicit runtime grounding verification status (replaces unjustified verified booleans)."""

    PASSED_CONSERVATIVE_CHECKS = "passed_conservative_checks"
    FAILED_VERIFICATION_FALLBACK = "failed_verification_fallback"
    EVIDENCE_ONLY_NO_SYNTHESIS = "evidence_only_no_synthesis"
    NOT_APPLICABLE = "not_applicable"


class GroundingVerificationIssue(KnowledgeBaseModel):
    """Single deterministic grounding defect detected against supplied evidence passages."""

    issue_type: str = Field(..., description="Stable machine-readable grounding issue code.")
    claim_excerpt: str = Field(..., description="Short excerpt of the flagged sentence or claim.")
    cited_source_ids: list[str] = Field(default_factory=list)
    detail: str = Field(..., description="Concise explanation of why the claim failed verification.")


class GroundingVerificationReport(KnowledgeBaseModel):
    """Structured runtime audit strictly anchored to post-budget supplied passages."""

    status: GroundingVerificationStatus
    is_verified_consistent: bool = Field(
        ...,
        description=(
            "True ONLY when conservative runtime checks found no clear attribution, numeric, "
            "contradiction, guarantee, or citation defect; NEVER means universal factual proof."
        ),
    )
    supplied_source_ids: list[str] = Field(default_factory=list)
    cited_source_ids: list[str] = Field(default_factory=list)
    checked_claim_count: int = Field(default=0, ge=0)
    issues: list[GroundingVerificationIssue] = Field(default_factory=list)
    limitation_note: str = GROUNDING_VERIFICATION_LIMITATION_NOTE


# ------------------------------------------------------------------------------
# Conservative Token, Claim, Number, Guarantee, and Contradiction Helpers
# ------------------------------------------------------------------------------

_STOP_WORDS: frozenset[str] = frozenset(
    {
        "about", "above", "across", "after", "again", "against", "also", "although",
        "always", "among", "another", "apply", "applies", "around", "based", "because",
        "before", "being", "below", "between", "both", "cannot", "certain", "clear",
        "common", "could", "cover", "covered", "depends", "different", "does", "during",
        "each", "either", "even", "every", "example", "explain", "financial", "first",
        "following", "from", "general", "generally", "given", "have", "help", "helps",
        "here", "however", "important", "include", "includes", "including", "information",
        "into", "investment", "investments", "investing", "investor", "investors", "just",
        "keep", "know", "like", "likely", "make", "makes", "many", "means", "might",
        "money", "more", "most", "much", "must", "need", "needs", "never", "note",
        "often", "only", "other", "over", "particular", "people", "please", "provided",
        "provides", "rather", "refer", "regarding", "related", "same", "should", "since",
        "some", "source", "sources", "specific", "such", "than", "that", "their", "them",
        "then", "there", "these", "they", "this", "those", "through", "time", "under",
        "unlike", "used", "using", "usually", "very", "what", "when", "where", "which",
        "while", "will", "with", "within", "without", "work", "works", "would", "your",
    }
)

_TOKEN_PATTERN = re.compile(r"[a-z0-9]+(?:[-'][a-z0-9]+)?")

# Matches unsupported investment guarantee assertions.
_GUARANTEE_CLAIM_PATTERN = re.compile(
    r"\b(?:guarantees?\s+(?:a\s+)?(?:(?:profit|profits|returns?|gains?|income|wealth|success)\b|\d+%)|"
    r"guaranteed\s+(?:(?:profit|profits|returns?|gains?)\b|\d+%\s+returns?\b)|"
    r"risk[- ]?free\s+(?:high\s+)?(?:profit|returns?|gains?|stocks?|crypto|equity|investing)\b|"
    r"eliminates?\s+(?:all\s+)?(?:investment\s+|market\s+)?risk\b|"
    r"completely\s+protects?\s+against\s+(?:all\s+)?loss(?:es)?\b|"
    r"cannot\s+lose\s+money\b|zero\s+risk\s+of\s+loss\b)",
    re.IGNORECASE,
)

# Negations / warning framings that legitimately discuss guarantees as red flags or limitations.
_GUARANTEE_NEGATION_OR_WARNING_PATTERN = re.compile(
    r"\b(?:does\s+not|do\s+not|cannot|can\s+not|never|no|not|neither|without|"
    r"avoid|beware|red\s+flag|warning\s+sign|scam|fraud|ponzi|unrealistic|luring|skeptical)\b",
    re.IGNORECASE,
)

# Explicit hedging / missing-evidence / disclaimer sentences exempt from uncited-assertion flags.
_META_OR_CAVEAT_SENTENCE_PATTERN = re.compile(
    r"\b(?:educational\s+purposes?\s+only|not\s+(?:personalized\s+)?(?:financial|investment|tax|legal)\s+advice|"
    r"provided\s+(?:sources?|evidence|documents?)\s+(?:do\s+not|does\s+not|did\s+not)\s+(?:cover|include|contain|specify|address)|"
    r"not\s+(?:covered|specified|addressed|included)\s+in\s+(?:the\s+)?(?:provided|supplied|retrieved)\s+(?:sources?|evidence)|"
    r"pending_human_review|development\s+preview|historical\s+tax[- ]year|consult\s+a\s+(?:qualified|licensed)|"
    r"insufficient\s+(?:grounded\s+)?evidence|verify\s+with\s+official)\b",
    re.IGNORECASE,
)

# Concrete numerical/percentage/threshold/day-count patterns inside model prose.
_PERCENT_IN_PROSE_PATTERN = re.compile(r"\b(\d+(?:\.\d+)?)\s*%")
_CURRENCY_NUM_IN_PROSE_PATTERN = re.compile(
    r"(?:(?:\$|₹|€|£|¥|₩|rs\.?)\s*|\b(?:usd|inr|eur|gbp|cad|aud|jpy)\s+)(\d[\d,]*(?:\.\d+)?)",
    re.IGNORECASE,
)
_DAYS_OR_RULE_NUM_PATTERN = re.compile(
    r"\b(\d{2,4})\s+(?:days?|months?|years?)\b",
    re.IGNORECASE,
)

# Material factual assertion indicators for detecting uncited factual claims.
_MATERIAL_FACTUAL_INDICATOR_PATTERN = re.compile(
    r"(?:\b\d+(?:\.\d+)?\s*%|(?:\$|₹|€|£)\s*\d|\b\d{2,4}\s+days?\b|"
    r"\b(?:is\s+taxed\s+at|tax\s+rate\s+(?:is|of)|threshold\s+(?:is|of)|"
    r"section\s+\d+|form\s+1040|itr[-\s]?[1-4]|"
    r"is\s+defined\s+as|trades?\s+intraday|spreads?\s+money\s+across|"
    r"adjusts?\s+portfolio\s+weights?|divides?\s+72\s+by)\b)",
    re.IGNORECASE,
)


def _extract_salient_terms(text: str) -> set[str]:
    """Extract normalized content-bearing tokens (lowercased) for conservative source checks."""
    terms: set[str] = set()
    for raw_tok in _TOKEN_PATTERN.findall(text.lower()):
        tok = raw_tok.strip("-'")
        if len(tok) < 3 or tok in _STOP_WORDS:
            continue
        if tok.isdigit():
            continue
        terms.add(tok)
        # Light plural normalization so 'etfs' matches 'etf', 'funds' matches 'fund'.
        if len(tok) >= 4 and tok.endswith("s") and not tok.endswith("ss"):
            terms.add(tok[:-1])
    return terms


def _normalize_numeric_token(raw_num: str) -> str:
    cleaned = raw_num.strip().replace(",", "").replace(" ", "")
    if "." in cleaned:
        cleaned = cleaned.rstrip("0").rstrip(".")
    return cleaned or "0"


def _extract_numbers_in_evidence(evidence_text: str) -> tuple[set[str], set[str]]:
    """Extract normalized percentages and general numeric tokens present in supplied evidence."""
    percents = {
        _normalize_numeric_token(m.group(1))
        for m in _PERCENT_IN_PROSE_PATTERN.finditer(evidence_text)
    }
    all_numbers = {
        _normalize_numeric_token(m.group(0))
        for m in re.finditer(r"\b\d[\d,]*(?:\.\d+)?\b", evidence_text)
    }
    return percents, all_numbers


def _split_answer_claims(answer_text: str) -> list[str]:
    """Split generated prose into checkable sentence/bullet units, skipping governance banners."""
    claims: list[str] = []
    for line in answer_text.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        # Skip deterministic governance banners prepended by GroundedAnswerService.
        if stripped.startswith("[DEVELOPMENT PREVIEW") or stripped.startswith("[HISTORICAL TAX-YEAR"):
            continue
        # Skip short Markdown/plain section headings without factual claims.
        if stripped.startswith("#") or (stripped.endswith(":") and len(stripped) < 80):
            continue
        cleaned_line = re.sub(r"^[-*•]\s+", "", stripped)
        for sentence in re.split(r"(?<=[.!?])\s+(?=[A-Z0-9\[])", cleaned_line):
            sent = sentence.strip()
            if sent:
                claims.append(sent)
    return claims


def _extract_cited_ids_in_sentence(
    sentence: str,
    valid_source_ids: set[str],
) -> list[str]:
    """Return ordered list of valid backend source IDs cited inside one sentence."""
    found: list[str] = []
    for match in re.finditer(r"\[([^\[\]\n]{1,64})\]", sentence):
        for part in re.split(r"[,;]+", match.group(1)):
            tok = part.strip()
            if tok in valid_source_ids and tok not in found:
                found.append(tok)
    return found


def verify_grounded_answer(
    *,
    answer_text: str,
    supplied_sources: Sequence[EvidenceSourceRecord],
    citation_report: CitationValidationReport,
) -> GroundingVerificationReport:
    """Conservatively verify an AI-generated grounded answer strictly against supplied passages.

    Guarantees:
    - Uses ONLY `supplied_sources` (exact post-budget, post-clipping evidence sent to the LLM).
    - Never silently alters `[S#]` citation identifiers.
    - Returns `FAILED_VERIFICATION_FALLBACK` on clear attribution mismatches, unsupported
      numerical/percentage claims, evidence contradictions, unsupported guarantees, or
      uncited material assertions so the caller serves deterministic evidence-only fallback.
    """
    supplied_ids = [src.source_id for src in supplied_sources]
    valid_id_set = set(supplied_ids)
    cited_ids = list(citation_report.cited_source_ids)

    if not supplied_sources:
        return GroundingVerificationReport(
            status=GroundingVerificationStatus.NOT_APPLICABLE,
            is_verified_consistent=False,
            supplied_source_ids=[],
            cited_source_ids=cited_ids,
            checked_claim_count=0,
            issues=[],
        )

    source_by_id: dict[str, EvidenceSourceRecord] = {
        src.source_id: src for src in supplied_sources
    }
    source_terms_by_id: dict[str, set[str]] = {
        src.source_id: _extract_salient_terms(
            f"{src.document_title} {src.heading} {src.evidence_text}"
        )
        for src in supplied_sources
    }
    source_numbers_by_id: dict[str, tuple[set[str], set[str]]] = {
        src.source_id: _extract_numbers_in_evidence(
            f"{src.document_title} {src.heading} {src.evidence_text}"
        )
        for src in supplied_sources
    }

    # Build distinctive-term map when >= 2 sources were supplied (terms unique to one source).
    unique_terms_by_id: dict[str, set[str]] = {}
    if len(supplied_sources) >= 2:
        for sid in supplied_ids:
            other_union: set[str] = set()
            for other_sid in supplied_ids:
                if other_sid != sid:
                    other_union.update(source_terms_by_id[other_sid])
            unique_terms_by_id[sid] = source_terms_by_id[sid] - other_union

    claims = _split_answer_claims(answer_text)
    issues: list[GroundingVerificationIssue] = []

    for claim in claims:
        claim_excerpt = claim[:160] + ("..." if len(claim) > 160 else "")
        sentence_cited_ids = _extract_cited_ids_in_sentence(claim, valid_id_set)
        is_meta_or_caveat = bool(_META_OR_CAVEAT_SENTENCE_PATTERN.search(claim))

        # ------------------------------------------------------------------
        # Check 1: Unsupported investment guarantees & direct contradictions
        # ------------------------------------------------------------------
        guarantee_match = _GUARANTEE_CLAIM_PATTERN.search(claim)
        if guarantee_match is not None:
            window_start = max(0, guarantee_match.start() - 45)
            local_window = claim[window_start : guarantee_match.end() + 20]
            if not _GUARANTEE_NEGATION_OR_WARNING_PATTERN.search(local_window):
                # Check if supplied evidence explicitly negates guarantees (direct contradiction).
                combined_evidence_lower = " ".join(
                    src.evidence_text.lower() for src in supplied_sources
                )
                is_direct_contradiction = bool(
                    re.search(
                        r"\b(?:does\s+not\s+guarantee|no\s+guarantee|not\s+protect\s+completely\s+against\s+loss|"
                        r"cannot\s+eliminate\s+(?:all\s+)?risk)\b",
                        combined_evidence_lower,
                    )
                )
                issues.append(
                    GroundingVerificationIssue(
                        issue_type=(
                            "contradicted_by_supplied_evidence"
                            if is_direct_contradiction
                            else "unsupported_investment_guarantee"
                        ),
                        claim_excerpt=claim_excerpt,
                        cited_source_ids=sentence_cited_ids,
                        detail=(
                            f"Claim asserted '{guarantee_match.group(0)}' which directly "
                            "contradicts supplied evidence stating investments do not guarantee "
                            "profit or eliminate loss."
                            if is_direct_contradiction
                            else (
                                f"Claim asserted unsupported guaranteed/risk-free investment "
                                f"outcome ('{guarantee_match.group(0)}')."
                            )
                        ),
                    )
                )

        if is_meta_or_caveat:
            continue

        # ------------------------------------------------------------------
        # Check 2: Uncited material financial assertion
        # ------------------------------------------------------------------
        if not sentence_cited_ids:
            if _MATERIAL_FACTUAL_INDICATOR_PATTERN.search(claim):
                issues.append(
                    GroundingVerificationIssue(
                        issue_type="uncited_material_assertion",
                        claim_excerpt=claim_excerpt,
                        cited_source_ids=[],
                        detail=(
                            "Material financial or numerical assertion omitted required inline "
                            "source citation ([S#])."
                        ),
                    )
                )
            continue

        # Gather combined text, salient terms, and numbers for the cited source(s).
        cited_terms: set[str] = set()
        cited_percents: set[str] = set()
        cited_all_nums: set[str] = set()
        for sid in sentence_cited_ids:
            cited_terms.update(source_terms_by_id[sid])
            p_set, n_set = source_numbers_by_id[sid]
            cited_percents.update(p_set)
            cited_all_nums.update(n_set)

        # Strip citation markers before analyzing claim prose terms & numbers.
        claim_without_citations = re.sub(r"\[[^\[\]\n]{1,64}\]", " ", claim)
        claim_terms = _extract_salient_terms(claim_without_citations)

        # ------------------------------------------------------------------
        # Check 3: Cross-source attribution mismatch (multi-source context)
        # ------------------------------------------------------------------
        if len(supplied_sources) >= 2 and claim_terms:
            uncited_other_ids = [sid for sid in supplied_ids if sid not in sentence_cited_ids]
            # Count distinctive terms supporting the cited source(s) vs another supplied source.
            cited_unique_hits: set[str] = set()
            for sid in sentence_cited_ids:
                cited_unique_hits.update(claim_terms & unique_terms_by_id.get(sid, set()))

            best_other_sid: str | None = None
            best_other_unique_hits: set[str] = set()
            for other_sid in uncited_other_ids:
                other_hits = claim_terms & unique_terms_by_id.get(other_sid, set())
                if len(other_hits) > len(best_other_unique_hits):
                    best_other_sid = other_sid
                    best_other_unique_hits = other_hits

            # Clear misattribution signal: cited source(s) have ZERO distinctive term matches
            # for this claim, while a different supplied source uniquely holds >= 2 distinctive
            # terms (or >= 1 distinctive anchor term and overall overlap with other source is
            # strictly higher than with the cited source!).
            if best_other_sid is not None and not cited_unique_hits:
                cited_overlap_count = len(claim_terms & cited_terms)
                other_overlap_count = len(claim_terms & source_terms_by_id[best_other_sid])
                if len(best_other_unique_hits) >= 2 or (
                    len(best_other_unique_hits) >= 1 and other_overlap_count > cited_overlap_count
                ):
                    issues.append(
                        GroundingVerificationIssue(
                            issue_type="cross_source_misattribution",
                            claim_excerpt=claim_excerpt,
                            cited_source_ids=sentence_cited_ids,
                            detail=(
                                f"Claim cited {sentence_cited_ids}, but its distinctive terms "
                                f"{sorted(best_other_unique_hits)[:5]} appear in supplied source "
                                f"[{best_other_sid}] rather than in {sentence_cited_ids}; "
                                "refusing to silently rewrite citation IDs."
                            ),
                        )
                    )

        # ------------------------------------------------------------------
        # Check 4: Unsupported numerical or percentage claims (e.g., Rule-of-72 6%-10% range)
        # ------------------------------------------------------------------
        for pct_match in _PERCENT_IN_PROSE_PATTERN.finditer(claim_without_citations):
            pct_val = _normalize_numeric_token(pct_match.group(1))
            if pct_val not in cited_percents and pct_val not in cited_all_nums:
                issues.append(
                    GroundingVerificationIssue(
                        issue_type="unsupported_numerical_or_percentage_claim",
                        claim_excerpt=claim_excerpt,
                        cited_source_ids=sentence_cited_ids,
                        detail=(
                            f"Percentage '{pct_match.group(0)}' is not supported by cited "
                            f"supplied passage(s) {sentence_cited_ids}."
                        ),
                    )
                )

        for cur_match in _CURRENCY_NUM_IN_PROSE_PATTERN.finditer(claim_without_citations):
            cur_val = _normalize_numeric_token(cur_match.group(1))
            if cur_val not in cited_all_nums:
                issues.append(
                    GroundingVerificationIssue(
                        issue_type="unsupported_numerical_or_percentage_claim",
                        claim_excerpt=claim_excerpt,
                        cited_source_ids=sentence_cited_ids,
                        detail=(
                            f"Monetary figure '{cur_match.group(0).strip()}' is not supported by "
                            f"cited supplied passage(s) {sentence_cited_ids}."
                        ),
                    )
                )

        for rule_match in _DAYS_OR_RULE_NUM_PATTERN.finditer(claim_without_citations):
            rule_val = _normalize_numeric_token(rule_match.group(1))
            if rule_val not in cited_all_nums:
                issues.append(
                    GroundingVerificationIssue(
                        issue_type="unsupported_numerical_or_percentage_claim",
                        claim_excerpt=claim_excerpt,
                        cited_source_ids=sentence_cited_ids,
                        detail=(
                            f"Quantitative figure '{rule_match.group(0)}' is not supported by "
                            f"cited supplied passage(s) {sentence_cited_ids}."
                        ),
                    )
                )

        # ------------------------------------------------------------------
        # Check 5: Missing evidence for cited material claim (zero salient overlap)
        # ------------------------------------------------------------------
        if len(claim_terms) >= 3 and not (claim_terms & cited_terms):
            issues.append(
                GroundingVerificationIssue(
                    issue_type="missing_evidence_for_claim",
                    claim_excerpt=claim_excerpt,
                    cited_source_ids=sentence_cited_ids,
                    detail=(
                        f"Cited claim had zero salient concept overlap with supplied passage(s) "
                        f"{sentence_cited_ids}."
                    ),
                )
            )

    if issues:
        return GroundingVerificationReport(
            status=GroundingVerificationStatus.FAILED_VERIFICATION_FALLBACK,
            is_verified_consistent=False,
            supplied_source_ids=supplied_ids,
            cited_source_ids=cited_ids,
            checked_claim_count=len(claims),
            issues=issues,
        )

    return GroundingVerificationReport(
        status=GroundingVerificationStatus.PASSED_CONSERVATIVE_CHECKS,
        is_verified_consistent=True,
        supplied_source_ids=supplied_ids,
        cited_source_ids=cited_ids,
        checked_claim_count=len(claims),
        issues=[],
    )
