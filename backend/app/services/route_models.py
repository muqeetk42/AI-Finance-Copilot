"""Typed routing decisions and standalone coordinated query result schemas (Phase 4.4).

Defines deterministic, explainable routing outcomes across:
- `DIRECT_LLM`
- `FINANCIAL_TOOLS`
- `KNOWLEDGE_RETRIEVAL`
- `COMBINED`
- `CLARIFICATION_REQUIRED`
- `UNSUPPORTED_REQUEST`

Explicitly avoids presenting heuristic routing decisions as calibrated confidence
probabilities, and keeps deterministic calculator outputs strictly separate from
knowledge-base citations and AI-generated prose.
"""

from __future__ import annotations

from enum import Enum

from pydantic import BaseModel, ConfigDict, Field

from app.knowledge.grounding_models import (
    GroundedAnswerResult,
    GroundedRateLimitSnapshot,
    GroundedTokenUsage,
)
from app.knowledge.models import Jurisdiction
from app.knowledge.retrieval_models import RetrievalPolicy
from app.services.tool_orchestrator import ToolOrchestrationResult


class QueryRoute(str, Enum):
    """Supported deterministic routing destinations for Finance Copilot queries."""

    DIRECT_LLM = "direct_llm"
    FINANCIAL_TOOLS = "financial_tools"
    KNOWLEDGE_RETRIEVAL = "knowledge_retrieval"
    COMBINED = "combined"
    CLARIFICATION_REQUIRED = "clarification_required"
    UNSUPPORTED_REQUEST = "unsupported_request"


class RequiredCapability(str, Enum):
    """Explicit backend capabilities required to fulfill a routed query."""

    CONVERSATIONAL_LLM = "conversational_llm"
    DETERMINISTIC_CALCULATORS = "deterministic_calculators"
    KNOWLEDGE_RETRIEVAL = "knowledge_retrieval"
    GROUNDED_CITATIONS = "grounded_citations"
    NONE_DETERMINISTIC_RESPONSE = "none_deterministic_response"


class RoutingBudget(BaseModel):
    """Explicit application-enforced execution limits for the selected route."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    max_inference_requests: int = Field(
        ...,
        ge=0,
        le=2,
        description="Hard upper ceiling on LLM inference requests for this route (0, 1, or 2).",
    )
    max_tool_rounds: int = Field(
        default=0,
        ge=0,
        le=1,
        description="Maximum local calculator execution rounds allowed (0 or 1).",
    )
    max_tool_calls: int = Field(
        default=0,
        ge=0,
        le=3,
        description="Maximum registered calculator calls permitted within a round (0 to 3).",
    )
    allows_knowledge_retrieval: bool = Field(
        default=False,
        description="True only for KNOWLEDGE_RETRIEVAL and COMBINED routes.",
    )
    shared_budget_note: str | None = Field(
        default=None,
        description="Explains how the 2-inference ceiling is shared on COMBINED queries.",
    )


class RouteDecision(BaseModel):
    """Explainable deterministic routing decision emitted by `FinancialQueryRouter`."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    route: QueryRoute
    reason_code: str = Field(
        ...,
        min_length=3,
        description="Stable machine-readable rule identifier explaining why this route was selected.",
    )
    explanation: str = Field(
        ...,
        min_length=5,
        description="Human-readable explanation of the deterministic routing rationale.",
    )
    required_capabilities: list[RequiredCapability] = Field(..., min_length=1)
    detected_calculators: list[str] = Field(
        default_factory=list,
        description="Candidate registered calculator tool name(s) detected by rule inspection.",
    )
    jurisdiction_filter: Jurisdiction | None = Field(
        default=None,
        description="Explicitly stated user jurisdiction ('in' or 'us'); NEVER inferred from '$'/'₹' or assistant text.",
    )
    unsupported_jurisdiction_code: str | None = Field(
        default=None,
        description="Explicitly detected non-catalog country/regime (e.g., 'UK', 'Canada').",
    )
    requested_tax_or_financial_year: str | None = Field(
        default=None,
        description="Explicitly stated tax, financial, or assessment year (e.g., 'Tax Year 2025', 'AY 2026-27').",
    )
    missing_information: list[str] = Field(
        default_factory=list,
        description="Required jurisdiction, tax-year, or calculator fields missing from user context.",
    )
    ambiguity_indicators: list[str] = Field(
        default_factory=list,
        description="Detected ambiguities such as conflicting currencies or range-valued inputs.",
    )
    used_conversation_context: bool = Field(
        default=False,
        description="True when prior user turns supplied calculator/jurisdiction context for a follow-up.",
    )
    execution_budget: RoutingBudget
    subtasks: dict[str, str] = Field(
        default_factory=dict,
        description="For COMBINED queries, separable calculation_query and knowledge_query strings.",
    )
    routing_note: str = Field(
        default=(
            "Deterministic rule-based routing decision; NOT a calibrated confidence probability."
        )
    )


class RoutedQueryResult(BaseModel):
    """Structured result from standalone `FinancialQueryService` keeping all provenances distinct."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    question: str
    route_decision: RouteDecision
    final_response_text: str
    answer_is_ai_generated: bool
    execution_status: str = Field(
        ...,
        description=(
            "High-level outcome: 'completed', 'clarification_required', 'unsupported_request', "
            "'insufficient_evidence', 'partial_fallback', or 'error'."
        ),
    )
    policy_used: RetrievalPolicy = RetrievalPolicy.STRICT
    sources_human_approved: bool = Field(
        default=False,
        description=(
            "True ONLY when STRICT policy grounded the response exclusively with "
            "human-approved sources (document governance only, NOT factual certification)."
        ),
    )
    grounding_verification_status: str | None = Field(
        default=None,
        description="Explicit runtime grounding verification status when RAG ran.",
    )
    grounding_verification_issues: list[str] = Field(default_factory=list)
    calculator_verification_status: str | None = Field(
        default=None,
        description="Explicit deterministic calculator-explanation verification status.",
    )
    calculator_verification_issues: list[str] = Field(default_factory=list)
    approved_for_production_use: bool = False
    contains_unreviewed_preview_evidence: bool = False
    calculator_result: ToolOrchestrationResult | None = Field(
        default=None,
        description="Exact Decimal calculator orchestration result (kept separate from prose & citations).",
    )
    grounded_result: GroundedAnswerResult | None = Field(
        default=None,
        description="Grounded RAG result with backend-validated citations (kept separate from calculators).",
    )
    direct_llm_provider: str | None = None
    direct_llm_model_id: str | None = None
    direct_llm_is_mock: bool | None = None
    direct_llm_finish_reason: str | None = None
    direct_llm_was_truncated: bool = False
    direct_llm_rate_limit_info: GroundedRateLimitSnapshot | None = None
    total_inference_requests: int = Field(
        default=0,
        ge=0,
        le=2,
        description="Total LLM inference requests consumed across the entire routed turn (hard max 2).",
    )
    total_token_usage: GroundedTokenUsage = Field(default_factory=GroundedTokenUsage)
    total_latency_ms: float = Field(default=0.0, ge=0.0)
    governance_notices: list[str] = Field(default_factory=list)
    error_code: str | None = None
    error_message: str | None = None
