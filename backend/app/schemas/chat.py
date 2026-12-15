"""Pydantic data models defining the Finance Copilot OpenAPI contract (Phase 4.5).

Backward-compatibly extends `HealthResponse` and `ChatResponse` with deterministic
query routing metadata, metadata-first RAG retrieval & generation statuses,
backend-validated knowledge citations (kept strictly separate from deterministic
Decimal calculations), governance/review/historical warnings, clarification fields,
and evidence-only fallback flags while preserving every Phase 1–3.4B field unchanged.
"""

from datetime import datetime
import re
from typing import Any, Literal
import uuid

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.finance.currency import CurrencyContext
from app.finance.input_validation import FinancialInputValidationReport
from app.services.tool_orchestrator import RateLimitSnapshot
from app.tools.models import ToolErrorDetail, ToolExecutionStatus

# API boundary limits protecting the server from oversized or abusive payloads.
MAX_USER_MESSAGE_CHARS: int = 2000
MAX_ASSISTANT_HISTORY_MESSAGE_CHARS: int = 6000
MAX_HISTORY_ITEMS_ACCEPTED: int = 20
MAX_TOTAL_REQUEST_CHARS: int = 20000

# Explicit lifecycle labels distinguishing AI prose from deterministic fallbacks,
# clarifications, knowledge limitations, or failures.
ExplanationStatus = Literal[
    "ai_generated",
    "ai_truncated",
    "deterministic_fallback",
    "clarification_required",
    "unsupported_request",
    "insufficient_evidence",
    "evidence_only_fallback",
    "mock",
    "failed",
]

ExplanationSource = Literal[
    "llm",
    "deterministic_formatter",
    "deterministic_router",
    "knowledge_fallback",
    "mock",
    "none",
]

QueryRouteLiteral = Literal[
    "direct_llm",
    "financial_tools",
    "knowledge_retrieval",
    "combined",
    "clarification_required",
    "unsupported_request",
]

KnowledgePolicyLiteral = Literal["strict", "development_preview"]


class HealthResponse(BaseModel):
    """Response payload returned by `GET /health` to confirm server readiness."""

    status: Literal["ok"] = Field(
        default="ok",
        description="Indicates that the FastAPI server is reachable and healthy.",
    )
    service: str = Field(
        ...,
        description="Human-readable name of the backend service.",
    )
    phase: str = Field(
        ...,
        description="Current development phase of Finance Copilot.",
    )
    llm_connected: bool = Field(
        default=False,
        description="True when a live LLM provider (such as Groq) is configured with valid credentials.",
    )
    llm_provider: str = Field(
        default="mock",
        description="Configured LLM provider identifier ('groq' or 'mock').",
    )
    model: str | None = Field(
        default=None,
        description="Configured model identifier served by the active provider.",
    )
    financial_tools_enabled: bool = Field(
        default=True,
        description="True when native deterministic financial calculators are enabled for /chat.",
    )
    intelligent_routing_enabled: bool = Field(
        default=False,
        description="True when Phase 4.5 deterministic query routing is enabled on /chat.",
    )
    knowledge_retrieval_enabled: bool = Field(
        default=False,
        description="True when metadata-first local BM25 knowledge retrieval (RAG) is enabled.",
    )
    knowledge_retrieval_policy: KnowledgePolicyLiteral = Field(
        default="strict",
        description=(
            "Active server-side knowledge governance policy ('strict' default; "
            "'development_preview' permitted only via explicit non-production server opt-in)."
        ),
    )
    database_configured: bool = Field(
        default=False,
        description="True when a PostgreSQL DATABASE_URL setting is configured on the server.",
    )
    shared_quota_enabled: bool = Field(
        default=False,
        description="True when PostgreSQL-backed shared API quota and concurrency limits are active.",
    )
    public_registration_enabled: bool = Field(
        default=True,
        description="True when open self-registration is enabled; False in controlled demo mode.",
    )


