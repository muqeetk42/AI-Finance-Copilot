"""Chat orchestration service connecting validated multi-turn requests to the LLM, tools, and RAG.

Design principles (Phase 4.5):
- Keeps HTTP routes completely decoupled from provider SDKs, tool registries,
  query routing, knowledge retrieval, context windowing, and system prompts.
- Preserves exact Phase 3.4B behaviour by default (`ENABLE_INTELLIGENT_ROUTING=false`,
  `ENABLE_KNOWLEDGE_RETRIEVAL=false`).
- When `ENABLE_INTELLIGENT_ROUTING=true`, delegates through `FinancialQueryService`
  reusing the single application-scoped `BaseLLMProvider` (zero duplicate Groq clients),
  enforcing server-side `KNOWLEDGE_RETRIEVAL_POLICY` (`strict` default; preview blocked
  in production), and keeping deterministic `calculations` strictly separate from
  backend-validated `knowledge_citations`.
- Fails closed on tampered/corrupted knowledge catalogs without crashing `/health` or
  non-knowledge routes, and never bypasses disabled/ineligible retrieval into unrestricted
  regulatory LLM prose.
- Never silently falls back from Groq to mock.
"""

import asyncio
from collections.abc import Callable, Sequence
from datetime import date, datetime, timezone
import logging
from pathlib import Path

from app.core.config import (
    FINANCIAL_SAFETY_DISCLAIMER,
    ApplicationSettings,
    application_settings,
)
from app.core.prompts import (
    FINANCIAL_COPILOT_GROUNDED_SYSTEM_PROMPT,
    FINANCIAL_COPILOT_SYSTEM_PROMPT,
    FINANCIAL_COPILOT_TOOL_SYSTEM_PROMPT,
)
from app.knowledge.catalog import DEFAULT_KNOWLEDGE_DATA_DIR, KnowledgeCatalog
from app.knowledge.grounding_models import (
    BuiltEvidenceContext,
    EvidenceContextConfig,
    EvidenceSourceRecord,
    GenerationStatus,
    GroundedRateLimitSnapshot,
    ValidatedCitation,
)
from app.knowledge.loader import KnowledgeBaseLoadError
from app.knowledge.retrieval import LocalKnowledgeRetriever
from app.knowledge.retrieval_models import RetrievalPolicy
from app.llm.base import (
    BaseLLMProvider,
    LLMAuthenticationError,
    LLMConfigurationError,
    LLMEmptyResponseError,
    LLMMessage,
    LLMModelUnavailableError,
    LLMNetworkError,
    LLMProviderError,
    LLMRateLimitError,
    LLMRateLimitInfo,
    LLMTimeoutError,
    LLMToolCallError,
    LLMUnexpectedError,
)
from app.llm.factory import create_llm_provider
from app.schemas.chat import (
    ChatCalculationItem,
    ChatKnowledgeCitation,
    ChatResponse,
    ConversationHistoryMessage,
    ExplanationSource,
    ExplanationStatus,
    HealthResponse,
    KnowledgePolicyLiteral,
    QueryRouteLiteral,
    TokenUsageResponse,
)
from app.services.financial_query_service import (
    FinancialQueryService,
    check_direct_response_safety,
)
from app.services.grounded_answer_service import GroundedAnswerService
from app.services.personalization import PersonalizationPlan
from app.services.quota_service import QuotaEnforcedLLMProvider, SharedQuotaService
from app.services.query_router import FinancialQueryRouter
from app.services.route_models import QueryRoute, RoutedQueryResult
from app.services.tool_orchestrator import (
    ExecutedToolCallRecord,
    FinancialToolOrchestrator,
    OrchestrationErrorDetail,
    OrchestrationStatus,
    RateLimitSnapshot,
    ToolOrchestrationResult,
)
from app.tools.dispatcher import ToolDispatcher
from app.tools.models import ToolExecutionStatus
from app.tools.registry import ToolRegistry

logger = logging.getLogger("finance_copilot.service.chat")

# Clear user-facing warning attached whenever `finish_reason == "length"`.
TRUNCATION_NOTICE_TEXT: str = (
    "This response reached the maximum completion length and may be incomplete. "
    "Try asking a narrower follow-up question for any remaining details."
)


def _format_metadata_date(value: date | str) -> str:
    """Serialize metadata date or sentinel literal consistently as a string."""
    return value.isoformat() if isinstance(value, date) else str(value)


def _to_chat_calculation_item(record: ExecutedToolCallRecord) -> ChatCalculationItem:
    """Convert an orchestrator tool-call record into the public API calculation schema."""
    execution = record.execution
    return ChatCalculationItem(
        tool_call_id=record.tool_call_id,
        tool_name=record.tool_name,
        status=execution.status,
        source=execution.source,
        validated_inputs=execution.validated_inputs,
        result=execution.result,
        assumptions=list(execution.assumptions),
        rounding_convention=execution.rounding_convention,
        currency=execution.currency,
        input_validation=execution.input_validation,
        error=execution.error,
    )


def _validated_citation_to_schema(citation: ValidatedCitation) -> ChatKnowledgeCitation:
    """Convert a backend-validated citation record into the public ChatKnowledgeCitation schema."""
    return ChatKnowledgeCitation(
        source_id=citation.source_id,
        document_id=citation.document_id,
        document_title=citation.document_title,
        document_version=citation.document_version,
        chunk_id=citation.chunk_id,
        publisher=citation.publisher,
        canonical_source_url=citation.canonical_source_url,
        heading=citation.heading,
        section_path=list(citation.section_path),
        start_line=citation.start_line,
        end_line=citation.end_line,
        source_location=citation.source_location,
        jurisdiction=citation.jurisdiction.value,
        applicable_tax_or_financial_year=citation.applicable_tax_or_financial_year,
        publication_date=_format_metadata_date(citation.publication_date),
        last_updated_date=_format_metadata_date(citation.last_updated_date),
        retrieval_date=_format_metadata_date(citation.retrieval_date),
        effective_from=_format_metadata_date(citation.effective_from),
        effective_until=_format_metadata_date(citation.effective_until),
        review_status=citation.review_status.value,
        applicability_status=citation.applicability_status.value,
        is_historical=citation.is_historical,
        is_preview_unreviewed=citation.is_preview_unreviewed,
        freshness_warning=citation.freshness_warning,
        citation_count_in_answer=citation.citation_count_in_answer,
        is_cited=True,
        excerpt=None,
    )


def _evidence_record_to_schema(
    record: EvidenceSourceRecord,
    *,
    cited_counts: dict[str, int],
    include_excerpt: bool,
) -> ChatKnowledgeCitation:
    """Convert a retrieved backend evidence record into the public ChatKnowledgeCitation schema."""
    count = cited_counts.get(record.source_id, 0)
    excerpt_text: str | None = None
    if include_excerpt:
        raw_excerpt = record.evidence_text.strip()
        excerpt_text = (
            raw_excerpt[:357].rstrip() + "..." if len(raw_excerpt) > 360 else raw_excerpt
        )
    return ChatKnowledgeCitation(
        source_id=record.source_id,
        document_id=record.document_id,
        document_title=record.document_title,
        document_version=record.document_version,
        chunk_id=record.chunk_id,
        publisher=record.publisher,
        canonical_source_url=record.canonical_source_url,
        heading=record.heading,
        section_path=list(record.section_path),
        start_line=record.start_line,
        end_line=record.end_line,
        source_location=record.source_location,
        jurisdiction=record.jurisdiction.value,
        applicable_tax_or_financial_year=record.applicable_tax_or_financial_year,
        publication_date=_format_metadata_date(record.publication_date),
        last_updated_date=_format_metadata_date(record.last_updated_date),
        retrieval_date=_format_metadata_date(record.retrieval_date),
        effective_from=_format_metadata_date(record.effective_from),
        effective_until=_format_metadata_date(record.effective_until),
        review_status=record.review_status.value,
        applicability_status=record.applicability_status.value,
        is_historical=record.is_historical,
        is_preview_unreviewed=record.is_preview_unreviewed,
        freshness_warning=record.freshness_warning,
        citation_count_in_answer=count,
        is_cited=count > 0,
        excerpt=excerpt_text,
    )


