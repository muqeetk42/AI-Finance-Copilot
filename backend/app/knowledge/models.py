"""Typed Pydantic metadata models, domain allowlists, and freshness rules for Finance Copilot (Phase 4.1).

Design & Safety Guarantees:
- Completely isolated from Groq, FastAPI routes, financial calculators, and frontend code.
- Enforces strict approved-domain validation so unverified blogs or social-media pages
  can never enter the curated knowledge base.
- Explicitly represents unknown publication, update, or effective dates as `"unknown"`
  (never silently inferred or defaulted from a recent retrieval date).
- Enforces strict jurisdiction boundaries:
  * Indian tax/regulatory sources (`incometax.gov.in`, `incometaxindia.gov.in`) remain India-specific (`"in"`).
  * U.S. tax sources (`irs.gov`) remain U.S.-specific (`"us"`).
  * Currency symbols (`$` or `₹`) never establish tax jurisdiction or residency on their own.
  * Time-sensitive regulatory documents with `"unknown"` effective dates or expired
    `effective_until` dates are NEVER treated as currently applicable.
- Distinguishes unreviewed material (`pending_human_review`) from human-reviewed (`approved`).
"""

from __future__ import annotations

from datetime import date
from enum import Enum
import re
from typing import Any, Literal
from urllib.parse import urlparse

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

# ------------------------------------------------------------------------------
# Approved Authoritative Domains & Strict Jurisdiction Policy
# ------------------------------------------------------------------------------

APPROVED_SOURCE_DOMAINS: frozenset[str] = frozenset(
    {
        "www.rbi.org.in",
        "rbi.org.in",
        "investor.sebi.gov.in",
        "www.sebi.gov.in",
        "www.incometax.gov.in",
        "incometax.gov.in",
        "www.incometaxindia.gov.in",
        "incometaxindia.gov.in",
        "www.investor.gov",
        "investor.gov",
        "www.irs.gov",
        "irs.gov",
    }
)

# Domains whose statutory content is strictly tied to one sovereign jurisdiction.
INDIA_ONLY_DOMAINS: frozenset[str] = frozenset(
    {
        "www.incometax.gov.in",
        "incometax.gov.in",
        "www.incometaxindia.gov.in",
        "incometaxindia.gov.in",
    }
)
US_ONLY_DOMAINS: frozenset[str] = frozenset({"www.irs.gov", "irs.gov"})

# Explicit sentinel literals so missing dates are transparent rather than silently inferred.
UNKNOWN_DATE_LITERAL = Literal["unknown"]
UNKNOWN_OR_NA_DATE_LITERAL = Literal["unknown", "not_applicable"]

# Document ID and SHA-256 regex constraints.
DOCUMENT_ID_PATTERN = re.compile(r"^[a-z0-9][a-z0-9_-]{2,95}$")
SHA256_HEX_PATTERN = re.compile(r"^[0-9a-f]{64}$")
SEMVER_OR_VERSION_PATTERN = re.compile(r"^[0-9]+(?:\.[0-9]+){1,2}(?:-[a-z0-9._-]+)?$")

# Bounded local document size limits to protect memory and future chunking pipelines.
MIN_DOCUMENT_CONTENT_CHARS: int = 80
MAX_DOCUMENT_CONTENT_BYTES: int = 128 * 1024  # 128 KB per cleaned Markdown document


# ------------------------------------------------------------------------------
# Domain Enums
# ------------------------------------------------------------------------------


class Jurisdiction(str, Enum):
    """Explicit geographic/regulatory applicability scope of a knowledge document."""

    INDIA = "in"
    US = "us"
    JURISDICTION_NEUTRAL = "jurisdiction_neutral"