class ConversationHistoryMessage(BaseModel):
    """Single validated prior conversation message supplied by the frontend.

    Strictly accepts only `user` and `assistant` roles — client-supplied `system`,
    `developer`, `tool`, and `function` roles are rejected with HTTP 422 so clients
    can never spoof calculator outputs or override the backend financial system prompt.
    """

    model_config = ConfigDict(extra="forbid")

    role: Literal["user", "assistant"] = Field(
        ...,
        description="Speaker role in prior conversation history ('user' or 'assistant' only).",
    )
    content: str = Field(
        ...,
        min_length=1,
        max_length=MAX_ASSISTANT_HISTORY_MESSAGE_CHARS,
        description="Non-empty message text from a prior completed turn.",
    )

    @field_validator("content")
    @classmethod
    def validate_non_blank_history_content(cls, raw_content: str) -> str:
        """Strip outer whitespace and reject blank history messages."""
        cleaned_content = raw_content.strip()
        if not cleaned_content:
            raise ValueError("History message content cannot be empty or whitespace.")
        return cleaned_content

    @model_validator(mode="after")
    def enforce_role_specific_length(self) -> "ConversationHistoryMessage":
        """Apply the same 2,000-character ceiling to prior user messages as `ChatRequest.message`."""
        if self.role == "user" and len(self.content) > MAX_USER_MESSAGE_CHARS:
            raise ValueError(
                f"User messages in history cannot exceed {MAX_USER_MESSAGE_CHARS} characters."
            )
        return self


class ChatRequest(BaseModel):
    """Validated user prompt and optional prior conversation history sent to `POST /chat`.

    Rejects extra client fields (`extra='forbid'`) so callers can never pass
    unauthorized governance overrides such as `retrieval_policy='development_preview'`.
    """

    model_config = ConfigDict(extra="forbid")

    message: str = Field(
        ...,
        min_length=1,
        max_length=MAX_USER_MESSAGE_CHARS,
        description="The latest user financial question (1 to 2,000 characters).",
        examples=[
            "What is the monthly payment and theoretical total interest on a $15,000 loan at 8% for 36 months?"
        ],
    )
    history: list[ConversationHistoryMessage] = Field(
        default_factory=list,
        max_length=MAX_HISTORY_ITEMS_ACCEPTED,
        description=(
            "Optional chronological list of prior completed `user` and `assistant` messages "
            "(maximum 20 items accepted at API boundary; ignored when `conversation_id` is supplied "
            "because the backend loads authoritative persisted history from PostgreSQL)."
        ),
    )
    conversation_id: uuid.UUID | None = Field(
        default=None,
        description=(
            "Optional persisted conversation UUID owned by the authenticated user. When provided, "
            "the backend resolves history authoritatively from PostgreSQL and persists the exchange."
        ),
    )
    client_request_id: str | None = Field(
        default=None,
        min_length=1,
        max_length=64,
        description="Optional client request identifier for duplicate-submission protection.",
    )

    @field_validator("client_request_id", mode="before")
    @classmethod
    def validate_client_request_id(cls, raw_id: Any) -> str | None:
        """Accept only bounded safe request tokens for duplicate-write idempotency."""
        if raw_id is None:
            return None
        if not isinstance(raw_id, str):
            raise ValueError("client_request_id must be a string.")
        cleaned = raw_id.strip()
        if not cleaned:
            return None
        if not re.match(r"^[A-Za-z0-9_.:-]{1,64}$", cleaned):
            raise ValueError(
                "client_request_id must be 1-64 characters containing only letters, digits, '-', '_', '.', or ':'."
            )
        return cleaned

    @field_validator("message")
    @classmethod
    def validate_non_blank_message(cls, raw_message: str) -> str:
        """Strip outer whitespace and reject empty or whitespace-only messages."""
        cleaned_message = raw_message.strip()
        if not cleaned_message:
            raise ValueError("Message cannot be empty or contain only whitespace.")
        return cleaned_message

    @model_validator(mode="after")
    def validate_total_request_size(self) -> "ChatRequest":
        """Reject requests whose combined message and history length exceeds the safety cap."""
        total_character_count = len(self.message) + sum(
            len(history_item.content) for history_item in self.history
        )
        if total_character_count > MAX_TOTAL_REQUEST_CHARS:
            raise ValueError(
                f"Total conversation payload ({total_character_count} characters) exceeds "
                f"the maximum allowed limit of {MAX_TOTAL_REQUEST_CHARS} characters."
            )
        return self