def _grounded_rate_limit_to_api(
    snapshot: GroundedRateLimitSnapshot | None,
) -> RateLimitSnapshot | None:
    """Translate decoupled grounded rate-limit metadata to the public RateLimitSnapshot schema."""
    if snapshot is None:
        return None
    return RateLimitSnapshot(
        limit_requests=snapshot.limit_requests,
        remaining_requests=snapshot.remaining_requests,
        limit_tokens=snapshot.limit_tokens,
        remaining_tokens=snapshot.remaining_tokens,
        reset_requests_seconds=snapshot.reset_requests_seconds,
        reset_tokens_seconds=snapshot.reset_tokens_seconds,
        retry_after_seconds=snapshot.retry_after_seconds,
    )


def _snapshot_to_llm_rate_limit_info(
    snapshot: RateLimitSnapshot | GroundedRateLimitSnapshot | None,
) -> LLMRateLimitInfo | None:
    """Convert an orchestration or grounded rate-limit snapshot back to LLMRateLimitInfo (FC-016)."""
    if snapshot is None:
        return None
    return LLMRateLimitInfo(
        limit_requests=snapshot.limit_requests,
        remaining_requests=snapshot.remaining_requests,
        limit_tokens=snapshot.limit_tokens,
        remaining_tokens=snapshot.remaining_tokens,
        reset_requests_seconds=snapshot.reset_requests_seconds,
        reset_tokens_seconds=snapshot.reset_tokens_seconds,
        retry_after_seconds=snapshot.retry_after_seconds,
    )


def _raise_provider_error_by_code(
    code: str,
    message: str,
    *,
    rate_limit_info: LLMRateLimitInfo | None = None,
) -> None:
    """Re-raise sanitized upstream provider errors with exact HTTP 429/502/503/504 status mapping."""
    if code == "authentication_error":
        raise LLMAuthenticationError(message)
    if code == "configuration_error":
        raise LLMConfigurationError(message)
    if code == "quota_service_unavailable":
        raise LLMProviderError(
            message,
            http_status_code=503,
            error_title="Service Unavailable",
            error_code="quota_service_unavailable",
        )
    if code == "rate_limit_exceeded":
        raise LLMRateLimitError(message, rate_limit_info=rate_limit_info)
    if code == "request_timeout":
        raise LLMTimeoutError(message)
    if code == "network_error":
        raise LLMNetworkError(message)
    if code == "model_unavailable":
        raise LLMModelUnavailableError(message)
    if code == "empty_response":
        raise LLMEmptyResponseError(message)
    if code in {
        "tool_call_error",
        "provider_schema_rejected",
        "provider_tool_use_failed",
        "malformed_tool_call_response",
        "unexpected_tool_calls_disabled",
    }:
        raise LLMToolCallError(message, error_code=code)
    raise LLMUnexpectedError(message)


def _raise_provider_error_from_round_1_failure(
    error_detail: OrchestrationErrorDetail,
    *,
    rate_limit_snapshot: RateLimitSnapshot | None = None,
) -> None:
    """Re-raise sanitized Round-1 upstream provider errors with exact HTTP status mapping."""
    _raise_provider_error_by_code(
        error_detail.code,
        error_detail.message,
        rate_limit_info=_snapshot_to_llm_rate_limit_info(rate_limit_snapshot),
    )


# Provider error codes eligible for HTTP 429/502/503/504 propagation when no deterministic fallback exists.
_UPSTREAM_PROVIDER_ERROR_CODES: frozenset[str] = frozenset(
    {
        "authentication_error",
        "configuration_error",
        "quota_service_unavailable",
        "rate_limit_exceeded",
        "request_timeout",
        "network_error",
        "model_unavailable",
        "empty_response",
        "unexpected_provider_error",
        "tool_call_error",
        "provider_schema_rejected",
        "provider_tool_use_failed",
        "malformed_tool_call_response",
    }
)


