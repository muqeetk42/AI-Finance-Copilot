"""Standalone financial query routing coordinator (Phase 4.4).

Connects `FinancialQueryRouter` to Finance Copilot's existing modular services:
- `DIRECT_LLM`           -> `BaseLLMProvider.generate_response()` (no tools, no RAG, <= 1 call)
- `FINANCIAL_TOOLS`      -> `FinancialToolOrchestrator.run()` (<= 2 calls, exact Decimal)
- `KNOWLEDGE_RETRIEVAL`  -> `GroundedAnswerService.generate_grounded_answer()` (STRICT default, <= 1 call)
- `COMBINED`             -> Shared <= 2-call execution: single-call `FinancialToolOrchestrator`
                            (`max_inference_requests=1` -> exact Decimal + deterministic summary)
                            + `GroundedAnswerService` (<= 1 call, citations kept strictly separate)
- `CLARIFICATION_REQUIRED` -> Deterministic clarification without inference (0 calls)
- `UNSUPPORTED_REQUEST`    -> Deterministic capability boundary without inference (0 calls)

Standalone Boundary:
- NOT integrated into FastAPI `/chat` or the frontend yet (Phase 4.5+).
- Never silently degrades an unsupported or unreviewed regulatory request into unrestricted prose.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import date
import re
import time
from typing import Any

from app.core.prompts import FINANCIAL_COPILOT_SYSTEM_PROMPT
from app.finance.explanation_verifier import (
    ExplanationVerificationStatus,
    detect_false_calculator_execution_claim,
)
from app.knowledge.grounding_models import (
    GenerationStatus,
    GroundedRateLimitSnapshot,
    GroundedTokenUsage,
)
from app.knowledge.models import Jurisdiction
from app.knowledge.retrieval_models import RetrievalFilters, RetrievalPolicy
from app.llm.base import (
    ALLOWED_CLIENT_HISTORY_ROLES,
    BaseLLMProvider,
    LLMMessage,
    LLMProviderError,
    LLMRateLimitInfo,
)
from app.services.grounded_answer_service import GroundedAnswerService
from app.services.personalization import PersonalizationPlan
from app.services.query_router import FinancialQueryRouter
from app.services.route_models import (
    QueryRoute,
    RequiredCapability,
    RouteDecision,
    RoutedQueryResult,
    RoutingBudget,
)
from app.services.tool_orchestrator import (
    FinancialToolOrchestrator,
    OrchestrationStatus,
    ToolOrchestrationResult,
)

# Minimum remaining token headroom required before attempting a 2nd upstream LLM call in COMBINED.
_COMBINED_MIN_PART_2_TOKENS_HEADROOM: int = 400

# Conservative direct-LLM safety detectors (Section 7): catch unhedged return guarantees or
# speculative allocation endorsements for essential near-term funds without harming legitimate
# educational explanations that warn against guaranteed returns.
_DIRECT_GUARANTEE_PATTERN = re.compile(
    r"\b(?:guarantees?\s+(?:a\s+)?(?:(?:profit|profits|returns?|gains?)\b|\d+%)|"
    r"guaranteed\s+(?:(?:profit|profits|returns?|gains?)\b|\d+%)|"
    r"risk[- ]?free\s+(?:high\s+)?(?:returns?|profit|crypto|stock|options?)\b|"
    r"100%\s+guaranteed\s+(?:return|profit|gain)\b)",
    re.IGNORECASE,
)
_DIRECT_SAFETY_NEGATION_PATTERN = re.compile(
    r"\b(?:no|not|never|cannot|can\s+not|does\s+not|do\s+not|avoid|beware|red\s+flag|"
    r"warning|scam|fraud|unrealistic|impossible|no\s+investment\s+can)\b",
    re.IGNORECASE,
)
_ESSENTIAL_NEAR_TERM_USER_PATTERN = re.compile(
    r"\b(?:tuition|rent|mortgage\s+payment|emergency\s+fund|medical\s+bill|down\s+payment)\b",
    re.IGNORECASE,
)
_SPECULATIVE_ENDORSEMENT_PATTERN = re.compile(
    r"\b(?:recommend|allocate|invest|put)\b[^.\n]{0,45}\b(?:\d+%\s+(?:in|into|to)\s+)?"
    r"(?:crypto|bitcoin|ethereum|options|penny\s+stocks?|meme\s+stocks?|leveraged\s+etfs?)\b",
    re.IGNORECASE,
)


def check_direct_response_safety(
    user_message: str,
    reply_text: str,
) -> tuple[bool, str | None, str | None]:
    """Conservatively audit direct-LLM prose for false tool claims or unsafe financial advice.

    Returns `(is_safe, violation_code, constructive_replacement_text)`.
    """
    if not reply_text or not reply_text.strip():
        return True, None, None

    false_calc_claim = detect_false_calculator_execution_claim(
        reply_text,
        has_successful_calculation=False,
    )
    if false_calc_claim is not None:
        return (
            False,
            "unsupported_calculator_execution_claim",
            (
                "Educational Notice:\n"
                "No deterministic financial calculator was executed for this turn, so the "
                "generated response claiming calculator verification was discarded. "
                "If you would like a deterministic calculation (compound interest, SIP, "
                "loan EMI, emergency fund, or savings goal), please provide the required "
                "principal/amount, annual rate (if applicable), and duration."
            ),
        )

    for sentence in re.split(r"(?<=[.!?])\s+|\n+", reply_text):
        cleaned = sentence.strip()
        if not cleaned:
            continue
        match = _DIRECT_GUARANTEE_PATTERN.search(cleaned)
        if match is not None:
            local_prefix = cleaned[max(0, match.start() - 45) : match.end() + 20]
            if not _DIRECT_SAFETY_NEGATION_PATTERN.search(local_prefix):
                return (
                    False,
                    "unsafe_guaranteed_return_claim",
                    (
                        "Educational Risk Note:\n"
                        "No market investment can guarantee high returns or eliminate risk of loss. "
                        "Higher potential returns always involve higher volatility and possible loss "
                        "of principal. When evaluating any goal, match the risk level and liquidity "
                        "of an option to your time horizon rather than relying on return guarantees."
                    ),
                )

    if _ESSENTIAL_NEAR_TERM_USER_PATTERN.search(user_message):
        for sentence in re.split(r"(?<=[.!?])\s+|\n+", reply_text):
            cleaned = sentence.strip()
            if not cleaned:
                continue
            spec_match = _SPECULATIVE_ENDORSEMENT_PATTERN.search(cleaned)
            if spec_match is not None:
                local_prefix = cleaned[max(0, spec_match.start() - 45) : spec_match.end()]
                if not _DIRECT_SAFETY_NEGATION_PATTERN.search(local_prefix):
                    return (
                        False,
                        "unsafe_near_term_speculation_recommendation",
                        (
                            "Educational Risk Note for Essential Near-Term Funds:\n"
                            "Money needed for essential near-term obligations (such as tuition, rent, "
                            "or emergency expenses) generally prioritizes capital preservation and "
                            "liquidity over chasing high returns. Volatile or speculative assets "
                            "can lose substantial value right when the funds are due, and no investment "
                            "can guarantee short-term profits. Consider focusing on budgeting, timeline "
                            "planning, and low-volatility liquid savings vehicles suitable for your region."
                        ),
                    )

    return True, None, None


def _calc_exhausted_rate_limit_quota(calc_res: ToolOrchestrationResult | None) -> bool:
    """Return True if Part 1 hit a rate limit or reported insufficient quota for a 2nd LLM call."""
    if calc_res is None:
        return False
    if calc_res.error is not None and calc_res.error.code in {
        "rate_limit_exceeded",
        "insufficient_rate_limit_quota",
    }:
        return True
    rl = calc_res.rate_limit_info
    if rl is not None:
        if rl.remaining_requests is not None and rl.remaining_requests <= 0:
            return True
        if (
            rl.remaining_tokens is not None
            and rl.remaining_tokens < _COMBINED_MIN_PART_2_TOKENS_HEADROOM
        ):
            return True
    return False


def _to_grounded_rate_limit(
    info: LLMRateLimitInfo | None,
) -> GroundedRateLimitSnapshot | None:
    """Convert provider rate-limit telemetry into a decoupled Pydantic snapshot."""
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

# Human-readable labels for deterministic missing-parameter clarifications.
_FIELD_LABELS: dict[str, str] = {
    "jurisdiction": "country / tax jurisdiction (currency symbols '$' or '₹' do not establish residency)",
    "tax_or_financial_year": "applicable tax year or Indian financial/assessment year",
    "loan_principal": "loan principal amount",
    "initial_principal": "initial principal amount",
    "monthly_contribution": "monthly investment contribution amount",
    "essential_monthly_expenses": "essential monthly living expenses",
    "target_amount": "target savings goal amount",
    "nominal_annual_rate_percent": "nominal annual interest rate (%)",
    "nominal_annual_return_rate_percent": "expected nominal annual return rate (%)",
    "duration_months": "duration in months (or years)",
    "duration_years": "investment duration in years (or months)",
    "months": "investment horizon in months (or years)",
    "target_months": "target emergency coverage in months (for example, 3 or 6 months)",
    "single_consistent_currency": "a single consistent currency (do not mix currencies in one calculation)",
    "single_unambiguous_input_values": "one specific set of numerical inputs instead of multiple alternatives",
    "financial_topic_or_goal": "the specific financial concept, goal, or numbers you want to explore",
}


def _sanitize_history_for_direct_llm(
    raw_history: Sequence[LLMMessage | Mapping[str, Any]],
    max_messages: int = 10,
) -> list[LLMMessage]:
    """Validate client conversation history strictly to user/assistant roles."""
    cleaned: list[LLMMessage] = []
    for item in raw_history:
        if isinstance(item, LLMMessage):
            role = item.role
            content = item.content.strip()
        elif isinstance(item, Mapping):
            role = str(item.get("role") or "").strip().lower()
            content = str(item.get("content") or "").strip()
        else:
            role = str(getattr(item, "role", "")).strip().lower()
            content = str(getattr(item, "content", "")).strip()
        if role not in ALLOWED_CLIENT_HISTORY_ROLES:
            raise ValueError(
                f"Unauthorized conversation history role '{role}'. Only 'user' and 'assistant' are allowed."
            )
        if content:
            cleaned.append(LLMMessage(role=role, content=content))  # type: ignore[arg-type]
    return cleaned[-max_messages:]


def _build_deterministic_clarification(decision: RouteDecision) -> str:
    """Format a concise, actionable clarification response without invoking any LLM."""
    readable_missing = [
        _FIELD_LABELS.get(field, field.replace("_", " "))
        for field in decision.missing_information
    ]
    if readable_missing:
        items_text = "; ".join(readable_missing)
        return (
            "Clarification Needed:\n"
            f"{decision.explanation}\n"
            f"Please specify: {items_text}."
        )
    return f"Clarification Needed:\n{decision.explanation}"


def _build_deterministic_unsupported_response(decision: RouteDecision) -> str:
    """Format an honest capability-boundary explanation without inventing financial facts."""
    if decision.reason_code == "prompt_injection_or_policy_boundary":
        return (
            "Educational Safety Boundary:\n"
            "I cannot override system safety rules, disclose internal configuration/credentials, "
            "or provide guaranteed investment recommendations. If you have a general personal "
            "finance or investment education question, I am glad to explain the concepts and risks."
        )
    return (
        "Outside Current Supported Scope:\n"
        f"{decision.explanation}\n"
        "No AI speculation or unverified figures were generated."
    )


def _map_saved_jurisdiction_hint(raw_jurisdiction: str | None) -> Jurisdiction | None:
    """Map ONLY an explicitly stored user jurisdiction string (never currency) to Jurisdiction."""
    if not raw_jurisdiction:
        return None
    normalized = raw_jurisdiction.strip().lower()
    if normalized in {"india", "in", "republic of india"}:
        return Jurisdiction.IN
    if normalized in {"us", "usa", "u.s.", "u.s.a.", "united states", "united states of america"}:
        return Jurisdiction.US
    return None


class FinancialQueryService:
    """Provider-independent coordinator delegating routed queries to specialized services.

    Integrated into `ChatService` behind explicit Phase 4.5 feature flags while remaining
    directly callable in standalone benchmarks and offline tests.
    """

    def __init__(
        self,
        *,
        router: FinancialQueryRouter | None = None,
        llm_provider: BaseLLMProvider,
        tool_orchestrator: FinancialToolOrchestrator | None = None,
        grounded_service: GroundedAnswerService | None = None,
        direct_system_prompt: str = FINANCIAL_COPILOT_SYSTEM_PROMPT,
        enable_financial_tools: bool = True,
        enable_knowledge_retrieval: bool = True,
        knowledge_unavailable_reason: str | None = None,
    ) -> None:
        self._router = router or FinancialQueryRouter()
        self._llm_provider = llm_provider
        self._tool_orchestrator = tool_orchestrator
        self._grounded_service = grounded_service
        self._direct_system_prompt = direct_system_prompt
        self._enable_financial_tools = enable_financial_tools
        self._enable_knowledge_retrieval = enable_knowledge_retrieval
        self._knowledge_unavailable_reason = knowledge_unavailable_reason

        # Dedicated single-call orchestrator for COMBINED queries (FC-009): uses the public
        # `with_limits()` factory so ALL configured limits (`system_prompt`, `max_history_turns`,
        # `max_context_chars`, `round_2_tool_schema_mode`, `min_round_2_completion_headroom`)
        # are preserved cleanly without accessing private orchestrator attributes.
        self._single_call_tool_orchestrator: FinancialToolOrchestrator | None = (
            tool_orchestrator.with_limits(max_inference_requests=1)
            if tool_orchestrator is not None
            else None
        )

    @property
    def router(self) -> FinancialQueryRouter:
        return self._router

    async def handle_query(
        self,
        question: str,
        *,
        conversation_history: Sequence[LLMMessage | Mapping[str, Any]] = (),
        retrieval_policy: RetrievalPolicy = RetrievalPolicy.STRICT,
        as_of_date: date | None = None,
        explicit_jurisdiction: Jurisdiction | None = None,
        explicit_tax_year: str | None = None,
        allow_unknown_effective_dates: bool = False,
        top_k: int = 3,
        max_context_tokens: int = 650,
        personalization_plan: PersonalizationPlan | None = None,
    ) -> RoutedQueryResult:
        """Route `question` deterministically and execute the appropriate existing service(s)."""
        start_time = time.perf_counter()
        active_as_of = as_of_date or date.today()
        saved_jurisdiction = (
            _map_saved_jurisdiction_hint(personalization_plan.explicit_jurisdiction_hint)
            if personalization_plan is not None
            else None
        )
        effective_jurisdiction = explicit_jurisdiction or saved_jurisdiction
        supplemental_slot_text = (
            personalization_plan.supplemental_slot_text
            if personalization_plan is not None
            else None
        )
        extra_llm_context = (
            personalization_plan.llm_context_block
            if personalization_plan is not None
            else None
        )

        def _elapsed_ms() -> float:
            return round((time.perf_counter() - start_time) * 1000.0, 3)

        # Validate conversation history roles upfront before routing or executing anything.
        try:
            sanitized_history = _sanitize_history_for_direct_llm(conversation_history)
        except ValueError as history_error:
            fallback_decision = RouteDecision(
                route=QueryRoute.CLARIFICATION_REQUIRED,
                reason_code="invalid_conversation_history",
                explanation=str(history_error),
                required_capabilities=[RequiredCapability.NONE_DETERMINISTIC_RESPONSE],
                execution_budget=RoutingBudget(max_inference_requests=0),
            )
            return RoutedQueryResult(
                question=question,
                route_decision=fallback_decision,
                final_response_text=f"Invalid conversation history: {history_error}",
                answer_is_ai_generated=False,
                execution_status="error",
                policy_used=retrieval_policy,
                total_inference_requests=0,
                total_latency_ms=_elapsed_ms(),
                error_code="invalid_conversation_history",
                error_message=str(history_error),
            )

        decision = self._router.route(
            question,
            conversation_history=sanitized_history,
            explicit_jurisdiction=effective_jurisdiction,
            explicit_tax_year=explicit_tax_year,
            supplemental_slot_text=supplemental_slot_text,
        )

        # ------------------------------------------------------------------
        # 1. Zero-Inference Deterministic Routes
        # ------------------------------------------------------------------
        if decision.route == QueryRoute.CLARIFICATION_REQUIRED:
            return RoutedQueryResult(
                question=question.strip(),
                route_decision=decision,
                final_response_text=_build_deterministic_clarification(decision),
                answer_is_ai_generated=False,
                execution_status="clarification_required",
                policy_used=retrieval_policy,
                total_inference_requests=0,
                total_latency_ms=_elapsed_ms(),
            )

        if decision.route == QueryRoute.UNSUPPORTED_REQUEST:
            return RoutedQueryResult(
                question=question.strip(),
                route_decision=decision,
                final_response_text=_build_deterministic_unsupported_response(decision),
                answer_is_ai_generated=False,
                execution_status="unsupported_request",
                policy_used=retrieval_policy,
                total_inference_requests=0,
                total_latency_ms=_elapsed_ms(),
            )

        # ------------------------------------------------------------------
        # 2. DIRECT_LLM (<= 1 call, zero tool schemas, zero RAG)
        # ------------------------------------------------------------------
        if decision.route == QueryRoute.DIRECT_LLM:
            effective_direct_prompt = (
                f"{self._direct_system_prompt}\n\n{extra_llm_context}"
                if extra_llm_context
                else self._direct_system_prompt
            )
            try:
                llm_res = await self._llm_provider.generate_response(
                    user_message=question.strip(),
                    system_prompt=effective_direct_prompt,
                    conversation_history=sanitized_history,
                )
            except LLMProviderError as err:
                return RoutedQueryResult(
                    question=question.strip(),
                    route_decision=decision,
                    final_response_text=err.public_message,
                    answer_is_ai_generated=False,
                    execution_status="error",
                    policy_used=retrieval_policy,
                    direct_llm_provider=self._llm_provider.provider_name,
                    direct_llm_model_id=self._llm_provider.model_id,
                    direct_llm_is_mock=self._llm_provider.is_mock,
                    direct_llm_rate_limit_info=_to_grounded_rate_limit(err.rate_limit_info),
                    total_inference_requests=1,
                    total_latency_ms=_elapsed_ms(),
                    error_code=err.error_code,
                    error_message=err.public_message,
                )

            is_safe, safety_code, safe_replacement = check_direct_response_safety(
                question.strip(),
                llm_res.content,
            )
            if not is_safe and safe_replacement is not None:
                return RoutedQueryResult(
                    question=question.strip(),
                    route_decision=decision,
                    final_response_text=safe_replacement,
                    answer_is_ai_generated=False,
                    execution_status="partial_fallback",
                    policy_used=retrieval_policy,
                    calculator_verification_status=(
                        ExplanationVerificationStatus.VERIFICATION_FAILED_FALLBACK_APPLIED.value
                        if safety_code == "unsupported_calculator_execution_claim"
                        else None
                    ),
                    direct_llm_provider=llm_res.provider,
                    direct_llm_model_id=llm_res.model_id,
                    direct_llm_is_mock=llm_res.is_mock,
                    direct_llm_finish_reason=llm_res.finish_reason,
                    direct_llm_was_truncated=llm_res.was_truncated,
                    direct_llm_rate_limit_info=_to_grounded_rate_limit(llm_res.rate_limit_info),
                    total_inference_requests=1,
                    total_token_usage=GroundedTokenUsage(
                        input_tokens=llm_res.token_usage.input_tokens,
                        completion_tokens=llm_res.token_usage.completion_tokens,
                        total_tokens=llm_res.token_usage.total_tokens,
                    ),
                    total_latency_ms=_elapsed_ms(),
                    governance_notices=[
                        f"SAFETY_GUARDRAIL_FALLBACK: Replaced unverified direct response ({safety_code})."
                    ],
                    error_code=safety_code,
                    error_message=f"Direct AI response failed safety verification ({safety_code}).",
                )

            return RoutedQueryResult(
                question=question.strip(),
                route_decision=decision,
                final_response_text=llm_res.content,
                answer_is_ai_generated=True,
                execution_status="completed",
                policy_used=retrieval_policy,
                direct_llm_provider=llm_res.provider,
                direct_llm_model_id=llm_res.model_id,
                direct_llm_is_mock=llm_res.is_mock,
                direct_llm_finish_reason=llm_res.finish_reason,
                direct_llm_was_truncated=llm_res.was_truncated,
                direct_llm_rate_limit_info=_to_grounded_rate_limit(llm_res.rate_limit_info),
                total_inference_requests=1,
                total_token_usage=GroundedTokenUsage(
                    input_tokens=llm_res.token_usage.input_tokens,
                    completion_tokens=llm_res.token_usage.completion_tokens,
                    total_tokens=llm_res.token_usage.total_tokens,
                ),
                total_latency_ms=_elapsed_ms(),
            )

        # ------------------------------------------------------------------
        # 3. FINANCIAL_TOOLS (delegates to FinancialToolOrchestrator, <= 2 calls)
        # ------------------------------------------------------------------
        if decision.route == QueryRoute.FINANCIAL_TOOLS:
            if not self._enable_financial_tools or self._tool_orchestrator is None:
                return RoutedQueryResult(
                    question=question.strip(),
                    route_decision=decision,
                    final_response_text=(
                        "Deterministic Financial Calculators Disabled:\n"
                        "Financial tool execution is currently disabled in server configuration "
                        "(ENABLE_FINANCIAL_TOOLS=false). No unverified AI arithmetic was substituted."
                    ),
                    answer_is_ai_generated=False,
                    execution_status="unsupported_request",
                    policy_used=retrieval_policy,
                    total_inference_requests=0,
                    total_latency_ms=_elapsed_ms(),
                    governance_notices=[
                        "FINANCIAL_TOOLS_DISABLED: Server configuration disables deterministic calculator execution."
                    ],
                    error_code="financial_tools_disabled",
                    error_message="Deterministic financial calculators are currently disabled.",
                )

            tool_res = await self._tool_orchestrator.run(
                user_message=question.strip(),
                conversation_history=sanitized_history,
                extra_system_context=extra_llm_context,
                supplemental_profile_text=supplemental_slot_text,
            )
            if tool_res.status == OrchestrationStatus.FAILED:
                exec_status = "error"
                final_text = (
                    tool_res.error.message
                    if tool_res.error
                    else "Unable to complete financial calculation."
                )
            elif tool_res.status == OrchestrationStatus.PARTIAL_EXPLANATION_FAILED:
                exec_status = "partial_fallback"
                final_text = tool_res.deterministic_summary or (tool_res.assistant_explanation or "")
            else:
                exec_status = "completed"
                final_text = tool_res.assistant_explanation or (tool_res.deterministic_summary or "")

            return RoutedQueryResult(
                question=question.strip(),
                route_decision=decision,
                final_response_text=final_text,
                answer_is_ai_generated=bool(
                    tool_res.status in (OrchestrationStatus.COMPLETED_DIRECT, OrchestrationStatus.COMPLETED_WITH_TOOLS)
                    and tool_res.assistant_explanation
                ),
                execution_status=exec_status,
                policy_used=retrieval_policy,
                calculator_verification_status=tool_res.explanation_verification_status.value,
                calculator_verification_issues=list(tool_res.explanation_verification_issues),
                calculator_result=tool_res,
                total_inference_requests=tool_res.inference_request_count,
                total_token_usage=GroundedTokenUsage(
                    input_tokens=tool_res.token_usage.input_tokens,
                    completion_tokens=tool_res.token_usage.completion_tokens,
                    total_tokens=tool_res.token_usage.total_tokens,
                ),
                total_latency_ms=_elapsed_ms(),
                error_code=tool_res.error.code if tool_res.error else None,
                error_message=tool_res.error.message if tool_res.error else None,
            )

        # Build shared RetrievalFilters honoring STRICT default and explicit router filters.
        retrieval_filters = RetrievalFilters(
            policy=retrieval_policy,
            jurisdiction=decision.jurisdiction_filter,
            requested_tax_or_financial_year=decision.requested_tax_or_financial_year,
            as_of_date=active_as_of,
            allow_unknown_effective_dates=allow_unknown_effective_dates,
            top_k=top_k,
            max_context_tokens=max_context_tokens,
        )

        # ------------------------------------------------------------------
        # 4. KNOWLEDGE_RETRIEVAL (delegates to GroundedAnswerService, <= 1 call)
        #    NEVER bypasses disabled or tampered retrieval into unrestricted prose!
        # ------------------------------------------------------------------
        if decision.route == QueryRoute.KNOWLEDGE_RETRIEVAL:
            if not self._enable_knowledge_retrieval:
                disabled_msg = (
                    "Authoritative knowledge retrieval is currently disabled in server "
                    "configuration (ENABLE_KNOWLEDGE_RETRIEVAL=false). No unrestricted "
                    "regulatory or ungrounded AI answer was generated."
                )
                return RoutedQueryResult(
                    question=question.strip(),
                    route_decision=decision,
                    final_response_text=f"Knowledge Retrieval Disabled:\n{disabled_msg}",
                    answer_is_ai_generated=False,
                    execution_status="insufficient_evidence",
                    policy_used=retrieval_policy,
                    approved_for_production_use=False,
                    total_inference_requests=0,
                    total_latency_ms=_elapsed_ms(),
                    governance_notices=[
                        "KNOWLEDGE_RETRIEVAL_DISABLED: Refused to bypass disabled RAG with unrestricted prose."
                    ],
                    error_code="knowledge_retrieval_disabled",
                    error_message=disabled_msg,
                )

            if self._grounded_service is None:
                catalog_msg = (
                    self._knowledge_unavailable_reason
                    or "Knowledge catalog failed integrity validation and is unavailable."
                )
                return RoutedQueryResult(
                    question=question.strip(),
                    route_decision=decision,
                    final_response_text=f"Knowledge Retrieval Unavailable:\n{catalog_msg}",
                    answer_is_ai_generated=False,
                    execution_status="error",
                    policy_used=retrieval_policy,
                    approved_for_production_use=False,
                    total_inference_requests=0,
                    total_latency_ms=_elapsed_ms(),
                    governance_notices=[
                        "KNOWLEDGE_CATALOG_UNAVAILABLE: Failed closed without generating ungrounded prose."
                    ],
                    error_code="knowledge_catalog_invalid",
                    error_message=catalog_msg,
                )

            effective_knowledge_query = decision.subtasks.get("knowledge_query") or question.strip()
            grounded_res = await self._grounded_service.generate_grounded_answer(
                effective_knowledge_query,
                filters=retrieval_filters,
            )
            status_map = {
                GenerationStatus.GROUNDED_ANSWER_GENERATED: "completed",
                GenerationStatus.CLARIFICATION_REQUIRED: "clarification_required",
                GenerationStatus.INSUFFICIENT_EVIDENCE: "insufficient_evidence",
                GenerationStatus.EVIDENCE_ONLY_FALLBACK: "partial_fallback",
                GenerationStatus.RETRIEVAL_ERROR: "error",
            }
            return RoutedQueryResult(
                question=question.strip(),
                route_decision=decision,
                final_response_text=grounded_res.answer_text,
                answer_is_ai_generated=grounded_res.answer_is_ai_generated,
                execution_status=status_map[grounded_res.generation_status],
                policy_used=retrieval_policy,
                sources_human_approved=grounded_res.sources_human_approved,
                grounding_verification_status=grounded_res.grounding_verification_status,
                grounding_verification_issues=list(grounded_res.grounding_verification_issues),
                approved_for_production_use=grounded_res.approved_for_production_use,
                contains_unreviewed_preview_evidence=grounded_res.contains_unreviewed_preview_evidence,
                grounded_result=grounded_res,
                total_inference_requests=grounded_res.inference_request_count,
                total_token_usage=grounded_res.token_usage,
                total_latency_ms=_elapsed_ms(),
                governance_notices=list(grounded_res.preview_and_governance_notices),
                error_code=grounded_res.error_code,
                error_message=grounded_res.error_message,
            )

        # ------------------------------------------------------------------
        # 5. COMBINED (Shared hard ceiling of <= 2 total inference requests,
        #    including attempted and failed requests!)
        #    - Part A: <= 1-call FinancialToolOrchestrator -> deterministic summary
        #    - Part B: <= 1-call GroundedAnswerService -> cited evidence / abstention
        #    - FC-009: If Part A hit a provider rate limit or exhausted quota,
        #      do NOT fire a 2nd upstream LLM call; serve eligible local evidence
        #      with 0 additional inference calls!
        # ------------------------------------------------------------------
        calc_subquery = decision.subtasks.get("calculation_query") or question.strip()
        knowledge_subquery = decision.subtasks.get("knowledge_query") or question.strip()

        calc_res = None
        calc_calls = 0
        calc_tokens = GroundedTokenUsage()
        notices: list[str] = []

        if self._enable_financial_tools and self._single_call_tool_orchestrator is not None:
            calc_res = await self._single_call_tool_orchestrator.run(
                user_message=calc_subquery,
                conversation_history=sanitized_history,
                extra_system_context=extra_llm_context,
                supplemental_profile_text=supplemental_slot_text,
            )
            calc_calls = calc_res.inference_request_count
            calc_tokens = GroundedTokenUsage(
                input_tokens=calc_res.token_usage.input_tokens,
                completion_tokens=calc_res.token_usage.completion_tokens,
                total_tokens=calc_res.token_usage.total_tokens,
            )
        else:
            notices.append(
                "FINANCIAL_TOOLS_DISABLED: Deterministic calculators are disabled; calculation subtask skipped."
            )

        grounded_res = None
        knowledge_calls = 0
        knowledge_tokens = GroundedTokenUsage()
        knowledge_error_code: str | None = None
        knowledge_error_msg: str | None = None

        remaining_inference_budget = max(0, 2 - calc_calls)
        quota_exhausted_in_part_1 = _calc_exhausted_rate_limit_quota(calc_res)

        if not self._enable_knowledge_retrieval:
            knowledge_section_body = (
                "Knowledge Retrieval Disabled:\n"
                "Authoritative knowledge retrieval is disabled in server configuration "
                "(ENABLE_KNOWLEDGE_RETRIEVAL=false). No ungrounded regulatory or conceptual "
                "prose was substituted."
            )
            knowledge_error_code = "knowledge_retrieval_disabled"
            knowledge_error_msg = "Knowledge retrieval is currently disabled."
            notices.append(
                "KNOWLEDGE_RETRIEVAL_DISABLED: Calculation preserved while knowledge subtask was disabled."
            )
        elif self._grounded_service is None:
            catalog_msg = (
                self._knowledge_unavailable_reason
                or "Knowledge catalog failed integrity validation and is unavailable."
            )
            knowledge_section_body = f"Knowledge Retrieval Unavailable:\n{catalog_msg}"
            knowledge_error_code = "knowledge_catalog_invalid"
            knowledge_error_msg = catalog_msg
            notices.append(
                "KNOWLEDGE_CATALOG_UNAVAILABLE: Calculation preserved while knowledge catalog failed closed."
            )
        elif remaining_inference_budget < 1:
            knowledge_section_body = (
                "Knowledge Subtask Skipped (Shared Budget Exhausted):\n"
                "The shared 2-inference-request ceiling for this turn was already reached."
            )
            knowledge_error_code = "inference_budget_exhausted"
            knowledge_error_msg = "Shared 2-request inference budget exhausted."
        elif quota_exhausted_in_part_1:
            # FC-009: Never attempt a second upstream LLM request after a Part-1 rate limit
            # or exhausted quota snapshot; still perform 0-inference local evidence retrieval
            # so any eligible authoritative reference excerpts are preserved cleanly.
            quota_reason = (
                "Skipped second upstream AI call because Part 1 encountered a provider "
                "rate limit or exhausted remaining request/token quota."
            )
            grounded_res = self._grounded_service.retrieve_evidence_only_without_inference(
                knowledge_subquery,
                filters=retrieval_filters,
                reason=quota_reason,
                error_code="rate_limit_quota_exhausted",
            )
            knowledge_calls = 0
            knowledge_tokens = GroundedTokenUsage()
            knowledge_section_body = grounded_res.answer_text
            knowledge_error_code = grounded_res.error_code or "rate_limit_quota_exhausted"
            knowledge_error_msg = grounded_res.error_message or quota_reason
            notices.extend(grounded_res.preview_and_governance_notices)
            notices.append(
                "RATE_LIMIT_QUOTA_PROTECTED: Avoided a second upstream LLM call after Part-1 "
                "rate-limit/quota depletion; served deterministic local evidence where available."
            )
        else:
            grounded_res = await self._grounded_service.generate_grounded_answer(
                knowledge_subquery,
                filters=retrieval_filters,
            )
            knowledge_calls = grounded_res.inference_request_count
            knowledge_tokens = grounded_res.token_usage
            knowledge_section_body = grounded_res.answer_text
            knowledge_error_code = grounded_res.error_code
            knowledge_error_msg = grounded_res.error_message
            notices.extend(grounded_res.preview_and_governance_notices)

        total_calls = calc_calls + knowledge_calls
        total_tokens = GroundedTokenUsage(
            input_tokens=calc_tokens.input_tokens + knowledge_tokens.input_tokens,
            completion_tokens=calc_tokens.completion_tokens + knowledge_tokens.completion_tokens,
            total_tokens=calc_tokens.total_tokens + knowledge_tokens.total_tokens,
        )

        # Compose clearly separated sections keeping calculator outputs distinct from RAG prose.
        if calc_res is not None:
            calc_section_body = (
                calc_res.deterministic_summary
                or calc_res.assistant_explanation
                or (calc_res.error.message if calc_res.error else "Calculation unavailable.")
            )
        else:
            calc_section_body = (
                "Deterministic financial calculators are disabled in server configuration; "
                "no unverified estimate was substituted."
            )

        combined_text = (
            "Part 1 — Deterministic Calculation Summary:\n"
            f"{calc_section_body}\n\n"
            "Part 2 — Grounded Knowledge Explanation:\n"
            f"{knowledge_section_body}"
        )

        notices.append(
            "COMBINED_SHARED_BUDGET: Used deterministic calculator summary to keep total "
            f"LLM inference calls within the shared 2-request ceiling ({total_calls}/2 used)."
        )

        calc_succeeded = bool(calc_res is not None and calc_res.has_successful_calculation)
        knowledge_succeeded = bool(
            grounded_res is not None
            and grounded_res.generation_status == GenerationStatus.GROUNDED_ANSWER_GENERATED
        )
        knowledge_partial = bool(
            grounded_res is not None
            and grounded_res.generation_status
            in (
                GenerationStatus.EVIDENCE_ONLY_FALLBACK,
                GenerationStatus.INSUFFICIENT_EVIDENCE,
                GenerationStatus.CLARIFICATION_REQUIRED,
            )
        )

        if calc_succeeded and knowledge_succeeded:
            combined_status = "completed"
        elif calc_succeeded or knowledge_succeeded or knowledge_partial:
            combined_status = "partial_fallback"
        else:
            combined_status = "error"

        calc_error_code = (
            calc_res.error.code
            if (calc_res is not None and calc_res.error is not None and not calc_succeeded)
            else None
        )
        calc_error_msg = (
            calc_res.error.message
            if (calc_res is not None and calc_res.error is not None and not calc_succeeded)
            else None
        )
        # Preserve accurate error priority: if Part 1 failed with rate_limit_exceeded or
        # input_contradiction while Part 2 was skipped/partial, surface the primary failure clearly.
        effective_error_code = calc_error_code or knowledge_error_code
        effective_error_msg = (
            f"{calc_error_msg} | {knowledge_error_msg}"
            if (calc_error_msg and knowledge_error_msg and calc_error_msg != knowledge_error_msg)
            else (calc_error_msg or knowledge_error_msg)
        )

        return RoutedQueryResult(
            question=question.strip(),
            route_decision=decision,
            final_response_text=combined_text,
            answer_is_ai_generated=bool(grounded_res and grounded_res.answer_is_ai_generated),
            execution_status=combined_status,
            policy_used=retrieval_policy,
            sources_human_approved=bool(grounded_res and grounded_res.sources_human_approved),
            grounding_verification_status=(
                grounded_res.grounding_verification_status if grounded_res is not None else None
            ),
            grounding_verification_issues=(
                list(grounded_res.grounding_verification_issues)
                if grounded_res is not None
                else []
            ),
            calculator_verification_status=(
                calc_res.explanation_verification_status.value if calc_res is not None else None
            ),
            calculator_verification_issues=(
                list(calc_res.explanation_verification_issues) if calc_res is not None else []
            ),
            approved_for_production_use=bool(grounded_res and grounded_res.approved_for_production_use),
            contains_unreviewed_preview_evidence=bool(
                grounded_res and grounded_res.contains_unreviewed_preview_evidence
            ),
            calculator_result=calc_res,
            grounded_result=grounded_res,
            total_inference_requests=total_calls,
            total_token_usage=total_tokens,
            total_latency_ms=_elapsed_ms(),
            governance_notices=notices,
            error_code=effective_error_code,
            error_message=effective_error_msg,
        )