class TokenUsageResponse(BaseModel):
    """Aggregate token consumption metrics reported by the LLM provider for a chat turn."""

    input_tokens: int = Field(
        default=0,
        ge=0,
        description="Aggregate prompt/input tokens processed across inference calls for this turn.",
    )
    completion_tokens: int = Field(
        default=0,
        ge=0,
        description="Aggregate completion tokens generated across inference calls for this turn.",
    )
    total_tokens: int = Field(
        default=0,
        ge=0,
        description="Aggregate total tokens consumed for this turn.",
    )


class ChatCalculationItem(BaseModel):
    """Structured deterministic calculator execution record serialized with exact Decimal strings."""

    model_config = ConfigDict(extra="forbid")

    tool_call_id: str = Field(
        ...,
        description="Exact provider tool_call_id linking this execution to the native tool call.",
    )
    tool_name: str = Field(
        ...,
        description="Registered calculator name (e.g., 'calculate_loan_emi').",
    )
    status: ToolExecutionStatus = Field(
        ...,
        description="Execution status returned by ToolDispatcher ('success' or 'error').",
    )
    source: Literal["deterministic_calculator"] = Field(
        default="deterministic_calculator",
        description="Explicit provenance marker separating deterministic math from AI prose.",
    )
    validated_inputs: dict[str, Any] | None = Field(
        default=None,
        description="Validated calculator input parameters with Decimal values as exact strings.",
    )
    result: dict[str, Any] | None = Field(
        default=None,
        description="Deterministic calculator outputs with Decimal values as exact strings.",
    )
    assumptions: list[str] = Field(
        default_factory=list,
        description="Explicit mathematical and domain assumptions applied by the calculator.",
    )
    rounding_convention: str | None = Field(
        default=None,
        description="Documented internal precision and monetary rounding convention.",
    )
    currency: CurrencyContext | None = Field(
        default=None,
        description="Backend-resolved structured currency context for this calculation.",
    )
    input_validation: FinancialInputValidationReport | None = Field(
        default=None,
        description="Deterministic cross-check of extracted inputs against explicit user text.",
    )
    error: ToolErrorDetail | None = Field(
        default=None,
        description="Sanitized structured error details populated only when status == 'error'.",
    )


class ChatKnowledgeCitation(BaseModel):
    """Backend-resolved knowledge source citation or retrieved evidence record.

    All fields (including `canonical_source_url`, `jurisdiction`, `review_status`,
    and dates) are resolved exclusively from validated backend catalog metadata —
    never extracted from arbitrary model-generated text.
    """

    model_config = ConfigDict(extra="forbid")

    source_id: str = Field(
        ...,
        description="Backend-assigned inline source identifier (e.g., 'S1', 'S2').",
    )
    document_id: str = Field(..., description="Unique catalog document identifier.")
    document_title: str = Field(..., description="Official document title.")
    document_version: str = Field(..., description="Version identifier of the stored document.")
    chunk_id: str = Field(..., description="Stable chunk identifier within the local BM25 index.")
    publisher: str = Field(..., description="Authoritative publishing institution.")
    canonical_source_url: str = Field(
        ...,
        description="Canonical HTTPS source URL resolved strictly from backend catalog metadata.",
    )
    heading: str = Field(..., description="Nearest Markdown heading for the retrieved chunk.")
    section_path: list[str] = Field(
        default_factory=list,
        description="Heading hierarchy path within the source document.",
    )
    start_line: int = Field(..., ge=1, description="1-based starting line in the stored document.")
    end_line: int = Field(..., ge=1, description="1-based ending line in the stored document.")
    source_location: str = Field(
        ...,
        description="Human-readable section and line-range reference.",
    )
    jurisdiction: str = Field(
        ...,
        description="Applicable jurisdiction ('in', 'us', or 'jurisdiction_neutral').",
    )
    applicable_tax_or_financial_year: str = Field(
        ...,
        description="Explicit tax/assessment/financial year or 'not_applicable'.",
    )
    publication_date: str = Field(..., description="ISO publication date or 'unknown'.")
    last_updated_date: str = Field(..., description="ISO last-updated date or 'unknown'.")
    retrieval_date: str = Field(..., description="ISO date when the source was retrieved locally.")
    effective_from: str = Field(..., description="ISO effective-from date, 'unknown', or 'not_applicable'.")
    effective_until: str = Field(..., description="ISO effective-until date, 'unknown', or 'not_applicable'.")
    review_status: str = Field(
        ...,
        description="Document governance review status ('approved', 'pending_human_review', etc.).",
    )
    applicability_status: str = Field(
        ...,
        description="Temporal applicability classification (evergreen, current, historical, etc.).",
    )
    is_historical: bool = Field(
        default=False,
        description="True when the source matches an explicitly requested past tax year.",
    )
    is_preview_unreviewed: bool = Field(
        default=False,
        description="True when the source is in 'pending_human_review' development-preview status.",
    )
    freshness_warning: str | None = Field(
        default=None,
        description="Explicit historical or unknown-effective-date temporal warning when applicable.",
    )
    citation_count_in_answer: int = Field(
        default=0,
        ge=0,
        description="Number of validated inline citations to this source in the AI explanation.",
    )
    is_cited: bool = Field(
        default=False,
        description="True when this retrieved source was explicitly cited in the validated answer.",
    )
    excerpt: str | None = Field(
        default=None,
        description="Optional bounded reference excerpt surfaced on evidence-only fallbacks.",
    )