class FinancialCategory(str, Enum):
    """Controlled financial education taxonomy aligned with Phase 3.5 & Phase 4 coverage."""

    PERSONAL_BUDGETING_AND_SAVING = "personal_budgeting_and_saving"
    EMERGENCY_FUNDS = "emergency_funds"
    INTEREST_AND_COMPOUNDING = "interest_and_compounding"
    INFLATION_AND_PURCHASING_POWER = "inflation_and_purchasing_power"
    BORROWING_AND_LOANS = "borrowing_and_loans"
    MUTUAL_FUNDS = "mutual_funds"
    ETFS = "etfs"
    INDEX_FUNDS_AND_PASSIVE_INVESTING = "index_funds_and_passive_investing"
    DIVERSIFICATION_AND_ASSET_ALLOCATION = "diversification_and_asset_allocation"
    RISK_AND_TIME_HORIZONS = "risk_and_time_horizons"
    FRAUD_AND_UNREALISTIC_GUARANTEES = "fraud_and_unrealistic_guarantees"
    RETIREMENT_PLANNING = "retirement_planning"
    TAXATION_AND_JURISDICTION = "taxation_and_jurisdiction"
    TAX_YEAR_AND_DATES = "tax_year_and_dates"


class ContentType(str, Enum):
    """Distinguishes cleaned public-domain excerpts from source-grounded notes."""

    OFFICIAL_HTML_EXCERPT = "official_html_excerpt"
    SOURCE_GROUNDED_NOTES = "source_grounded_notes"
    OFFICIAL_FAQ_NOTES = "official_faq_notes"
    OFFICIAL_GUIDE = "official_guide"


class FreshnessType(str, Enum):
    """Separates evergreen financial concepts from time-sensitive regulatory rules."""

    EVERGREEN = "evergreen"
    TIME_SENSITIVE = "time_sensitive"


class ReviewStatus(str, Enum):
    """Audit status separating unreviewed acquired documents from human-approved records."""

    PENDING_HUMAN_REVIEW = "pending_human_review"
    APPROVED = "approved"
    NEEDS_REVISION = "needs_revision"
    SUPERSEDED = "superseded"
    EXPIRED = "expired"
    REJECTED = "rejected"


class ApplicabilityStatus(str, Enum):
    """Granular temporal applicability classification separating current, historical, and unknown rules."""

    CURRENT_EVERGREEN = "current_evergreen"
    CURRENT_REGULATORY = "current_regulatory"
    TAX_YEAR_MATCH_UNKNOWN_EFFECTIVE_DATES = "tax_year_match_unknown_effective_dates"
    HISTORICAL_TAX_YEAR_MATCH = "historical_tax_year_match"
    EXPIRED = "expired"
    SUPERSEDED = "superseded"
    REJECTED = "rejected"
    UNKNOWN_EFFECTIVE_PERIOD = "unknown_effective_period"
    NOT_YET_EFFECTIVE = "not_yet_effective"


class AcquisitionFailureReason(str, Enum):
    """Explicit classification when an authoritative source cannot be acquired cleanly."""

    HTTP_ERROR = "http_error"
    BLOCKED_OR_CAPTCHA = "blocked_or_captcha"
    TIMEOUT = "timeout"
    PDF_ONLY_DEFERRED = "pdf_only_deferred"
    JS_OR_MEDIA_ONLY_EMPTY = "js_or_media_only_empty"
    COPYRIGHT_RESTRICTED = "copyright_restricted"


# ------------------------------------------------------------------------------
# Jurisdiction Policy Guard Helper
# ------------------------------------------------------------------------------


def currency_symbol_establishes_jurisdiction(currency_symbol: str) -> bool:
    """Explicit policy rule: currency symbols (`$`, `₹`, etc.) NEVER establish tax jurisdiction.

    - `$` is used by the US, Canada, Australia, Singapore, New Zealand, and others.
    - `₹` does not establish Indian tax residency (Resident vs. RNOR vs. Non-Resident
      under Section 6 depends on physical presence and statutory conditions, not currency).
    """
    _ = currency_symbol
    return False


# ------------------------------------------------------------------------------
# Date Parsing Helpers (Explicit Unknown Support)
# ------------------------------------------------------------------------------


def _parse_date_or_unknown(raw_value: Any) -> date | Literal["unknown"]:
    """Accept an ISO `YYYY-MM-DD` date or the explicit string `'unknown'`."""
    if isinstance(raw_value, date):
        return raw_value
    if isinstance(raw_value, str):
        cleaned = raw_value.strip()
        if cleaned.lower() == "unknown":
            return "unknown"
        try:
            return date.fromisoformat(cleaned)
        except ValueError:
            raise ValueError(
                f"Expected ISO date YYYY-MM-DD or explicit 'unknown', got '{raw_value}'."
            ) from None
    raise ValueError(
        "Missing or invalid date value. Represent unknown dates explicitly as 'unknown'."
    )