class ChatService:
    """Provider-agnostic multi-turn chat service with optional tools, routing, and local RAG."""

    def __init__(
        self,
        *,
        settings: ApplicationSettings | None = None,
        llm_provider: BaseLLMProvider | None = None,
        tool_registry: ToolRegistry | None = None,
        tool_dispatcher: ToolDispatcher | None = None,
        knowledge_retriever: LocalKnowledgeRetriever | None = None,
        knowledge_data_dir: Path | None = None,
        query_router: FinancialQueryRouter | None = None,
        as_of_date: date | None = None,
        evidence_context_config: EvidenceContextConfig | None = None,
        on_evidence_context_built: Callable[[BuiltEvidenceContext], None] | None = None,
        quota_service: SharedQuotaService | None = None,
    ) -> None:
        self._settings: ApplicationSettings = settings or application_settings
        self._quota_service: SharedQuotaService | None = quota_service
        self._llm_provider: BaseLLMProvider | None = (
            self._wrap_provider_with_quota(llm_provider) if llm_provider is not None else None
        )
        self._tool_registry: ToolRegistry | None = tool_registry
        self._tool_dispatcher: ToolDispatcher | None = tool_dispatcher
        self._knowledge_retriever: LocalKnowledgeRetriever | None = knowledge_retriever
        self._knowledge_data_dir: Path = knowledge_data_dir or DEFAULT_KNOWLEDGE_DATA_DIR
        self._knowledge_load_error: str | None = None
        self._knowledge_init_attempted: bool = knowledge_retriever is not None
        self._query_router: FinancialQueryRouter | None = query_router
        self._as_of_date: date | None = as_of_date
        self._evidence_context_config: EvidenceContextConfig | None = evidence_context_config
        self._on_evidence_context_built: Callable[[BuiltEvidenceContext], None] | None = (
            on_evidence_context_built
        )
        self._tool_orchestrator: FinancialToolOrchestrator | None = None
        self._grounded_service: GroundedAnswerService | None = None
        self._query_service: FinancialQueryService | None = None
        self._knowledge_init_lock: asyncio.Lock | None = None

    def _wrap_provider_with_quota(self, provider: BaseLLMProvider) -> BaseLLMProvider:
        """Wrap an LLM provider once with SharedQuotaService when active."""
        if self._quota_service is None or isinstance(provider, QuotaEnforcedLLMProvider):
            return provider
        return QuotaEnforcedLLMProvider(
            delegate=provider,
            quota_service=self._quota_service,
        )

    def attach_quota_service(self, quota_service: SharedQuotaService) -> None:
        """Attach a PostgreSQL SharedQuotaService after construction (idempotent)."""
        if self._quota_service is quota_service:
            return
        self._quota_service = quota_service
        if self._llm_provider is not None and not isinstance(
            self._llm_provider, QuotaEnforcedLLMProvider
        ):
            self._llm_provider = QuotaEnforcedLLMProvider(
                delegate=self._llm_provider,
                quota_service=quota_service,
            )
            # Reset lazily cached orchestrators so they reference the quota-enforced provider.
            self._tool_orchestrator = None
            self._grounded_service = None
            self._query_service = None

    def _get_or_create_provider(self) -> BaseLLMProvider:
        """Return the active provider, creating it strictly from config if not yet built."""
        if self._llm_provider is None:
            # Never silently fall back to MockLLMProvider if Groq config is missing/invalid.
            raw_provider = create_llm_provider(self._settings)
            self._llm_provider = self._wrap_provider_with_quota(raw_provider)
        return self._llm_provider

    def _get_or_create_tool_orchestrator(self) -> FinancialToolOrchestrator:
        """Lazily initialize the bounded `FinancialToolOrchestrator` sharing the active provider."""
        if self._tool_orchestrator is None:
            provider = self._get_or_create_provider()
            self._tool_orchestrator = FinancialToolOrchestrator(
                llm_provider=provider,
                tool_registry=self._tool_registry,
                tool_dispatcher=self._tool_dispatcher,
                system_prompt=FINANCIAL_COPILOT_TOOL_SYSTEM_PROMPT,
                max_history_turns=self._settings.llm_max_history_turns,
                max_context_chars=self._settings.llm_max_context_chars,
                round_2_tool_schema_mode="invoked_only",
            )
        return self._tool_orchestrator

    def _get_or_create_knowledge_retriever(self) -> LocalKnowledgeRetriever | None:
        """Lazily load and validate the local financial knowledge catalog (failing closed on tamper)."""
        if self._knowledge_retriever is not None:
            return self._knowledge_retriever
        if self._knowledge_init_attempted:
            return None

        try:
            catalog = KnowledgeCatalog.from_directory(
                self._knowledge_data_dir,
                as_of_date=self._as_of_date or date.today(),
                strict=True,
            )
            self._knowledge_retriever = LocalKnowledgeRetriever(catalog)
            return self._knowledge_retriever
        except (KnowledgeBaseLoadError, OSError, ValueError) as exc:
            # Fail closed on tampered/corrupted catalogs without crashing `/health` or calculators.
            logger.warning(
                "Knowledge catalog validation failed closed (type=%s).",
                type(exc).__name__,
            )
            self._knowledge_load_error = (
                "The local financial knowledge catalog failed integrity validation "
                "(checksum, manifest, or schema error) and is temporarily unavailable."
            )
            return None
        finally:
            self._knowledge_init_attempted = True

    async def _ensure_knowledge_retriever_loaded_async(self) -> None:
        """Load the local knowledge catalog on a worker thread once without blocking FastAPI (FC-022).

        Concurrent requests must wait on `_knowledge_init_lock` whenever initialization is in
        flight so no caller observes a partially initialized state before `to_thread` finishes.
        """
        if not self._settings.effective_knowledge_retrieval_enabled:
            return
        if self._knowledge_retriever is not None:
            return
        if self._knowledge_init_lock is None:
            self._knowledge_init_lock = asyncio.Lock()
        async with self._knowledge_init_lock:
            if self._knowledge_retriever is not None or self._knowledge_init_attempted:
                return
            await asyncio.to_thread(self._get_or_create_knowledge_retriever)

    def _get_or_create_grounded_service(self) -> GroundedAnswerService | None:
        """Lazily initialize `GroundedAnswerService` sharing the active provider (no duplicate clients)."""
        if not self._settings.effective_knowledge_retrieval_enabled:
            return None
        if self._grounded_service is not None:
            return self._grounded_service

        retriever = self._get_or_create_knowledge_retriever()
        if retriever is None:
            return None

        provider = self._get_or_create_provider()
        self._grounded_service = GroundedAnswerService(
            retriever=retriever,
            llm_provider=provider,
            context_config=self._evidence_context_config,
            system_prompt=FINANCIAL_COPILOT_GROUNDED_SYSTEM_PROMPT,
            on_evidence_context_built=self._on_evidence_context_built,
        )
        return self._grounded_service

    def _get_or_create_query_service(self) -> FinancialQueryService:
        """Lazily initialize `FinancialQueryService` sharing the single app-scoped provider."""
        if self._query_service is None:
            provider = self._get_or_create_provider()
            orchestrator = (
                self._get_or_create_tool_orchestrator()
                if self._settings.enable_financial_tools
                else None
            )
            grounded_service = self._get_or_create_grounded_service()
            self._query_service = FinancialQueryService(
                router=self._query_router or FinancialQueryRouter(),
                llm_provider=provider,
                tool_orchestrator=orchestrator,
                grounded_service=grounded_service,
                direct_system_prompt=FINANCIAL_COPILOT_SYSTEM_PROMPT,
                enable_financial_tools=self._settings.enable_financial_tools,
                enable_knowledge_retrieval=self._settings.enable_knowledge_retrieval,
                knowledge_unavailable_reason=self._knowledge_load_error,
            )
        return self._query_service

    def prepare_context_history(
        self,
        *,
        user_message: str,
        raw_history: Sequence[ConversationHistoryMessage],
    ) -> list[LLMMessage]:
        """Trim, deduplicate, and sanitize prior conversation history in chronological order.

        Steps:
        1. Normalize and keep only `user` and `assistant` messages with non-empty text.
        2. Avoid duplicating the latest user prompt if the client included it at the tail.
        3. Walk backwards from newest to oldest, retaining messages only while both
           `llm_max_history_messages` (2 per turn) and `llm_max_context_chars` budgets allow.
        4. Reverse retained messages back into strict chronological order (oldest -> newest).
        """
        max_history_messages = self._settings.llm_max_history_messages
        max_context_chars = self._settings.llm_max_context_chars

        if max_history_messages <= 0 or not raw_history:
            return []

        # Step 1: Convert validated schema items to immutable `LLMMessage` objects.
        # Defensive orphan-turn guard (FC-013): if two consecutive `user` messages appear
        # without an intervening `assistant` reply (e.g., an aborted/failed exchange from a
        # custom client), drop the earlier orphaned `user` message so stale amounts/currencies
        # cannot contaminate unrelated follow-ups.
        cleaned_history: list[LLMMessage] = []
        for item in raw_history:
            if item.role not in ("user", "assistant"):
                continue
            cleaned_text = item.content.strip()
            if not cleaned_text:
                continue
            if item.role == "user" and cleaned_history and cleaned_history[-1].role == "user":
                cleaned_history.pop()
            cleaned_history.append(LLMMessage(role=item.role, content=cleaned_text))

        # Step 2: Deduplicate if the final history entry repeats the latest user message.
        cleaned_latest_user_message = user_message.strip()
        while (
            cleaned_history
            and cleaned_history[-1].role == "user"
            and cleaned_history[-1].content == cleaned_latest_user_message
        ):
            cleaned_history.pop()

        # Step 3: Enforce turn count and total character ceiling, dropping oldest items first.
        remaining_char_budget = max(0, max_context_chars - len(cleaned_latest_user_message))
        retained_newest_first: list[LLMMessage] = []
        accumulated_chars = 0

        for candidate_message in reversed(cleaned_history):
            if len(retained_newest_first) >= max_history_messages:
                break
            candidate_length = len(candidate_message.content)
            if accumulated_chars + candidate_length > remaining_char_budget:
                break
            retained_newest_first.append(candidate_message)
            accumulated_chars += candidate_length

        # Step 4: Restore strict chronological order (oldest retained -> newest retained).
        retained_newest_first.reverse()
        return retained_newest_first

    def get_health_status(self) -> HealthResponse:
        """Report server status, live LLM readiness, and financial tool feature flag state."""
        if self._llm_provider is not None:
            active_provider = self._llm_provider.provider_name
            active_model = self._llm_provider.model_id
            live_llm_ready = not self._llm_provider.is_mock
        else:
            active_provider = self._settings.llm_provider
            if active_provider == "groq":
                active_model = self._settings.groq_model or None
                live_llm_ready = bool(
                    self._settings.has_valid_groq_api_key and self._settings.groq_model
                )
            elif active_provider == "mock":
                active_model = "mock-offline-v1"
                live_llm_ready = False
            else:
                active_model = None
                live_llm_ready = False

        policy_literal: KnowledgePolicyLiteral = (
            "development_preview"
            if self._settings.knowledge_retrieval_policy == "development_preview"
            else "strict"
        )
        return HealthResponse(
            status="ok",
            service=self._settings.application_name,
            phase=self._settings.current_phase,
            llm_connected=live_llm_ready,
            llm_provider=active_provider,
            model=active_model,
            financial_tools_enabled=self._settings.enable_financial_tools,
            intelligent_routing_enabled=self._settings.enable_intelligent_routing,
            knowledge_retrieval_enabled=self._settings.effective_knowledge_retrieval_enabled,
            knowledge_retrieval_policy=policy_literal,
            database_configured=self._settings.database_configured,
            shared_quota_enabled=bool(
                self._quota_service is not None and self._quota_service.is_active
            ),
            public_registration_enabled=self._settings.allow_public_registration,
        )

    def _map_orchestration_to_chat_response(
        self,
        *,
        orchestration: ToolOrchestrationResult,
        context_messages_used: int,
        user_message: str = "",
    ) -> ChatResponse:
        """Translate `ToolOrchestrationResult` into backward-compatible `ChatResponse`."""
        successful_items = [
            _to_chat_calculation_item(record)
            for record in orchestration.successful_calculations
        ]
        failed_items = [
            _to_chat_calculation_item(record)
            for record in orchestration.tool_executions
            if record.execution.status == ToolExecutionStatus.ERROR
        ]

        # Re-raise pure upstream Round-1 provider errors (429/502/503/504) before any tool ran.
        if (
            orchestration.status == OrchestrationStatus.FAILED
            and orchestration.error is not None
            and orchestration.error.stage == "round_1_inference"
            and orchestration.error.code != "truncated_tool_call_response"
        ):
            _raise_provider_error_from_round_1_failure(
                orchestration.error,
                rate_limit_snapshot=orchestration.rate_limit_info,
            )

        explanation_status: ExplanationStatus
        explanation_source: ExplanationSource
        explanation_notice: str | None = None
        truncation_notice: str | None = (
            TRUNCATION_NOTICE_TEXT if orchestration.was_truncated else None
        )
        reply_text: str

        if orchestration.is_mock and orchestration.status not in (
            OrchestrationStatus.PARTIAL_EXPLANATION_FAILED,
            OrchestrationStatus.FAILED,
        ):
            explanation_status = "mock"
            explanation_source = "mock"
            reply_text = orchestration.assistant_explanation or ""

        elif orchestration.status == OrchestrationStatus.PARTIAL_EXPLANATION_FAILED:
            # Calculator succeeded, but Round-2 AI explanation failed or lacked quota.
            explanation_status = "deterministic_fallback"
            explanation_source = "deterministic_formatter"
            reply_text = orchestration.deterministic_summary or ""
            explanation_notice = (
                orchestration.error.message
                if orchestration.error is not None
                else (
                    "Deterministic financial calculation(s) succeeded, but the AI explanation "
                    "could not be generated. Showing a deterministic calculator summary instead."
                )
            )

        elif orchestration.status == OrchestrationStatus.FAILED:
            # All calculator calls failed or tool-call contract failed — never substitute AI math.
            explanation_status = "failed"
            explanation_source = "none"
            failure_reason = (
                orchestration.error.message
                if orchestration.error is not None
                else "The requested financial calculation could not be completed."
            )
            explanation_notice = failure_reason
            reply_text = (
                f"{failure_reason} No unverified estimate was substituted. "
                "Please verify your numbers or provide all required details and try again."
            )

        elif orchestration.was_truncated:
            explanation_status = "ai_truncated"
            explanation_source = "llm"
            reply_text = orchestration.assistant_explanation or ""
            if successful_items:
                explanation_notice = (
                    "The AI explanation reached the completion length limit and may be incomplete. "
                    "Complete deterministic calculator results and a deterministic summary are "
                    "included alongside this response."
                )
            elif failed_items:
                explanation_notice = (
                    "One or more requested calculations could not be completed; see failure details."
                )

        else:
            explanation_status = "ai_generated"
            explanation_source = "llm"
            reply_text = orchestration.assistant_explanation or ""
            if failed_items:
                explanation_notice = (
                    f"{len(failed_items)} requested calculation(s) could not be completed and "
                    "were not replaced with unverified arithmetic."
                )

        # Legacy Path-A safety parity (FC-011): ensure direct no-tool replies never bypass
        # guaranteed-return or essential near-term speculation safety verification.
        if (
            orchestration.status == OrchestrationStatus.COMPLETED_DIRECT
            and not successful_items
            and not orchestration.is_mock
            and reply_text
        ):
            is_safe, safety_code, safe_replacement = check_direct_response_safety(
                user_message,
                reply_text,
            )
            if not is_safe and safe_replacement is not None:
                reply_text = safe_replacement
                explanation_status = "deterministic_fallback"
                explanation_source = "deterministic_router"
                explanation_notice = (
                    f"Direct AI response failed safety verification ({safety_code}); "
                    "replaced with a conservative educational notice."
                )

        return ChatResponse(
            reply=reply_text,
            is_mock=orchestration.is_mock,
            disclaimer=FINANCIAL_SAFETY_DISCLAIMER,
            timestamp=datetime.now(timezone.utc),
            provider=orchestration.provider,
            model=orchestration.model_id,
            finish_reason=orchestration.finish_reason,
            was_truncated=orchestration.was_truncated,
            truncation_notice=truncation_notice,
            latency_seconds=orchestration.total_latency_seconds,
            usage=TokenUsageResponse(
                input_tokens=orchestration.token_usage.input_tokens,
                completion_tokens=orchestration.token_usage.completion_tokens,
                total_tokens=orchestration.token_usage.total_tokens,
            ),
            context_messages_used=context_messages_used,
            tools_enabled=True,
            orchestration_status=orchestration.status.value,
            calculations=successful_items,
            failed_tool_calls=failed_items,
            explanation_status=explanation_status,
            explanation_source=explanation_source,
            explanation_notice=explanation_notice,
            explanation_is_verified=False,
            inputs_are_verified=False,
            deterministic_summary=orchestration.deterministic_summary,
            inference_request_count=orchestration.inference_request_count,
            tool_rounds_executed=orchestration.tool_rounds_executed,
            rate_limit_info=orchestration.rate_limit_info,
            calculator_verification_status=orchestration.explanation_verification_status.value,
            calculator_verification_issues=list(orchestration.explanation_verification_issues),
        )

    def _map_routed_result_to_chat_response(
        self,
        *,
        routed: RoutedQueryResult,
        context_messages_used: int,
    ) -> ChatResponse:
        """Translate a `RoutedQueryResult` from `FinancialQueryService` into `ChatResponse`."""
        decision = routed.route_decision
        route_literal: QueryRouteLiteral = decision.route.value  # type: ignore[assignment]
        policy_literal: KnowledgePolicyLiteral = (
            "development_preview"
            if routed.policy_used == RetrievalPolicy.DEVELOPMENT_PREVIEW
            else "strict"
        )

        # 1. Re-raise pure upstream provider errors when no deterministic fallback exists.
        if (
            decision.route == QueryRoute.DIRECT_LLM
            and routed.execution_status == "error"
            and routed.error_code in _UPSTREAM_PROVIDER_ERROR_CODES
        ):
            _raise_provider_error_by_code(
                routed.error_code,
                routed.error_message or "Upstream AI service error.",
                rate_limit_info=_snapshot_to_llm_rate_limit_info(
                    routed.direct_llm_rate_limit_info
                ),
            )

        calc_res = routed.calculator_result
        grounded_res = routed.grounded_result

        if (
            decision.route == QueryRoute.FINANCIAL_TOOLS
            and calc_res is not None
            and calc_res.status == OrchestrationStatus.FAILED
            and calc_res.error is not None
            and calc_res.error.stage == "round_1_inference"
            and calc_res.error.code != "truncated_tool_call_response"
        ):
            _raise_provider_error_from_round_1_failure(
                calc_res.error,
                rate_limit_snapshot=calc_res.rate_limit_info,
            )

        # 2. Extract deterministic calculator items strictly separate from knowledge evidence.
        successful_calcs = (
            [_to_chat_calculation_item(rec) for rec in calc_res.successful_calculations]
            if calc_res is not None
            else []
        )
        failed_calcs = (
            [
                _to_chat_calculation_item(rec)
                for rec in calc_res.tool_executions
                if rec.execution.status == ToolExecutionStatus.ERROR
            ]
            if calc_res is not None
            else []
        )

        # 3. Extract backend-validated citations and retrieved evidence strictly separate from calculators.
        knowledge_citations: list[ChatKnowledgeCitation] = []
        retrieved_evidence_sources: list[ChatKnowledgeCitation] = []
        retrieved_source_ids: list[str] = []
        cited_source_ids: list[str] = []
        citation_validation_status: str | None = None
        retrieval_status: str | None = None
        generation_status: str | None = None
        evidence_jurisdictions: list[str] = []
        evidence_applicable_dates: list[dict[str, str]] = []
        contains_historical = False
        is_evidence_only_fallback = False

        if grounded_res is not None:
            retrieval_status = grounded_res.retrieval_status.value
            generation_status = grounded_res.generation_status.value
            citation_validation_status = grounded_res.citation_validation.status.value
            retrieved_source_ids = list(grounded_res.citation_validation.retrieved_source_ids)
            cited_source_ids = list(grounded_res.citation_validation.cited_source_ids)
            contains_historical = grounded_res.contains_historical_evidence
            is_evidence_only_fallback = (
                grounded_res.generation_status == GenerationStatus.EVIDENCE_ONLY_FALLBACK
            )
            evidence_jurisdictions = [j.value for j in grounded_res.jurisdictions_in_evidence]
            evidence_applicable_dates = list(grounded_res.applicable_dates_and_years)

            cited_counts = {
                c.source_id: c.citation_count_in_answer
                for c in grounded_res.validated_citations
            }
            knowledge_citations = [
                _validated_citation_to_schema(c) for c in grounded_res.validated_citations
            ]
            retrieved_evidence_sources = [
                _evidence_record_to_schema(
                    rec,
                    cited_counts=cited_counts,
                    include_excerpt=is_evidence_only_fallback,
                )
                for rec in grounded_res.retrieved_evidence
            ]
        elif routed.error_code == "knowledge_catalog_invalid":
            retrieval_status = "retrieval_error"
            generation_status = "retrieval_error"
        elif routed.error_code == "knowledge_retrieval_disabled":
            retrieval_status = "insufficient_evidence"
            generation_status = "insufficient_evidence"

        # 4. Determine active provider/model/mock/truncation/rate-limit metadata.
        provider_name = (
            routed.direct_llm_provider
            or (calc_res.provider if calc_res is not None else None)
            or (grounded_res.provider if grounded_res is not None else None)
            or (self._llm_provider.provider_name if self._llm_provider is not None else self._settings.llm_provider)
        )
        model_id = (
            routed.direct_llm_model_id
            or (calc_res.model_id if calc_res is not None else None)
            or (grounded_res.model_id if grounded_res is not None else None)
            or (self._llm_provider.model_id if self._llm_provider is not None else None)
        )
        is_mock_response = bool(
            routed.direct_llm_is_mock
            if routed.direct_llm_is_mock is not None
            else (
                calc_res.is_mock
                if calc_res is not None
                else (
                    grounded_res.is_mock
                    if (grounded_res is not None and grounded_res.is_mock is not None)
                    else (
                        self._llm_provider.is_mock
                        if self._llm_provider is not None
                        else (self._settings.llm_provider == "mock")
                    )
                )
            )
        )
        # Zero-inference deterministic router responses are deterministic backend output, not mock LLM prose.
        if routed.total_inference_requests == 0 and not routed.answer_is_ai_generated:
            is_mock_response = False

        finish_reason = (
            routed.direct_llm_finish_reason
            or (grounded_res.finish_reason if grounded_res is not None else None)
            or (calc_res.finish_reason if calc_res is not None else None)
        )
        was_truncated = bool(
            routed.direct_llm_was_truncated
            or (calc_res.was_truncated if calc_res is not None else False)
            or (grounded_res.was_truncated if grounded_res is not None else False)
        )
        truncation_notice = TRUNCATION_NOTICE_TEXT if was_truncated else None

        rate_limit_info: RateLimitSnapshot | None = None
        if grounded_res is not None and grounded_res.rate_limit_info is not None:
            rate_limit_info = _grounded_rate_limit_to_api(grounded_res.rate_limit_info)
        elif calc_res is not None and calc_res.rate_limit_info is not None:
            rate_limit_info = calc_res.rate_limit_info
        elif routed.direct_llm_rate_limit_info is not None:
            rate_limit_info = _grounded_rate_limit_to_api(routed.direct_llm_rate_limit_info)

        # 5. Map lifecycle statuses, clarification/limitation fields, and separate COMBINED text.
        explanation_status: ExplanationStatus
        explanation_source: ExplanationSource
        explanation_notice: str | None = None
        missing_info_fields = list(decision.missing_information)
        clarification_reason: str | None = None
        knowledge_limitation_reason: str | None = None
        orchestration_status: str = routed.execution_status
        calculation_summary_text: str | None = None
        knowledge_explanation_text: str | None = None

        if decision.route == QueryRoute.CLARIFICATION_REQUIRED:
            explanation_status = "clarification_required"
            explanation_source = "deterministic_router"
            clarification_reason = decision.explanation
            orchestration_status = "clarification_required"

        elif decision.route == QueryRoute.UNSUPPORTED_REQUEST:
            explanation_status = "unsupported_request"
            explanation_source = "deterministic_router"
            knowledge_limitation_reason = decision.explanation
            orchestration_status = "unsupported_request"

        elif decision.route == QueryRoute.DIRECT_LLM:
            orchestration_status = "completed_direct"
            if routed.execution_status == "partial_fallback":
                explanation_status = "deterministic_fallback"
                explanation_source = "deterministic_router"
                explanation_notice = routed.error_message
            elif is_mock_response:
                explanation_status = "mock"
                explanation_source = "mock"
            elif was_truncated:
                explanation_status = "ai_truncated"
                explanation_source = "llm"
            else:
                explanation_status = "ai_generated"
                explanation_source = "llm"

        elif decision.route == QueryRoute.FINANCIAL_TOOLS:
            if calc_res is None:
                explanation_status = "unsupported_request"
                explanation_source = "deterministic_router"
                knowledge_limitation_reason = routed.error_message
                orchestration_status = "tools_disabled"
            else:
                orchestration_status = calc_res.status.value
                if calc_res.is_mock:
                    explanation_status = "mock"
                    explanation_source = "mock"
                elif calc_res.status == OrchestrationStatus.PARTIAL_EXPLANATION_FAILED:
                    explanation_status = "deterministic_fallback"
                    explanation_source = "deterministic_formatter"
                    explanation_notice = (
                        calc_res.error.message
                        if calc_res.error is not None
                        else "Deterministic calculation succeeded; showing deterministic summary."
                    )
                elif calc_res.status == OrchestrationStatus.FAILED:
                    explanation_status = "failed"
                    explanation_source = "none"
                    explanation_notice = calc_res.error.message if calc_res.error else None
                elif was_truncated:
                    explanation_status = "ai_truncated"
                    explanation_source = "llm"
                    if successful_calcs:
                        explanation_notice = (
                            "The AI explanation reached the completion length limit and may be incomplete. "
                            "Complete deterministic calculator results are preserved above."
                        )
                else:
                    explanation_status = "ai_generated"
                    explanation_source = "llm"
                    if failed_calcs:
                        explanation_notice = (
                            f"{len(failed_calcs)} requested calculation(s) could not be completed "
                            "and were not replaced with unverified arithmetic."
                        )

        elif decision.route == QueryRoute.KNOWLEDGE_RETRIEVAL:
            if grounded_res is None:
                if routed.error_code == "knowledge_retrieval_disabled":
                    explanation_status = "insufficient_evidence"
                    explanation_source = "deterministic_router"
                    knowledge_limitation_reason = routed.error_message
                    orchestration_status = "knowledge_disabled"
                else:
                    explanation_status = "failed"
                    explanation_source = "none"
                    knowledge_limitation_reason = routed.error_message
                    explanation_notice = routed.error_message
                    orchestration_status = "retrieval_error"
            elif grounded_res.generation_status == GenerationStatus.CLARIFICATION_REQUIRED:
                explanation_status = "clarification_required"
                explanation_source = "deterministic_router"
                clarification_reason = grounded_res.clarification_reason
                missing_info_fields = list(grounded_res.missing_information_fields)
                orchestration_status = "clarification_required"
            elif grounded_res.generation_status == GenerationStatus.INSUFFICIENT_EVIDENCE:
                explanation_status = "insufficient_evidence"
                explanation_source = "deterministic_router"
                knowledge_limitation_reason = grounded_res.insufficient_evidence_reason
                orchestration_status = "insufficient_evidence"
            elif grounded_res.generation_status == GenerationStatus.EVIDENCE_ONLY_FALLBACK:
                explanation_status = "evidence_only_fallback"
                explanation_source = "knowledge_fallback"
                explanation_notice = grounded_res.error_message
                knowledge_limitation_reason = grounded_res.error_message
                orchestration_status = "evidence_only_fallback"
            elif grounded_res.generation_status == GenerationStatus.RETRIEVAL_ERROR:
                explanation_status = "failed"
                explanation_source = "none"
                explanation_notice = grounded_res.error_message
                knowledge_limitation_reason = grounded_res.error_message
                orchestration_status = "retrieval_error"
            else:
                orchestration_status = "grounded_answer_generated"
                explanation_status = "mock" if is_mock_response else "ai_generated"
                explanation_source = "mock" if is_mock_response else "llm"

        else:
            # QueryRoute.COMBINED: keep calculation summary & knowledge explanation cleanly separated!
            orchestration_status = f"combined_{routed.execution_status}"
            if calc_res is not None:
                calculation_summary_text = (
                    calc_res.deterministic_summary
                    or calc_res.assistant_explanation
                    or (calc_res.error.message if calc_res.error else None)
                )
            else:
                calculation_summary_text = (
                    "Deterministic financial calculators are disabled in server configuration."
                )

            if grounded_res is not None:
                knowledge_explanation_text = grounded_res.answer_text
                if grounded_res.generation_status == GenerationStatus.INSUFFICIENT_EVIDENCE:
                    knowledge_limitation_reason = grounded_res.insufficient_evidence_reason
                elif grounded_res.generation_status == GenerationStatus.EVIDENCE_ONLY_FALLBACK:
                    knowledge_limitation_reason = grounded_res.error_message
                    explanation_notice = (
                        "Deterministic calculation result is preserved; knowledge explanation "
                        f"fell back to verbatim retrieved evidence ({grounded_res.error_message})."
                    )
                elif grounded_res.generation_status == GenerationStatus.CLARIFICATION_REQUIRED:
                    clarification_reason = grounded_res.clarification_reason
                    missing_info_fields = list(grounded_res.missing_information_fields)
                elif grounded_res.generation_status == GenerationStatus.RETRIEVAL_ERROR:
                    knowledge_limitation_reason = grounded_res.error_message
            else:
                knowledge_limitation_reason = routed.error_message
                knowledge_explanation_text = (
                    routed.error_message or "Knowledge subtask unavailable."
                )

            if routed.execution_status == "completed":
                explanation_status = "mock" if is_mock_response else "ai_generated"
                explanation_source = "mock" if is_mock_response else "llm"
            elif (
                grounded_res is not None
                and grounded_res.generation_status == GenerationStatus.GROUNDED_ANSWER_GENERATED
            ):
                # Knowledge subtask succeeded while calculation subtask failed or was disabled.
                explanation_status = "mock" if is_mock_response else "ai_generated"
                explanation_source = "mock" if is_mock_response else "llm"
                if not explanation_notice:
                    calc_issue = (
                        calc_res.error.message
                        if (calc_res is not None and calc_res.error is not None)
                        else "The calculation subtask was unavailable."
                    )
                    explanation_notice = (
                        f"{calc_issue} The grounded knowledge explanation succeeded and is shown below."
                    )
            elif is_evidence_only_fallback:
                explanation_status = "evidence_only_fallback"
                explanation_source = "knowledge_fallback"
            elif successful_calcs:
                explanation_status = "deterministic_fallback"
                explanation_source = "deterministic_formatter"
                if not explanation_notice and knowledge_limitation_reason:
                    explanation_notice = (
                        "Deterministic calculation succeeded and is preserved above, while "
                        f"grounded knowledge evidence was unavailable: {knowledge_limitation_reason}"
                    )
            else:
                explanation_status = "failed"
                explanation_source = "none"
                explanation_notice = routed.error_message

        # Merge governance notices cleanly (plus non-dev preview block notice if triggered).
        merged_notices = list(routed.governance_notices)
        if self._settings.preview_policy_blocked_in_production:
            merged_notices.append(
                "PRODUCTION_PREVIEW_BLOCKED: KNOWLEDGE_RETRIEVAL_POLICY='development_preview' "
                "was ignored outside permitted local development/test environments; enforced 'strict' policy."
            )

        return ChatResponse(
            reply=routed.final_response_text,
            is_mock=is_mock_response,
            disclaimer=FINANCIAL_SAFETY_DISCLAIMER,
            timestamp=datetime.now(timezone.utc),
            provider=provider_name,
            model=model_id,
            finish_reason=finish_reason,
            was_truncated=was_truncated,
            truncation_notice=truncation_notice,
            latency_seconds=round(routed.total_latency_ms / 1000.0, 3),
            usage=TokenUsageResponse(
                input_tokens=routed.total_token_usage.input_tokens,
                completion_tokens=routed.total_token_usage.completion_tokens,
                total_tokens=routed.total_token_usage.total_tokens,
            ),
            context_messages_used=context_messages_used,
            tools_enabled=self._settings.enable_financial_tools,
            orchestration_status=orchestration_status,
            calculations=successful_calcs,
            failed_tool_calls=failed_calcs,
            explanation_status=explanation_status,
            explanation_source=explanation_source,
            explanation_notice=explanation_notice,
            explanation_is_verified=False,
            inputs_are_verified=False,
            deterministic_summary=calc_res.deterministic_summary if calc_res is not None else None,
            inference_request_count=routed.total_inference_requests,
            tool_rounds_executed=calc_res.tool_rounds_executed if calc_res is not None else 0,
            rate_limit_info=rate_limit_info,
            intelligent_routing_enabled=True,
            knowledge_retrieval_enabled=self._settings.enable_knowledge_retrieval,
            query_route=route_literal,
            routing_reason_code=decision.reason_code,
            retrieval_policy=policy_literal,
            retrieval_status=retrieval_status,
            generation_status=generation_status,
            knowledge_citations=knowledge_citations,
            retrieved_evidence_sources=retrieved_evidence_sources,
            retrieved_source_ids=retrieved_source_ids,
            cited_source_ids=cited_source_ids,
            citation_validation_status=citation_validation_status,
            citations_verify_factual_accuracy=False,
            evidence_jurisdictions=evidence_jurisdictions,
            evidence_applicable_dates=evidence_applicable_dates,
            knowledge_notices=merged_notices,
            contains_unreviewed_preview_evidence=routed.contains_unreviewed_preview_evidence,
            contains_historical_evidence=contains_historical,
            sources_human_approved=routed.sources_human_approved,
            grounding_verification_status=routed.grounding_verification_status,
            grounding_verification_issues=list(routed.grounding_verification_issues),
            calculator_verification_status=routed.calculator_verification_status,
            calculator_verification_issues=list(routed.calculator_verification_issues),
            approved_for_production_use=routed.approved_for_production_use,
            missing_information_fields=missing_info_fields,
            clarification_reason=clarification_reason,
            knowledge_limitation_reason=knowledge_limitation_reason,
            is_evidence_only_fallback=is_evidence_only_fallback,
            calculation_summary_text=calculation_summary_text,
            knowledge_explanation_text=knowledge_explanation_text,
        )

    @staticmethod
    def _attach_personalization_metadata(
        response: ChatResponse,
        personalization_plan: PersonalizationPlan | None,
    ) -> ChatResponse:
        """Attach transparent personalization provenance without modifying calculator/RAG outputs."""
        if personalization_plan is None or not personalization_plan.used:
            return response
        return response.model_copy(
            update={
                "personalization_used": True,
                "personalization_fields_used": list(personalization_plan.fields_used),
                "personalization_notice": personalization_plan.disclosure_notice,
            }
        )

    def _build_deterministic_personalization_response(
        self,
        *,
        reply_text: str,
        personalization_plan: PersonalizationPlan,
        context_messages_used: int,
        is_clarification: bool,
    ) -> ChatResponse:
        """Return a zero-inference deterministic response for personalization clarification or cashflow."""
        active_policy: KnowledgePolicyLiteral = (
            "development_preview"
            if self._settings.knowledge_retrieval_policy == "development_preview"
            else "strict"
        )
        return ChatResponse(
            reply=reply_text,
            is_mock=self._settings.llm_provider == "mock",
            disclaimer=FINANCIAL_SAFETY_DISCLAIMER,
            timestamp=datetime.now(timezone.utc),
            provider=self._settings.llm_provider,
            model=self._settings.groq_model if self._settings.llm_provider == "groq" else "mock-offline-v1",
            finish_reason="stop",
            was_truncated=False,
            truncation_notice=None,
            latency_seconds=0.0,
            usage=TokenUsageResponse(input_tokens=0, completion_tokens=0, total_tokens=0),
            context_messages_used=context_messages_used,
            tools_enabled=self._settings.enable_financial_tools,
            orchestration_status=(
                "clarification_required" if is_clarification else "completed_deterministic_personalization"
            ),
            calculations=[],
            failed_tool_calls=[],
            explanation_status="clarification_required" if is_clarification else "deterministic_fallback",
            explanation_source="deterministic_router",
            explanation_notice=None,
            explanation_is_verified=False,
            inputs_are_verified=False,
            deterministic_summary=None if is_clarification else reply_text,
            inference_request_count=0,
            tool_rounds_executed=0,
            rate_limit_info=None,
            intelligent_routing_enabled=self._settings.enable_intelligent_routing,
            knowledge_retrieval_enabled=self._settings.effective_knowledge_retrieval_enabled,
            query_route="clarification_required" if is_clarification else "direct_llm",
            routing_reason_code=(
                "personalization_missing_or_conflicting_inputs"
                if is_clarification
                else "deterministic_profile_cashflow_breakdown"
            ),
            retrieval_policy=active_policy,
            missing_information_fields=(
                list(personalization_plan.missing_fields) if is_clarification else []
            ),
            clarification_reason=(
                "Saved financial profile context contained conflicting currency or unknown fields."
                if is_clarification
                else None
            ),
            personalization_used=personalization_plan.used,
            personalization_fields_used=list(personalization_plan.fields_used),
            personalization_notice=personalization_plan.disclosure_notice,
        )

    async def generate_chat_response(
        self,
        user_message: str,
        conversation_history: Sequence[ConversationHistoryMessage] = (),
        *,
        personalization_plan: PersonalizationPlan | None = None,
    ) -> ChatResponse:
        """Generate a validated ChatResponse using bounded multi-turn context, routing, tools, or RAG."""
        prepared_history = self.prepare_context_history(
            user_message=user_message,
            raw_history=conversation_history,
        )

        # Deterministic zero-LLM short-circuits for missing/conflicting saved profile data
        # or exact net monthly cash-flow subtraction without double-counting debt.
        if personalization_plan is not None:
            if personalization_plan.conflict_or_missing_clarification is not None:
                return self._build_deterministic_personalization_response(
                    reply_text=personalization_plan.conflict_or_missing_clarification,
                    personalization_plan=personalization_plan,
                    context_messages_used=len(prepared_history),
                    is_clarification=True,
                )
            if personalization_plan.deterministic_cashflow_reply is not None:
                return self._build_deterministic_personalization_response(
                    reply_text=personalization_plan.deterministic_cashflow_reply,
                    personalization_plan=personalization_plan,
                    context_messages_used=len(prepared_history),
                    is_clarification=False,
                )

        # Path 0 (Phase 4.5 Opt-In): Deterministic Query Routing + Tools + Grounded Local RAG.
        if self._settings.enable_intelligent_routing:
            await self._ensure_knowledge_retriever_loaded_async()
            query_service = self._get_or_create_query_service()
            active_policy = (
                RetrievalPolicy.DEVELOPMENT_PREVIEW
                if self._settings.knowledge_retrieval_policy == "development_preview"
                else RetrievalPolicy.STRICT
            )
            routed_result = await query_service.handle_query(
                user_message,
                conversation_history=prepared_history,
                retrieval_policy=active_policy,
                as_of_date=self._as_of_date,
                personalization_plan=personalization_plan,
            )
            chat_response = self._attach_personalization_metadata(
                self._map_routed_result_to_chat_response(
                    routed=routed_result,
                    context_messages_used=len(prepared_history),
                ),
                personalization_plan,
            )
            logger.info(
                "Routed chat turn finished | route=%s reason=%s policy=%s retrieval=%s "
                "generation=%s calcs=%d citations=%d requests=%d context_messages=%d "
                "latency=%.3fs tokens=%d/%d/%d",
                chat_response.query_route,
                chat_response.routing_reason_code,
                chat_response.retrieval_policy,
                chat_response.retrieval_status,
                chat_response.generation_status,
                len(chat_response.calculations),
                len(chat_response.knowledge_citations),
                chat_response.inference_request_count,
                len(prepared_history),
                chat_response.latency_seconds or 0.0,
                chat_response.usage.input_tokens if chat_response.usage else 0,
                chat_response.usage.completion_tokens if chat_response.usage else 0,
                chat_response.usage.total_tokens if chat_response.usage else 0,
            )
            return chat_response

        # Path A (Default when routing disabled): Phase 3.4B Financial Tool Orchestration.
        if self._settings.enable_financial_tools:
            orchestrator = self._get_or_create_tool_orchestrator()
            orchestration_result = await orchestrator.run(
                user_message=user_message,
                conversation_history=prepared_history,
                extra_system_context=(
                    personalization_plan.llm_context_block
                    if personalization_plan is not None
                    else None
                ),
                supplemental_profile_text=(
                    personalization_plan.supplemental_slot_text
                    if personalization_plan is not None
                    else None
                ),
            )

            chat_response = self._attach_personalization_metadata(
                self._map_orchestration_to_chat_response(
                    orchestration=orchestration_result,
                    context_messages_used=len(prepared_history),
                    user_message=user_message,
                ),
                personalization_plan,
            )

            logger.info(
                "Tool-enabled chat turn finished | provider=%s model=%s is_mock=%s "
                "status=%s calcs=%d failed_tools=%d requests=%d context_messages=%d "
                "latency=%.3fs tokens=%d/%d/%d finish_reason=%s truncated=%s",
                chat_response.provider,
                chat_response.model,
                chat_response.is_mock,
                chat_response.orchestration_status,
                len(chat_response.calculations),
                len(chat_response.failed_tool_calls),
                chat_response.inference_request_count,
                len(prepared_history),
                chat_response.latency_seconds or 0.0,
                chat_response.usage.input_tokens if chat_response.usage else 0,
                chat_response.usage.completion_tokens if chat_response.usage else 0,
                chat_response.usage.total_tokens if chat_response.usage else 0,
                chat_response.finish_reason,
                chat_response.was_truncated,
            )
            return chat_response

        # Path B: Financial tools disabled (`ENABLE_FINANCIAL_TOOLS=false`) -> Phase 2.4 direct mode.
        provider = self._get_or_create_provider()
        direct_prompt = (
            f"{FINANCIAL_COPILOT_SYSTEM_PROMPT}\n\n{personalization_plan.llm_context_block}"
            if (personalization_plan is not None and personalization_plan.llm_context_block)
            else FINANCIAL_COPILOT_SYSTEM_PROMPT
        )
        generation_result = await provider.generate_response(
            user_message=user_message,
            system_prompt=direct_prompt,
            conversation_history=prepared_history,
        )

        logger.info(
            "Direct chat completion succeeded (tools disabled) | provider=%s model=%s "
            "is_mock=%s context_messages=%d latency=%.3fs tokens=%d/%d/%d finish_reason=%s truncated=%s",
            generation_result.provider,
            generation_result.model_id,
            generation_result.is_mock,
            len(prepared_history),
            generation_result.latency_seconds,
            generation_result.token_usage.input_tokens,
            generation_result.token_usage.completion_tokens,
            generation_result.token_usage.total_tokens,
            generation_result.finish_reason,
            generation_result.was_truncated,
        )

        is_direct_safe, direct_safety_code, direct_safe_replacement = check_direct_response_safety(
            user_message,
            generation_result.content,
        )
        final_direct_reply = (
            direct_safe_replacement
            if (not is_direct_safe and direct_safe_replacement is not None)
            else generation_result.content
        )
        direct_notice = (
            f"Direct AI response failed safety verification ({direct_safety_code}); "
            "replaced with a conservative educational notice."
            if not is_direct_safe
            else None
        )
        truncation_notice = (
            TRUNCATION_NOTICE_TEXT if generation_result.was_truncated else None
        )
        direct_status: ExplanationStatus = (
            "deterministic_fallback"
            if not is_direct_safe
            else (
                "mock"
                if generation_result.is_mock
                else ("ai_truncated" if generation_result.was_truncated else "ai_generated")
            )
        )
        direct_source: ExplanationSource = (
            "deterministic_router"
            if not is_direct_safe
            else ("mock" if generation_result.is_mock else "llm")
        )

        return self._attach_personalization_metadata(
            ChatResponse(
                reply=final_direct_reply,
                is_mock=generation_result.is_mock,
                disclaimer=FINANCIAL_SAFETY_DISCLAIMER,
                timestamp=datetime.now(timezone.utc),
                provider=generation_result.provider,
                model=generation_result.model_id,
                finish_reason=generation_result.finish_reason,
                was_truncated=generation_result.was_truncated,
                truncation_notice=truncation_notice,
                latency_seconds=generation_result.latency_seconds,
                usage=TokenUsageResponse(
                    input_tokens=generation_result.token_usage.input_tokens,
                    completion_tokens=generation_result.token_usage.completion_tokens,
                    total_tokens=generation_result.token_usage.total_tokens,
                ),
                context_messages_used=len(prepared_history),
                tools_enabled=False,
                orchestration_status="tools_disabled",
                calculations=[],
                failed_tool_calls=[],
                explanation_status=direct_status,
                explanation_source=direct_source,
                explanation_notice=direct_notice,
                explanation_is_verified=False,
                inputs_are_verified=False,
                deterministic_summary=None,
                inference_request_count=1,
                tool_rounds_executed=0,
                rate_limit_info=None,
                calculator_verification_status=(
                    "verification_failed_fallback_applied"
                    if direct_safety_code == "unsupported_calculator_execution_claim"
                    else None
                ),
            ),
            personalization_plan,
        )

    async def close(self) -> None:
        """Release underlying async provider HTTP resources cleanly on shutdown."""
        if self._llm_provider is not None:
            await self._llm_provider.close()