class ChatResponse(BaseModel):
    """Structured, backward-compatible response payload returned by `POST /chat`."""

    # --- Phase 1 / 2.3 / 2.4 Core Fields (preserved verbatim) ---
    reply: str = Field(
        ...,
        description=(
            "Primary display text for the turn (AI explanation when available, deterministic "
            "formatter summary on Round-2 fallback, or sanitized notice on tool failure)."
        ),
    )
    is_mock: bool = Field(
        default=False,
        description="True only when served by the offline mock provider; False for live AI replies.",
    )
    disclaimer: str = Field(
        ...,
        description="Mandatory financial safety disclaimer shown alongside responses.",
    )
    timestamp: datetime = Field(
        ...,
        description="UTC timestamp when the backend created the response.",
    )
    provider: str = Field(
        default="mock",
        description="LLM provider that generated this response ('groq' or 'mock').",
    )
    model: str | None = Field(
        default=None,
        description="Model identifier that produced the reply.",
    )
    finish_reason: str | None = Field(
        default=None,
        description="Provider finish reason (for example: 'stop' or 'length').",
    )
    was_truncated: bool = Field(
        default=False,
        description="True if the model reached its completion token limit before finishing.",
    )
    truncation_notice: str | None = Field(
        default=None,
        description="User-facing notice displayed when `was_truncated` is True.",
    )
    latency_seconds: float | None = Field(
        default=None,
        ge=0.0,
        description="Aggregate round-trip LLM latency in seconds across inference calls.",
    )
    usage: TokenUsageResponse | None = Field(
        default=None,
        description="Aggregate token consumption breakdown for this turn.",
    )
    context_messages_used: int = Field(
        default=0,
        ge=0,
        description="Number of prior conversation messages retained within the context window.",
    )

    # --- Phase 3.4B Backward-Compatible Financial Tool & Provenance Fields ---
    tools_enabled: bool = Field(
        default=False,
        description="True when native financial tool orchestration was active for this request.",
    )
    orchestration_status: str = Field(
        default="completed_direct",
        description=(
            "Lifecycle status of the turn ('completed_direct', 'completed_with_tools', "
            "'partial_explanation_failed', 'failed', or 'tools_disabled')."
        ),
    )
    calculations: list[ChatCalculationItem] = Field(
        default_factory=list,
        description=(
            "Successful deterministic calculator results (source='deterministic_calculator') "
            "with exact Decimal strings, strictly separated from AI prose."
        ),
    )
    failed_tool_calls: list[ChatCalculationItem] = Field(
        default_factory=list,
        description="Sanitized structured records for any failed calculator calls in this turn.",
    )
    explanation_status: ExplanationStatus = Field(
        default="ai_generated",
        description="Provenance and completion status of the explanation text.",
    )
    explanation_source: ExplanationSource = Field(
        default="llm",
        description="Origin of the explanation text ('llm', 'deterministic_formatter', 'mock', or 'none').",
    )
    explanation_notice: str | None = Field(
        default=None,
        description="Optional user-facing notice for deterministic fallback, partial failures, or tool errors.",
    )
    explanation_is_verified: Literal[False] = Field(
        default=False,
        description="Always False: AI-generated prose is never marked verified merely because a calculator ran.",
    )
    inputs_are_verified: Literal[False] = Field(
        default=False,
        description="Always False: extracted inputs are schema-validated only, not independently verified.",
    )
    deterministic_summary: str | None = Field(
        default=None,
        description=(
            "Deterministic Python-formatted calculator summary attached when a calculator "
            "succeeded but the AI explanation failed, was truncated, or lacked quota."
        ),
    )
    inference_request_count: int = Field(
        default=1,
        ge=0,
        description="Total number of LLM inference requests executed for this turn (capped at 2).",
    )
    tool_rounds_executed: int = Field(
        default=0,
        ge=0,
        description="Number of local calculator dispatch rounds executed (0 or 1).",
    )
    rate_limit_info: RateLimitSnapshot | None = Field(
        default=None,
        description="Latest sanitized provider rate-limit header snapshot when available.",
    )

    # --- Phase 4.5 Backward-Compatible Query Routing, RAG & Citation Governance Fields ---
    intelligent_routing_enabled: bool = Field(
        default=False,
        description="True when deterministic query routing handled this chat turn.",
    )
    knowledge_retrieval_enabled: bool = Field(
        default=False,
        description="True when metadata-first local knowledge retrieval was enabled for this turn.",
    )
    query_route: QueryRouteLiteral | None = Field(
        default=None,
        description="Selected deterministic query route when intelligent routing is active.",
    )
    routing_reason_code: str | None = Field(
        default=None,
        description="Stable deterministic reason code explaining the selected route.",
    )
    retrieval_policy: KnowledgePolicyLiteral | None = Field(
        default=None,
        description="Server-enforced knowledge governance policy ('strict' or 'development_preview').",
    )
    retrieval_status: str | None = Field(
        default=None,
        description="Local retriever outcome ('evidence_found', 'insufficient_evidence', 'clarification_required', 'retrieval_error').",
    )
    generation_status: str | None = Field(
        default=None,
        description="Grounded generation outcome ('grounded_answer_generated', 'evidence_only_fallback', 'insufficient_evidence', etc.).",
    )
    knowledge_citations: list[ChatKnowledgeCitation] = Field(
        default_factory=list,
        description=(
            "Backend-validated cited knowledge sources referenced in the explanation. "
            "Kept strictly separate from `calculations`."
        ),
    )
    retrieved_evidence_sources: list[ChatKnowledgeCitation] = Field(
        default_factory=list,
        description=(
            "All backend-retrieved evidence records for this turn (including uncited chunks "
            "and sources displayed during evidence-only fallback)."
        ),
    )
    retrieved_source_ids: list[str] = Field(
        default_factory=list,
        description="Backend-assigned source identifiers retrieved for this turn (e.g., ['S1', 'S2']).",
    )
    cited_source_ids: list[str] = Field(
        default_factory=list,
        description="Validated source identifiers explicitly cited inside the AI answer.",
    )
    citation_validation_status: str | None = Field(
        default=None,
        description="Post-generation citation check outcome ('valid', 'missing_citations', 'invalid_or_fabricated_citations', 'not_applicable').",
    )
    citations_verify_factual_accuracy: Literal[False] = Field(
        default=False,
        description=(
            "Always False: valid [S#] syntax proves only that retrieved source IDs were referenced, "
            "NOT semantic factual entailment or current legal validity."
        ),
    )
    evidence_jurisdictions: list[str] = Field(
        default_factory=list,
        description="Distinct jurisdictions represented across retrieved knowledge evidence.",
    )
    evidence_applicable_dates: list[dict[str, str]] = Field(
        default_factory=list,
        description="Per-source temporal and review-status metadata summary for retrieved evidence.",
    )
    knowledge_notices: list[str] = Field(
        default_factory=list,
        description="Explicit governance, preview, historical, and shared-budget notices.",
    )
    contains_unreviewed_preview_evidence: bool = Field(
        default=False,
        description="True when any retrieved or cited source is in 'pending_human_review' status.",
    )
    contains_historical_evidence: bool = Field(
        default=False,
        description="True when any retrieved or cited source is an archived historical tax-year reference.",
    )
    sources_human_approved: bool = Field(
        default=False,
        description=(
            "True ONLY when STRICT policy grounded the response exclusively with human-approved "
            "sources. Reflects source document governance only, NOT answer-level factual certification."
        ),
    )
    grounding_verification_status: str | None = Field(
        default=None,
        description=(
            "Explicit runtime grounding check status ('passed_conservative_checks', "
            "'failed_verification_fallback', 'evidence_only_no_synthesis', or 'not_applicable')."
        ),
    )
    grounding_verification_issues: list[str] = Field(
        default_factory=list,
        description="Sanitized human-readable grounding discrepancies detected at runtime.",
    )
    calculator_verification_status: str | None = Field(
        default=None,
        description=(
            "Explicit deterministic calculator-explanation check status ('consistent_with_tool_outputs', "
            "'verification_failed_fallback_applied', or 'not_applicable')."
        ),
    )
    calculator_verification_issues: list[str] = Field(
        default_factory=list,
        description="Sanitized human-readable discrepancies detected between calculator outputs and prose.",
    )
    approved_for_production_use: bool = Field(
        default=False,
        description=(
            "Narrowed backward-compatible indicator: True ONLY when sources_human_approved is True "
            "AND grounding_verification_status == 'passed_conservative_checks'. Does NOT certify "
            "universal semantic entailment or current legal/regulatory validity."
        ),
    )
    missing_information_fields: list[str] = Field(
        default_factory=list,
        description="Required jurisdiction, tax-year, or calculator fields requested on clarification turns.",
    )
    clarification_reason: str | None = Field(
        default=None,
        description="Deterministic explanation of why clarification is required before answering.",
    )
    knowledge_limitation_reason: str | None = Field(
        default=None,
        description="Explicit explanation of capability boundaries, disabled retrieval, or insufficient evidence.",
    )
    is_evidence_only_fallback: bool = Field(
        default=False,
        description="True when AI synthesis failed/was rejected and verbatim backend evidence is shown instead.",
    )
    calculation_summary_text: str | None = Field(
        default=None,
        description="On COMBINED turns, the deterministic calculation summary kept separate from knowledge prose.",
    )
    knowledge_explanation_text: str | None = Field(
        default=None,
        description="On COMBINED turns, the grounded knowledge explanation to which knowledge citations apply.",
    )

    # --- Phase 6.2 Persisted Conversation & Transparent Personalization Fields ---
    conversation_id: uuid.UUID | None = Field(
        default=None,
        description="Persisted conversation UUID when this turn is stored in PostgreSQL.",
    )
    message_id: uuid.UUID | None = Field(
        default=None,
        description="Persisted assistant message UUID when stored in PostgreSQL.",
    )
    personalization_used: bool = Field(
        default=False,
        description="True when saved financial profile or goal context informed this turn.",
    )
    personalization_fields_used: list[str] = Field(
        default_factory=list,
        description="Minimal list of saved profile/goal field names applied to this turn.",
    )
    personalization_notice: str | None = Field(
        default=None,
        description="Explicit user-facing disclosure when saved profile/goal values were used.",
    )


class ErrorResponse(BaseModel):
    """Standardized error payload returned when validation or provider errors occur."""

    error: str = Field(
        ...,
        description="Short machine- or user-readable error summary.",
    )
    detail: str = Field(
        ...,
        description="Clean, sanitized explanation of what went wrong without leaking secrets.",
    )