def _parse_date_or_unknown_or_na(
    raw_value: Any,
) -> date | Literal["unknown", "not_applicable"]:
    """Accept an ISO `YYYY-MM-DD` date, `'unknown'`, or `'not_applicable'`."""
    if isinstance(raw_value, date):
        return raw_value
    if isinstance(raw_value, str):
        cleaned = raw_value.strip()
        if cleaned.lower() == "unknown":
            return "unknown"
        if cleaned.lower() == "not_applicable":
            return "not_applicable"
        try:
            return date.fromisoformat(cleaned)
        except ValueError:
            raise ValueError(
                "Expected ISO date YYYY-MM-DD, 'unknown', or 'not_applicable', "
                f"got '{raw_value}'."
            ) from None
    raise ValueError(
        "Missing or invalid effective date. Use ISO YYYY-MM-DD, 'unknown', or 'not_applicable'."
    )


# ------------------------------------------------------------------------------
# Strict Knowledge Base Pydantic Schemas
# ------------------------------------------------------------------------------


class KnowledgeBaseModel(BaseModel):
    """Immutable base model forbidding undeclared extra fields (`extra='forbid'`)."""

    model_config = ConfigDict(extra="forbid", frozen=True)


class KnowledgeDocumentMetadata(KnowledgeBaseModel):
    """Auditable metadata record for a single authoritative financial knowledge document."""

    document_id: str = Field(
        ...,
        description="Unique immutable identifier (lowercase slug, e.g., 'sec-index-funds-v1').",
    )
    title: str = Field(
        ...,
        min_length=3,
        max_length=250,
        description="Official or faithfully normalized document title.",
    )
    publisher: str = Field(
        ...,
        min_length=2,
        max_length=180,
        description="Authoritative government or regulatory publisher name.",
    )
    canonical_source_url: str = Field(
        ...,
        description="Exact HTTPS canonical URL of the authoritative source document.",
    )
    source_domain: str = Field(
        ...,
        description="Lowercase hostname matching canonical_source_url and APPROVED_SOURCE_DOMAINS.",
    )
    category: FinancialCategory = Field(
        ...,
        description="Primary financial education category.",
    )
    content_type: ContentType = Field(
        ...,
        description="Representation style distinguishing public-domain excerpts from source-grounded notes.",
    )
    language: str = Field(
        default="en",
        min_length=2,
        max_length=12,
        description="ISO language tag (e.g., 'en').",
    )
    jurisdiction: Jurisdiction = Field(
        ...,
        description="Applicable jurisdiction ('in', 'us', or 'jurisdiction_neutral' only when justified).",
    )
    freshness_type: FreshnessType = Field(
        ...,
        description="Distinguishes 'evergreen' concepts from 'time_sensitive' regulatory information.",
    )
    applicable_tax_or_financial_year: str = Field(
        ...,
        min_length=2,
        max_length=80,
        description=(
            "Explicit tax/financial year (e.g., 'AY 2026-27 (FY 2025-26)', '2025'), "
            "'unknown', or 'not_applicable' for non-tax evergreen material."
        ),
    )
    publication_date: date | UNKNOWN_DATE_LITERAL = Field(
        ...,
        description="Official publication date (YYYY-MM-DD) or explicit 'unknown'. Never inferred.",
    )
    last_updated_date: date | UNKNOWN_DATE_LITERAL = Field(
        ...,
        description="Official last-updated date (YYYY-MM-DD) or explicit 'unknown'. Never inferred.",
    )
    retrieval_date: date = Field(
        ...,
        description="Actual UTC date (YYYY-MM-DD) when the source was retrieved.",
    )
    effective_from: date | UNKNOWN_OR_NA_DATE_LITERAL = Field(
        ...,
        description="Effective start date (YYYY-MM-DD), 'unknown', or 'not_applicable'.",
    )
    effective_until: date | UNKNOWN_OR_NA_DATE_LITERAL = Field(
        ...,
        description="Effective end date (YYYY-MM-DD), 'unknown', or 'not_applicable'.",
    )
    version: str = Field(
        ...,
        description="Semantic version string (e.g., '1.0.0') supporting immutable historical revisions.",
    )
    content_checksum_sha256: str = Field(
        ...,
        description="Lowercase 64-character SHA-256 hex digest of normalized UTF-8 LF file text.",
    )
    source_references: list[str] = Field(
        ...,
        min_length=1,
        description="Traceable headings, section labels, topic IDs, or page anchors in the source.",
    )
    review_status: ReviewStatus = Field(
        default=ReviewStatus.PENDING_HUMAN_REVIEW,
        description="Human review lifecycle state (must never be 'approved' without human sign-off).",
    )
    usage_and_licensing: str = Field(
        ...,
        min_length=10,
        max_length=500,
        description="Documented copyright, public-domain basis, or source-grounded note licensing policy.",
    )
    known_limitations: list[str] = Field(
        ...,
        min_length=1,
        description="Explicit caveats, scope boundaries, or temporal limitations of this source.",
    )
    relative_file_path: str = Field(
        ...,
        description="Relative POSIX path beneath the knowledge documents directory (no '..' or leading '/').",
    )
    topics: list[str] = Field(
        default_factory=list,
        description="Optional structured topic tags aiding future Phase 4.2 indexing.",
    )
    supersedes_document_id: str | None = Field(
        default=None,
        description="Optional document_id of an earlier version superseded by this document.",
    )
    source_disagreement_note: str | None = Field(
        default=None,
        description="Preserves documented differences between authoritative sources for human review.",
    )
    metadata_review_flags: list[str] = Field(
        default_factory=list,
        description=(
            "Explicit flags noting ambiguous dates, filing-vs-effective-period distinctions, "
            "or historical caveats requiring human verification rather than silent inference."
        ),
    )

    # --- Field-level strict parsers ---

    @field_validator("document_id")
    @classmethod
    def validate_document_id(cls, value: str) -> str:
        cleaned = value.strip()
        if not DOCUMENT_ID_PATTERN.match(cleaned):
            raise ValueError(
                f"Invalid document_id '{value}'. Must match {DOCUMENT_ID_PATTERN.pattern}."
            )
        return cleaned

    @field_validator("title", "publisher", "language", "applicable_tax_or_financial_year", "usage_and_licensing")
    @classmethod
    def validate_non_blank_strings(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Metadata text field cannot be blank.")
        return cleaned

    @field_validator("publication_date", "last_updated_date", mode="before")
    @classmethod
    def parse_explicit_unknown_dates(cls, value: Any) -> date | Literal["unknown"]:
        return _parse_date_or_unknown(value)

    @field_validator("effective_from", "effective_until", mode="before")
    @classmethod
    def parse_effective_dates(
        cls, value: Any
    ) -> date | Literal["unknown", "not_applicable"]:
        return _parse_date_or_unknown_or_na(value)

    @field_validator("version")
    @classmethod
    def validate_version(cls, value: str) -> str:
        cleaned = value.strip()
        if not SEMVER_OR_VERSION_PATTERN.match(cleaned):
            raise ValueError(
                f"Invalid version '{value}'. Expected semantic version such as '1.0.0'."
            )
        return cleaned

    @field_validator("content_checksum_sha256")
    @classmethod
    def validate_checksum(cls, value: str) -> str:
        cleaned = value.strip().lower()
        if not SHA256_HEX_PATTERN.match(cleaned):
            raise ValueError(
                "content_checksum_sha256 must be a valid 64-character lowercase SHA-256 hex digest."
            )
        return cleaned

    @field_validator("source_domain")
    @classmethod
    def validate_approved_domain(cls, value: str) -> str:
        normalized_domain = value.strip().lower()
        if normalized_domain not in APPROVED_SOURCE_DOMAINS:
            raise ValueError(
                f"Unapproved source_domain '{value}'. Must belong to APPROVED_SOURCE_DOMAINS."
            )
        return normalized_domain

    @field_validator("source_references", "known_limitations")
    @classmethod
    def validate_non_empty_string_lists(cls, items: list[str]) -> list[str]:
        cleaned_items = [item.strip() for item in items if isinstance(item, str) and item.strip()]
        if not cleaned_items:
            raise ValueError("List must contain at least one non-empty entry.")
        return cleaned_items

    @field_validator("relative_file_path")
    @classmethod
    def validate_relative_file_path_format(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("relative_file_path cannot be empty.")
        if "\\" in cleaned:
            raise ValueError("relative_file_path must use forward slashes ('/').")
        if cleaned.startswith("/") or re.match(r"^[A-Za-z]:", cleaned):
            raise ValueError("relative_file_path must be relative, not an absolute path.")
        segments = cleaned.split("/")
        if any(seg in ("", ".", "..") for seg in segments):
            raise ValueError(
                f"relative_file_path '{value}' contains unsafe traversal or empty segments."
            )
        return cleaned

    # --- Cross-field integrity, domain-jurisdiction, and date-consistency checks ---

    @model_validator(mode="after")
    def validate_cross_field_consistency(self) -> "KnowledgeDocumentMetadata":
        # 1. Canonical URL must be HTTPS and match source_domain exactly.
        parsed_url = urlparse(self.canonical_source_url.strip())
        if parsed_url.scheme != "https":
            raise ValueError(
                f"canonical_source_url must use https:// (got '{self.canonical_source_url}')."
            )
        url_hostname = (parsed_url.hostname or "").lower()
        if url_hostname != self.source_domain:
            raise ValueError(
                f"canonical_source_url host '{url_hostname}' does not match "
                f"source_domain '{self.source_domain}'."
            )
        if url_hostname not in APPROVED_SOURCE_DOMAINS:
            raise ValueError(
                f"canonical_source_url host '{url_hostname}' is not an approved domain."
            )

        # 2. Enforce sovereign jurisdiction constraints for national tax portals.
        if self.source_domain in INDIA_ONLY_DOMAINS and self.jurisdiction != Jurisdiction.INDIA:
            raise ValueError(
                f"India tax source '{self.source_domain}' must have jurisdiction='in', "
                f"not '{self.jurisdiction.value}'."
            )
        if self.source_domain in US_ONLY_DOMAINS and self.jurisdiction != Jurisdiction.US:
            raise ValueError(
                f"U.S. tax source '{self.source_domain}' must have jurisdiction='us', "
                f"not '{self.jurisdiction.value}'."
            )

        # 3. Date consistency checks whenever dates are known.
        if isinstance(self.publication_date, date) and self.publication_date > self.retrieval_date:
            raise ValueError(
                f"publication_date ({self.publication_date}) cannot be after "
                f"retrieval_date ({self.retrieval_date})."
            )
        if isinstance(self.last_updated_date, date) and self.last_updated_date > self.retrieval_date:
            raise ValueError(
                f"last_updated_date ({self.last_updated_date}) cannot be after "
                f"retrieval_date ({self.retrieval_date})."
            )
        if (
            isinstance(self.publication_date, date)
            and isinstance(self.last_updated_date, date)
            and self.last_updated_date < self.publication_date
        ):
            raise ValueError(
                f"last_updated_date ({self.last_updated_date}) cannot precede "
                f"publication_date ({self.publication_date})."
            )
        if (
            isinstance(self.effective_from, date)
            and isinstance(self.effective_until, date)
            and self.effective_until < self.effective_from
        ):
            raise ValueError(
                f"effective_until ({self.effective_until}) cannot precede "
                f"effective_from ({self.effective_from})."
            )

        # 4. Prevent circular self-supersession.
        if self.supersedes_document_id == self.document_id:
            raise ValueError("A document cannot supersede itself.")

        return self

    # --- Freshness & Applicability Policy Methods ---

    def is_expired(self, as_of: date | None = None) -> bool:
        """Return True if the document is explicitly expired/superseded or past `effective_until`."""
        reference_date = as_of or date.today()
        if self.review_status in (ReviewStatus.EXPIRED, ReviewStatus.SUPERSEDED):
            return True
        if isinstance(self.effective_until, date) and self.effective_until < reference_date:
            return True
        return False

    def is_currently_applicable(self, as_of: date | None = None) -> bool:
        """Determine whether this document can be treated as currently applicable on `as_of`.

        Critical Freshness Policy:
        - Expired, superseded, or rejected documents are NEVER currently applicable.
        - Time-sensitive regulatory documents with unknown effective dates are NEVER
          assumed current merely because `retrieval_date` is recent.
        - Evergreen conceptual material remains applicable unless explicitly expired/rejected.
        """
        reference_date = as_of or date.today()
        if self.review_status == ReviewStatus.REJECTED or self.is_expired(reference_date):
            return False

        if self.freshness_type == FreshnessType.TIME_SENSITIVE:
            # Unknown effective start OR end dates must NOT be treated as proof of current rules.
            if not isinstance(self.effective_from, date) or not isinstance(
                self.effective_until, date
            ):
                return False
            if self.effective_from > reference_date or self.effective_until < reference_date:
                return False
            return True

        return True

    def has_unknown_dates(self) -> bool:
        """Return True if any publication, update, or effective date is explicitly 'unknown'."""
        return "unknown" in (
            self.publication_date,
            self.last_updated_date,
            self.effective_from,
            self.effective_until,
            self.applicable_tax_or_financial_year.lower(),
        )

    def matches_requested_tax_year(self, requested_year: str) -> bool:
        """Match an explicitly requested tax/financial/assessment year against document metadata.

        Supports exact normalized matches and structured year forms such as:
        - `"2025"` / `"Tax Year 2025"` -> matches `"Tax Year 2025"`
        - `"AY 2026-27"` / `"AY 2026-2027"` / `"FY 2025-26"` -> matches `"AY 2026-27 (FY 2025-26)"`
        Does NOT match `"unknown"` or `"not_applicable"`.
        """
        doc_year_raw = self.applicable_tax_or_financial_year.strip().lower()
        req_raw = requested_year.strip().lower()
        if not req_raw or doc_year_raw in {"unknown", "not_applicable"}:
            return False

        # Normalize hyphen/whitespace spacing for direct substring/canonical equality.
        doc_norm = re.sub(r"\s+", " ", doc_year_raw)
        req_norm = re.sub(r"\s+", " ", req_raw)
        if req_norm == doc_norm:
            return True

        # Extract canonical AY/FY pairs (expanding 2-digit end years, e.g., 2026-27 <-> 2026-2027).
        def _extract_tagged_years(text: str) -> set[str]:
            tokens: set[str] = set()
            for prefix, start_yr, end_yr in re.findall(
                r"\b(ay|fy)\s*(20\d{2})\s*[-/]\s*(\d{2,4})\b", text
            ):
                end_full = end_yr if len(end_yr) == 4 else f"{start_yr[:2]}{end_yr}"
                tokens.add(f"{prefix} {start_yr}-{end_full}")
            for full_yr in re.findall(r"\btax\s*year\s*(20\d{2})\b", text):
                tokens.add(f"ty {full_yr}")
            # Standalone 4-digit calendar year match (only when text isn't strictly an AY/FY range).
            if not re.search(r"\b(?:ay|fy)\s*20\d{2}", text):
                for bare_yr in re.findall(r"\b(20\d{2})\b", text):
                    tokens.add(f"ty {bare_yr}")
            return tokens

        doc_tokens = _extract_tagged_years(doc_norm)
        req_tokens = _extract_tagged_years(req_norm)
        return bool(doc_tokens and req_tokens and doc_tokens.intersection(req_tokens))

    def evaluate_applicability(
        self,
        *,
        as_of: date | None = None,
        requested_tax_year: str | None = None,
    ) -> ApplicabilityStatus:
        """Classify temporal applicability cleanly across current, historical, and unknown dates.

        Governance Guarantees (Phase 4.2):
        - Superseded or rejected documents are ALWAYS excluded regardless of query year.
        - Historical tax-year documents (e.g., Tax Year 2025) remain eligible ONLY when the
          caller explicitly requests that historical year (`HISTORICAL_TAX_YEAR_MATCH`), and
          are NEVER presented as current regulation.
        - Indian AY/FY portal documents whose statutory effective dates are `"unknown"` match
          explicit AY/FY requests (`TAX_YEAR_MATCH_UNKNOWN_EFFECTIVE_DATES`) with an explicit
          human-review notice rather than fabricating effective_from/effective_until dates.
        """
        reference_date = as_of or date.today()
        if self.review_status == ReviewStatus.REJECTED:
            return ApplicabilityStatus.REJECTED
        if self.review_status == ReviewStatus.SUPERSEDED:
            return ApplicabilityStatus.SUPERSEDED
        if self.review_status == ReviewStatus.EXPIRED:
            return ApplicabilityStatus.EXPIRED

        if self.freshness_type == FreshnessType.EVERGREEN:
            if self.is_expired(reference_date):
                return ApplicabilityStatus.EXPIRED
            return ApplicabilityStatus.CURRENT_EVERGREEN

        # Time-sensitive regulatory document evaluation.
        if requested_tax_year and self.matches_requested_tax_year(requested_tax_year):
            if self.is_expired(reference_date):
                return ApplicabilityStatus.HISTORICAL_TAX_YEAR_MATCH
            if (
                isinstance(self.effective_from, date)
                and isinstance(self.effective_until, date)
                and self.effective_from <= reference_date <= self.effective_until
            ):
                return ApplicabilityStatus.CURRENT_REGULATORY
            return ApplicabilityStatus.TAX_YEAR_MATCH_UNKNOWN_EFFECTIVE_DATES

        if self.is_expired(reference_date):
            return ApplicabilityStatus.EXPIRED
        if not isinstance(self.effective_from, date) or not isinstance(self.effective_until, date):
            return ApplicabilityStatus.UNKNOWN_EFFECTIVE_PERIOD
        if self.effective_from > reference_date:
            return ApplicabilityStatus.NOT_YET_EFFECTIVE
        return ApplicabilityStatus.CURRENT_REGULATORY


class SourceAcquisitionFailure(KnowledgeBaseModel):
    """Transparent record of an official source that could not be cleanly acquired."""

    source_url: str
    source_domain: str
    publisher: str
    intended_topic: str
    attempted_date: date
    reason: AcquisitionFailureReason
    http_status_code: int | None = None
    notes: str = Field(..., min_length=5, max_length=500)

    @field_validator("source_domain")
    @classmethod
    def validate_failure_domain(cls, value: str) -> str:
        normalized = value.strip().lower()
        if normalized not in APPROVED_SOURCE_DOMAINS:
            raise ValueError(f"Unapproved source_domain '{value}' in acquisition failure log.")
        return normalized


class KnowledgeManifest(KnowledgeBaseModel):
    """Top-level manifest indexing all local knowledge documents and acquisition failures."""

    manifest_version: str = Field(default="1.0.0")
    updated_date: date
    jurisdiction_policy_note: str = Field(
        default=(
            "India-specific rules remain 'in', U.S.-specific rules remain 'us', and "
            "currency symbols ('$' or '₹') never establish tax jurisdiction or residency."
        )
    )
    documents: list[KnowledgeDocumentMetadata] = Field(default_factory=list)
    acquisition_failures: list[SourceAcquisitionFailure] = Field(default_factory=list)


class LoadedKnowledgeDocument(KnowledgeBaseModel):
    """Validated metadata paired with its loaded local UTF-8 content and verified digest."""

    metadata: KnowledgeDocumentMetadata
    content: str
    size_bytes: int = Field(..., ge=0)
    computed_checksum_sha256: str


class ValidationIssue(KnowledgeBaseModel):
    """Single structured validation error or warning detected in the knowledge base."""

    severity: Literal["error", "warning"]
    code: str
    document_id: str | None = None
    message: str


class KnowledgeValidationReport(KnowledgeBaseModel):
    """Comprehensive audit summary returned by `validate_knowledge_base()`."""

    is_valid: bool
    as_of_date: date
    total_documents: int
    valid_documents: int
    invalid_documents: int
    total_size_bytes: int
    publisher_distribution: dict[str, int]
    category_distribution: dict[str, int]
    jurisdiction_distribution: dict[str, int]
    freshness_distribution: dict[str, int]
    review_status_distribution: dict[str, int]
    documents_with_unknown_dates: int
    currently_applicable_documents: int
    expired_or_superseded_documents: int
    duplicate_document_ids: list[str]
    duplicate_content_groups: list[list[str]]
    acquisition_failure_count: int
    acquisition_failures: list[SourceAcquisitionFailure]
    issues: list[ValidationIssue]
