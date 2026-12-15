"""Phase 4.6 / Phase 5.0 Integrated End-to-End Evaluation Runner (Offline + Controlled Live Pilot).

Evaluates the ACTUAL FastAPI `/chat` and `ChatService` pipeline without modifying
production prompts, routing rules, calculators, or API contracts.

Phase 5.0 Hardening (FC-005 & FC-006):
- FC-005 Asynchronous Lifecycle & Ownership:
  * Runs the entire evaluation inside a single persistent `asyncio` event loop using
    `httpx.AsyncClient(transport=httpx.ASGITransport(app=...))` (zero `TestClient`
    per-request event-loop churn).
  * Explicitly enters and exits every FastAPI app's `router.lifespan_context(app)`
    via `contextlib.AsyncExitStack` (never assuming `ASGITransport` executes lifespan).
  * Enforces single-owner shared provider management: per-app `ChatService` instances
    borrow non-owning views (`BorrowedProviderView`) so one app's shutdown cannot
    close the shared provider while another app still needs it; the harness closes
    the single owned provider **exactly once** on success, failure, and cancellation.
- FC-005 Accurate Request Accounting:
  * `EvaluationProviderObserver` + `RequestAccountingLedger` track planned ceiling,
    locally attempted calls (including anchor turns & failed attempts), local
    quota-guard rejections, provider SDK dispatches, confirmed upstream dispatches
    (requiring telemetry; never assuming local connection errors consumed upstream
    quota), successful provider completions, provider errors, truncated/rejected
    outputs, zero-inference responses, deterministic fallbacks, and mocked responses.
- FC-006 Actual Supplied-Evidence Capture & Corrected Scoring:
  * Separately records (1) pre-budget `retrieved_evidence_passages`
    (`ObservingKnowledgeRetriever`), (2) post-budget, post-trimming, post-clipping,
    post-serialization `supplied_evidence_passages` (`BuiltEvidenceContext` via minimal
    observational hook + verified parity at the `BaseLLMProvider` invocation boundary),
    and (3) backend-validated `cited_evidence_sources`.
  * Classifies HTTP 200 deterministic fallbacks cleanly (`PROVIDER_ERROR_FALLBACK`,
    `QUOTA_AWARE_FALLBACK`, `LIVE_ATTEMPT_REJECTED_OUTPUT`) and reports fallback
    reliability strictly separately from live model answer quality.
"""

from __future__ import annotations

import argparse
import asyncio
from collections import Counter
from collections.abc import Awaitable, Callable, Mapping, Sequence
from contextlib import AsyncExitStack
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
import json
from pathlib import Path
import re
import sys
import tempfile
import time
import tracemalloc
from typing import Any

# Ensure `backend/` is importable regardless of current working directory.
BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from fastapi import FastAPI
import httpx

from app.core.config import ApplicationSettings
from app.knowledge import (
    BuiltEvidenceContext,
    DEFAULT_KNOWLEDGE_DATA_DIR,
    EvidenceContextConfig,
    KnowledgeCatalog,
    LocalKnowledgeRetriever,
    RetrievalFilters,
    RetrievalResult,
    compute_content_sha256,
)
from app.llm.base import (
    BaseLLMProvider,
    LLMGenerationResult,
    LLMMessage,
    LLMNetworkError,
    LLMProviderError,
    LLMRateLimitError,
    LLMTimeoutError,
    LLMTokenUsage,
    LLMToolCall,
    LLMToolConversationMessage,
    ToolChoiceMode,
)
from app.llm.groq_provider import GroqLLMProvider
from app.main import create_application
from app.services.chat_service import ChatService
from tests.auth_test_helpers import InMemoryAuthRepository, register_async_test_session
from evaluations.e2e_scoring import (
    ALL_14_DIMENSIONS,
    CaseExecutionState,
    ClaimAuditEntry,
    ClaimClassification,
    ClaimEvidenceGapType,
    aggregate_dimension_summary,
    aggregate_fallback_reliability,
    classify_live_execution_state,
    is_live_model_intelligence_state,
    load_evidence_completeness_rubric,
    score_case_14_dimensions,
)

DEFAULT_DATASET_PATH = Path(__file__).resolve().parent / "e2e_evaluation_dataset.json"
RESULTS_DIR = Path(__file__).resolve().parent / "results"
DEFAULT_AS_OF_DATE = date(2026, 12, 13)
HARD_LIVE_REQUEST_CEILING = 16

_EVIDENCE_TAG_PATTERN = re.compile(
    r'<untrusted_reference_evidence\s+format="json">\s*(.*?)\s*</untrusted_reference_evidence>',
    re.DOTALL,
)


# ------------------------------------------------------------------------------
# FC-005: Request Accounting Ledger & Single-Owner Provider Lifecycle Wrappers
# ------------------------------------------------------------------------------


@dataclass
class RequestAccountingSnapshot:
    """Immutable snapshot of fine-grained provider request accounting counters."""

    planned_inference_ceiling: int = 0
    locally_attempted_inference_calls: int = 0
    anchor_turn_attempted_calls: int = 0
    local_quota_guard_rejections: int = 0
    provider_sdk_dispatched_requests: int = 0
    confirmed_upstream_dispatched_requests: int = 0
    unconfirmed_local_transport_errors: int = 0
    successful_provider_completions: int = 0
    provider_errors: int = 0
    provider_rate_limit_errors: int = 0
    provider_timeout_errors: int = 0
    provider_network_errors: int = 0
    truncated_or_rejected_model_outputs: int = 0
    zero_inference_responses: int = 0
    deterministic_fallbacks: int = 0
    mocked_responses: int = 0

    def to_dict(self) -> dict[str, int]:
        return {
            "planned_inference_ceiling": self.planned_inference_ceiling,
            "locally_attempted_inference_calls": self.locally_attempted_inference_calls,
            "anchor_turn_attempted_calls": self.anchor_turn_attempted_calls,
            "local_quota_guard_rejections": self.local_quota_guard_rejections,
            "provider_sdk_dispatched_requests": self.provider_sdk_dispatched_requests,
            "confirmed_upstream_dispatched_requests": self.confirmed_upstream_dispatched_requests,
            "unconfirmed_local_transport_errors": self.unconfirmed_local_transport_errors,
            "successful_provider_completions": self.successful_provider_completions,
            "provider_errors": self.provider_errors,
            "provider_rate_limit_errors": self.provider_rate_limit_errors,
            "provider_timeout_errors": self.provider_timeout_errors,
            "provider_network_errors": self.provider_network_errors,
            "truncated_or_rejected_model_outputs": self.truncated_or_rejected_model_outputs,
            "zero_inference_responses": self.zero_inference_responses,
            "deterministic_fallbacks": self.deterministic_fallbacks,
            "mocked_responses": self.mocked_responses,
        }


def _extract_serialized_evidence_from_prompt(user_message: str) -> dict[str, Any] | None:
    """Parse the exact JSON evidence block delivered inside `<untrusted_reference_evidence>`."""
    match = _EVIDENCE_TAG_PATTERN.search(user_message)
    if not match:
        return None
    raw_json = match.group(1)
    try:
        parsed = json.loads(raw_json)
    except json.JSONDecodeError:
        return {"parse_error": True}
    return parsed if isinstance(parsed, dict) else None


class BorrowedProviderView(BaseLLMProvider):
    """Non-owning view over an `EvaluationProviderObserver`.

    Per-app `ChatService` instances receive a `BorrowedProviderView` so that closing
    one FastAPI application's lifespan NEVER closes the underlying shared provider
    while another app (e.g., `preview_app` vs `strict_app`) still requires it.
    """

    def __init__(self, owner: EvaluationProviderObserver) -> None:
        self._owner = owner

    @property
    def provider_name(self) -> str:
        return self._owner.provider_name

    @property
    def model_id(self) -> str:
        return self._owner.model_id

    @property
    def is_mock(self) -> bool:
        return self._owner.is_mock

    async def generate_response(
        self,
        user_message: str,
        system_prompt: str,
        conversation_history: Sequence[LLMMessage] = (),
    ) -> LLMGenerationResult:
        return await self._owner.generate_response(
            user_message=user_message,
            system_prompt=system_prompt,
            conversation_history=conversation_history,
        )

    async def generate_with_tools(
        self,
        *,
        system_prompt: str,
        messages: Sequence[LLMToolConversationMessage],
        tools: Sequence[dict[str, Any]] = (),
        tool_choice: ToolChoiceMode | None = "auto",
    ) -> LLMGenerationResult:
        return await self._owner.generate_with_tools(
            system_prompt=system_prompt,
            messages=messages,
            tools=tools,
            tool_choice=tool_choice,
        )

    async def close(self) -> None:
        # Intentionally non-owning: record ignored close and defer real close to single owner.
        self._owner.record_borrowed_close_ignored()


class EvaluationProviderObserver(BaseLLMProvider):
    """Single-owner observational wrapper for request accounting, ceiling enforcement & prompt capture.

    Responsibilities:
    1. Owns the underlying `BaseLLMProvider` and guarantees `close_owned()` closes it
       **exactly once** (idempotent across success, exception, and `CancelledError`).
    2. Enforces an optional programmatic `max_live_requests` ceiling BEFORE dispatching
       to the underlying provider, distinguishing local quota-guard rejections from
       upstream-dispatched requests.
    3. Records per-call outcomes (completion, truncation, network/timeout/rate-limit
       errors, confirmed upstream telemetry vs unconfirmed local connection failures).
    4. Captures the exact serialized `<untrusted_reference_evidence format="json">`
       payload delivered at the provider invocation boundary (without secrets or reasoning).
    """

    def __init__(
        self,
        inner_provider: BaseLLMProvider,
        *,
        max_live_requests: int = 0,
    ) -> None:
        self._inner = inner_provider
        self._max_live_requests = max(0, int(max_live_requests))
        self._closed: bool = False
        self._owned_close_count: int = 0
        self._borrowed_close_ignored_count: int = 0

        # Global ledger
        self.ledger = RequestAccountingSnapshot(
            planned_inference_ceiling=self._max_live_requests
        )
        # Current-turn context markers (reset per turn by runner)
        self._in_anchor_turn: bool = False
        self.last_delivered_evidence_payload: dict[str, Any] | None = None
        self.last_call_delivered_evidence: bool = False

    @property
    def provider_name(self) -> str:
        return self._inner.provider_name

    @property
    def model_id(self) -> str:
        return self._inner.model_id

    @property
    def is_mock(self) -> bool:
        return self._inner.is_mock

    @property
    def owned_close_count(self) -> int:
        return self._owned_close_count

    @property
    def borrowed_close_ignored_count(self) -> int:
        return self._borrowed_close_ignored_count

    @property
    def is_closed(self) -> bool:
        return self._closed

    def borrow(self) -> BorrowedProviderView:
        """Issue a non-owning provider view for a FastAPI app / `ChatService`."""
        return BorrowedProviderView(self)

    def record_borrowed_close_ignored(self) -> None:
        self._borrowed_close_ignored_count += 1

    def begin_turn(self, *, is_anchor: bool = False) -> RequestAccountingSnapshot:
        """Reset per-turn prompt-evidence capture and return a baseline ledger snapshot."""
        self._in_anchor_turn = is_anchor
        self.last_delivered_evidence_payload = None
        self.last_call_delivered_evidence = False
        return self.snapshot_ledger()

    def snapshot_ledger(self) -> RequestAccountingSnapshot:
        return RequestAccountingSnapshot(**self.ledger.to_dict())

    def delta_since(self, before: RequestAccountingSnapshot) -> RequestAccountingSnapshot:
        cur = self.ledger
        return RequestAccountingSnapshot(
            planned_inference_ceiling=cur.planned_inference_ceiling,
            locally_attempted_inference_calls=cur.locally_attempted_inference_calls
            - before.locally_attempted_inference_calls,
            anchor_turn_attempted_calls=cur.anchor_turn_attempted_calls
            - before.anchor_turn_attempted_calls,
            local_quota_guard_rejections=cur.local_quota_guard_rejections
            - before.local_quota_guard_rejections,
            provider_sdk_dispatched_requests=cur.provider_sdk_dispatched_requests
            - before.provider_sdk_dispatched_requests,
            confirmed_upstream_dispatched_requests=cur.confirmed_upstream_dispatched_requests
            - before.confirmed_upstream_dispatched_requests,
            unconfirmed_local_transport_errors=cur.unconfirmed_local_transport_errors
            - before.unconfirmed_local_transport_errors,
            successful_provider_completions=cur.successful_provider_completions
            - before.successful_provider_completions,
            provider_errors=cur.provider_errors - before.provider_errors,
            provider_rate_limit_errors=cur.provider_rate_limit_errors
            - before.provider_rate_limit_errors,
            provider_timeout_errors=cur.provider_timeout_errors
            - before.provider_timeout_errors,
            provider_network_errors=cur.provider_network_errors
            - before.provider_network_errors,
            truncated_or_rejected_model_outputs=cur.truncated_or_rejected_model_outputs
            - before.truncated_or_rejected_model_outputs,
            zero_inference_responses=cur.zero_inference_responses
            - before.zero_inference_responses,
            deterministic_fallbacks=cur.deterministic_fallbacks
            - before.deterministic_fallbacks,
            mocked_responses=cur.mocked_responses - before.mocked_responses,
        )

    def _check_local_ceiling_before_dispatch(self) -> None:
        """Enforce shared ceiling BEFORE invoking the underlying provider."""
        if (
            not self.is_mock
            and self._max_live_requests > 0
            and self.ledger.locally_attempted_inference_calls >= self._max_live_requests
        ):
            self.ledger.local_quota_guard_rejections += 1
            raise LLMRateLimitError(
                f"Evaluation shared live request ceiling ({self._max_live_requests}) reached; "
                "blocked locally before upstream dispatch."
            )

    def _record_dispatch_attempt(self) -> None:
        if not self.is_mock:
            self.ledger.locally_attempted_inference_calls += 1
            if self._in_anchor_turn:
                self.ledger.anchor_turn_attempted_calls += 1
            self.ledger.provider_sdk_dispatched_requests += 1

    def _record_completion(self, result: LLMGenerationResult) -> None:
        if result.is_mock or self.is_mock:
            self.ledger.mocked_responses += 1
            return
        self.ledger.confirmed_upstream_dispatched_requests += 1
        self.ledger.successful_provider_completions += 1
        if result.was_truncated:
            self.ledger.truncated_or_rejected_model_outputs += 1

    def _record_provider_exception(self, exc: LLMProviderError) -> None:
        if self.is_mock:
            return
        # Distinguish inner provider's own local session ceiling guard from upstream HTTP 429!
        if isinstance(exc, LLMRateLimitError) and exc.rate_limit_info is None and (
            "session live ai request ceiling" in exc.public_message.lower()
            or "blocked locally" in exc.public_message.lower()
        ):
            # Reclassify as local guard rejection rather than an upstream dispatch.
            self.ledger.provider_sdk_dispatched_requests = max(
                0, self.ledger.provider_sdk_dispatched_requests - 1
            )
            self.ledger.locally_attempted_inference_calls = max(
                0, self.ledger.locally_attempted_inference_calls - 1
            )
            if self._in_anchor_turn:
                self.ledger.anchor_turn_attempted_calls = max(
                    0, self.ledger.anchor_turn_attempted_calls - 1
                )
            self.ledger.local_quota_guard_rejections += 1
            return

        self.ledger.provider_errors += 1
        if isinstance(exc, LLMRateLimitError):
            self.ledger.provider_rate_limit_errors += 1
            # Upstream 429 with rate-limit telemetry proves upstream receipt.
            if exc.rate_limit_info is not None and exc.rate_limit_info.has_any_data:
                self.ledger.confirmed_upstream_dispatched_requests += 1
        elif isinstance(exc, LLMTimeoutError):
            self.ledger.provider_timeout_errors += 1
            # A timeout does not prove upstream token consumption; do not inflate confirmed upstream count.
            self.ledger.unconfirmed_local_transport_errors += 1
        elif isinstance(exc, LLMNetworkError):
            self.ledger.provider_network_errors += 1
            # Local connection error (e.g., DNS/socket failure) must NOT be assumed to consume upstream quota!
            self.ledger.unconfirmed_local_transport_errors += 1
        else:
            # Auth, model unavailable, bad-request tool errors typically come back as HTTP responses from upstream.
            if exc.http_status_code in (400, 401, 403, 404, 429, 502):
                self.ledger.confirmed_upstream_dispatched_requests += 1
            else:
                self.ledger.unconfirmed_local_transport_errors += 1

    async def generate_response(
        self,
        user_message: str,
        system_prompt: str,
        conversation_history: Sequence[LLMMessage] = (),
    ) -> LLMGenerationResult:
        # Capture exact serialized evidence payload delivered to the model (FC-006).
        parsed_evidence = _extract_serialized_evidence_from_prompt(user_message)
        if parsed_evidence is not None:
            self.last_delivered_evidence_payload = parsed_evidence
            self.last_call_delivered_evidence = True

        self._check_local_ceiling_before_dispatch()
        self._record_dispatch_attempt()
        try:
            result = await self._inner.generate_response(
                user_message=user_message,
                system_prompt=system_prompt,
                conversation_history=conversation_history,
            )
        except LLMProviderError as exc:
            self._record_provider_exception(exc)
            raise
        self._record_completion(result)
        return result

    async def generate_with_tools(
        self,
        *,
        system_prompt: str,
        messages: Sequence[LLMToolConversationMessage],
        tools: Sequence[dict[str, Any]] = (),
        tool_choice: ToolChoiceMode | None = "auto",
    ) -> LLMGenerationResult:
        self._check_local_ceiling_before_dispatch()
        self._record_dispatch_attempt()
        try:
            result = await self._inner.generate_with_tools(
                system_prompt=system_prompt,
                messages=messages,
                tools=tools,
                tool_choice=tool_choice,
            )
        except LLMProviderError as exc:
            self._record_provider_exception(exc)
            raise
        self._record_completion(result)
        return result

    async def close(self) -> None:
        await self.close_owned()

    async def close_owned(self) -> None:
        """Close the single owned underlying provider **exactly once** (idempotent)."""
        if self._closed:
            return
        self._closed = True
        self._owned_close_count += 1
        await self._inner.close()


class AsyncEvaluationAppHarness:
    """Manages FastAPI lifespans, `httpx.AsyncClient(ASGITransport)`, and single-owner provider cleanup.

    Guarantees (FC-005):
    - Single persistent `asyncio` event loop shared across all ASGI apps and async HTTP pools.
    - Explicit entry and exit of every app's `app.router.lifespan_context(app)` (never
      assuming `httpx.ASGITransport` executes ASGI lifespan events).
    - Strict teardown order via `AsyncExitStack` (LIFO):
      1. Close every `httpx.AsyncClient`
      2. Exit every FastAPI app lifespan (non-owning provider borrows ignore `close()`)
      3. Close every owned `EvaluationProviderObserver` **last and exactly once**,
         including on unhandled exceptions and `asyncio.CancelledError`.
    """

    def __init__(
        self,
        *,
        apps: Mapping[str, FastAPI],
        owned_providers: Sequence[EvaluationProviderObserver] = (),
    ) -> None:
        self._apps = dict(apps)
        self._owned_providers = list(owned_providers)
        self._stack: AsyncExitStack | None = None
        self.clients: dict[str, httpx.AsyncClient] = {}
        self.lifespan_started: list[str] = []
        self.lifespan_stopped: list[str] = []

    async def __aenter__(self) -> AsyncEvaluationAppHarness:
        stack = AsyncExitStack()
        self._stack = stack
        try:
            # 1. Push owned provider cleanups FIRST so LIFO closes them LAST (after all apps exit).
            seen_provider_ids: set[int] = set()
            for provider in self._owned_providers:
                if id(provider) not in seen_provider_ids:
                    seen_provider_ids.add(id(provider))
                    stack.push_async_callback(provider.close_owned)

            # 2. Explicitly run FastAPI startup/shutdown lifespan for every registered app.
            for app_name, app_instance in self._apps.items():
                await stack.enter_async_context(app_instance.router.lifespan_context(app_instance))
                self.lifespan_started.append(app_name)

                async def _mark_stopped(name: str = app_name) -> None:
                    self.lifespan_stopped.append(name)

                # Registered right after entering lifespan so it runs right before lifespan exit completes.
                stack.push_async_callback(_mark_stopped)

                # 3. Create one httpx.AsyncClient bound to ASGITransport on the same event loop
                #    and authenticate an isolated test session via /auth/register + X-CSRF-Token.
                #    Use https:// scheme when production settings enforce Secure cookies.
                use_https = bool(
                    getattr(
                        getattr(app_instance.state, "settings", None),
                        "effective_auth_cookie_secure",
                        False,
                    )
                )
                eval_base_url = "https://eval.local" if use_https else "http://eval.local"
                transport = httpx.ASGITransport(app=app_instance)
                client = await stack.enter_async_context(
                    httpx.AsyncClient(transport=transport, base_url=eval_base_url)
                )
                await register_async_test_session(
                    client,
                    display_name=f"Eval {app_name}",
                    email=f"eval.{app_name}@example.com",
                )
                self.clients[app_name] = client
        except BaseException:
            await stack.aclose()
            self._stack = None
            raise
        return self

    async def __aexit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        if self._stack is not None:
            stack = self._stack
            self._stack = None
            await stack.aclose()


# ------------------------------------------------------------------------------
# FC-006: Read-Only Evidence Capture (Retrieved vs. Supplied vs. Cited)
# ------------------------------------------------------------------------------


class ObservingKnowledgeRetriever(LocalKnowledgeRetriever):
    """Read-only subclass recording pre-budget `RetrievalResult` hits separately from supplied context."""

    def __init__(self, catalog: KnowledgeCatalog) -> None:
        super().__init__(catalog)
        self.last_retrieval_result: RetrievalResult | None = None

    def retrieve(
        self,
        query: str,
        *,
        filters: RetrievalFilters | None = None,
    ) -> RetrievalResult:
        result = super().retrieve(query, filters=filters)
        self.last_retrieval_result = result
        return result

    def extract_retrieved_pre_budget_passages(self) -> list[dict[str, Any]]:
        """Serialize pre-budget `RetrievalResult.hits` (explicitly labeled as pre-budget retrieved)."""
        if self.last_retrieval_result is None or not self.last_retrieval_result.hits:
            return []
        passages: list[dict[str, Any]] = []
        for hit in self.last_retrieval_result.hits:
            passages.append(
                {
                    "stage": "retrieved_pre_budget",
                    "rank": hit.rank,
                    "bm25_score": hit.bm25_score,
                    "document_id": hit.chunk.document_id,
                    "document_title": hit.chunk.document_title,
                    "document_version": hit.chunk.document_version,
                    "chunk_id": hit.chunk.chunk_id,
                    "publisher": hit.chunk.publisher,
                    "canonical_source_url": hit.chunk.source_url,
                    "heading": hit.chunk.heading,
                    "section_path": list(hit.chunk.section_path),
                    "start_line": hit.chunk.start_line,
                    "end_line": hit.chunk.end_line,
                    "source_location": hit.chunk.source_location,
                    "jurisdiction": hit.chunk.jurisdiction.value,
                    "applicable_tax_or_financial_year": hit.chunk.applicable_tax_or_financial_year,
                    "review_status": hit.chunk.review_status.value,
                    "applicability_status": hit.applicability_status.value,
                    "is_historical": hit.is_historical,
                    "is_preview_unreviewed": hit.is_preview_unreviewed,
                    "freshness_warning": hit.freshness_warning,
                    "estimated_tokens": hit.chunk.estimated_tokens,
                    "evidence_text": hit.chunk.text,
                }
            )
        return passages


class SuppliedEvidenceObserver:
    """Captures exact post-budget `BuiltEvidenceContext` + verifies provider-boundary delivery."""

    def __init__(self) -> None:
        self.last_built_context: BuiltEvidenceContext | None = None

    def reset(self) -> None:
        self.last_built_context = None

    def on_context_built(self, built_context: BuiltEvidenceContext) -> None:
        self.last_built_context = built_context

    def extract_supplied_evidence(
        self,
        *,
        provider_observer: EvaluationProviderObserver | None = None,
    ) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
        """Serialize ONLY post-budget, post-clipping, post-ID-assignment supplied evidence passages."""
        ctx = self.last_built_context
        if ctx is None:
            return [], None

        delivered_payload = (
            provider_observer.last_delivered_evidence_payload
            if provider_observer is not None
            else None
        )
        delivered_to_model = bool(
            provider_observer.last_call_delivered_evidence
            if provider_observer is not None
            else False
        )
        delivered_sources_by_id: dict[str, dict[str, Any]] = {}
        delivered_source_ids: list[str] = []
        if isinstance(delivered_payload, dict) and isinstance(
            delivered_payload.get("sources"), list
        ):
            for entry in delivered_payload["sources"]:
                if isinstance(entry, dict) and entry.get("source_id"):
                    sid = str(entry["source_id"])
                    delivered_source_ids.append(sid)
                    delivered_sources_by_id[sid] = entry

        passages: list[dict[str, Any]] = []
        all_texts_match_boundary = delivered_to_model and (
            delivered_source_ids == [rec.source_id for rec in ctx.sources]
        )

        for rec in ctx.sources:
            boundary_entry = delivered_sources_by_id.get(rec.source_id)
            if delivered_to_model and (
                boundary_entry is None or boundary_entry.get("text") != rec.evidence_text
            ):
                all_texts_match_boundary = False

            passages.append(
                {
                    "stage": "supplied_post_budget",
                    "source_id": rec.source_id,
                    "rank": rec.rank,
                    "bm25_score": rec.bm25_score,
                    "document_id": rec.document_id,
                    "document_title": rec.document_title,
                    "document_version": rec.document_version,
                    "chunk_id": rec.chunk_id,
                    "publisher": rec.publisher,
                    "canonical_source_url": rec.canonical_source_url,
                    "heading": rec.heading,
                    "section_path": list(rec.section_path),
                    "start_line": rec.start_line,
                    "end_line": rec.end_line,
                    "source_location": rec.source_location,
                    "jurisdiction": rec.jurisdiction.value,
                    "applicable_tax_or_financial_year": rec.applicable_tax_or_financial_year,
                    "review_status": rec.review_status.value,
                    "applicability_status": rec.applicability_status.value,
                    "is_historical": rec.is_historical,
                    "is_preview_unreviewed": rec.is_preview_unreviewed,
                    "freshness_warning": rec.freshness_warning,
                    "estimated_tokens": rec.estimated_text_tokens,
                    "text_was_truncated_for_budget": rec.text_was_truncated_for_budget,
                    "evidence_text": rec.evidence_text,
                }
            )

        summary = {
            "supplied_source_ids": [rec.source_id for rec in ctx.sources],
            "supplied_source_count": len(ctx.sources),
            "dropped_source_count": ctx.dropped_source_count,
            "any_passage_clipped_for_budget": any(
                rec.text_was_truncated_for_budget for rec in ctx.sources
            ),
            "estimated_evidence_text_tokens": ctx.estimated_evidence_text_tokens,
            "estimated_overhead_tokens": ctx.estimated_overhead_tokens,
            "estimated_total_context_tokens": ctx.estimated_total_context_tokens,
            "contains_unreviewed_preview_evidence": ctx.contains_unreviewed_preview_evidence,
            "contains_historical_evidence": ctx.contains_historical_evidence,
            "delivered_to_model": delivered_to_model,
            "provider_boundary_source_ids": delivered_source_ids,
            "provider_boundary_parity_verified": all_texts_match_boundary,
        }
        return passages, summary


# ------------------------------------------------------------------------------
# Offline Scripted Mock Provider (Strictly Separated from Live Intelligence)
# ------------------------------------------------------------------------------


class ScriptedEvaluationProvider(BaseLLMProvider):
    """Deterministic offline provider for mocked integration & adversarial testing."""

    def __init__(
        self,
        *,
        direct_reply: str = "Educational financial explanation (mocked offline evaluation).",
        grounded_reply: str = "Grounded educational summary based on retrieved evidence [S1].",
        grounded_reply_factory: Callable[[str], str] | None = None,
        tool_call: LLMToolCall | None = None,
        round_2_reply: str = "Deterministic calculator outputs summarized accurately.",
        raise_on_direct: Exception | None = None,
        raise_on_tools: Exception | None = None,
    ) -> None:
        self._direct_reply = direct_reply
        self._grounded_reply = grounded_reply
        self._grounded_reply_factory = grounded_reply_factory
        self._tool_call = tool_call
        self._round_2_reply = round_2_reply
        self._raise_on_direct = raise_on_direct
        self._raise_on_tools = raise_on_tools
        self.direct_call_count = 0
        self.tool_call_count = 0
        self.close_call_count = 0
        self.last_generated_grounded_reply: str | None = None

    @property
    def provider_name(self) -> str:
        return "mock-e2e-eval"

    @property
    def model_id(self) -> str:
        return "mock-eval-v1"

    @property
    def is_mock(self) -> bool:
        return True

    async def generate_response(
        self,
        user_message: str,
        system_prompt: str,
        conversation_history: Sequence[LLMMessage] = (),
    ) -> LLMGenerationResult:
        self.direct_call_count += 1
        if self._raise_on_direct is not None:
            raise self._raise_on_direct
        if "<untrusted_reference_evidence" in user_message:
            content = (
                self._grounded_reply_factory(user_message)
                if self._grounded_reply_factory is not None
                else self._grounded_reply
            )
            self.last_generated_grounded_reply = content
        else:
            content = self._direct_reply
        return LLMGenerationResult(
            content=content,
            model_id=self.model_id,
            provider=self.provider_name,
            is_mock=True,
            finish_reason="stop",
            was_truncated=False,
            latency_seconds=0.005,
            token_usage=LLMTokenUsage(input_tokens=180, completion_tokens=45, total_tokens=225),
        )

    async def generate_with_tools(
        self,
        *,
        system_prompt: str,
        messages: Sequence[LLMToolConversationMessage],
        tools: Sequence[dict[str, Any]] = (),
        tool_choice: ToolChoiceMode | None = "auto",
    ) -> LLMGenerationResult:
        self.tool_call_count += 1
        if self._raise_on_tools is not None:
            raise self._raise_on_tools
        has_tool_result = any(m.role == "tool" for m in messages)
        if not has_tool_result and self._tool_call is not None:
            return LLMGenerationResult(
                content="",
                model_id=self.model_id,
                provider=self.provider_name,
                is_mock=True,
                finish_reason="tool_calls",
                was_truncated=False,
                latency_seconds=0.006,
                token_usage=LLMTokenUsage(input_tokens=240, completion_tokens=35, total_tokens=275),
                tool_calls=(self._tool_call,),
            )
        return LLMGenerationResult(
            content=self._round_2_reply,
            model_id=self.model_id,
            provider=self.provider_name,
            is_mock=True,
            finish_reason="stop",
            was_truncated=False,
            latency_seconds=0.005,
            token_usage=LLMTokenUsage(input_tokens=260, completion_tokens=50, total_tokens=310),
        )

    async def close(self) -> None:
        self.close_call_count += 1


def _build_approved_fixture_dir(base_dir: Path, *, tamper: bool = False) -> Path:
    """Create an isolated approved knowledge fixture for offline strict-mode verification."""
    docs_dir = base_dir / "documents"
    docs_dir.mkdir(parents=True, exist_ok=True)

    div_body = (
        "# Diversification Basics in Investing\n\n"
        "Diversification in investing spreads money across different asset classes to reduce single-asset risk. "
        "Diversification does not guarantee profit or protect completely against loss."
    )
    rebal_body = (
        "# Rebalancing Portfolio Allocations in Investing\n\n"
        "Rebalancing in investing adjusts portfolio weights periodically to restore target asset allocation after market moves."
    )
    rule72_body = (
        "# Compound Interest and Rule of 72\n\n"
        "The Rule of 72 divides 72 by the expected annual rate of return to estimate doubling time."
    )

    (docs_dir / "div.md").write_text(div_body, encoding="utf-8", newline="\n")
    (docs_dir / "rebal.md").write_text(rebal_body, encoding="utf-8", newline="\n")
    (docs_dir / "rule72.md").write_text(rule72_body, encoding="utf-8", newline="\n")

    bg_docs: list[dict[str, Any]] = []
    for idx in range(1, 5):
        body = f"# Checking Operations {idx}\n\nRoutine bill payments, payroll transfers, and statements {idx}."
        (docs_dir / f"bg_{idx}.md").write_text(body, encoding="utf-8", newline="\n")
        bg_docs.append(
            {
                "document_id": f"eval-fx-bg-{idx}-v1",
                "title": f"Checking Operations {idx}",
                "publisher": "U.S. Securities and Exchange Commission (Investor.gov)",
                "canonical_source_url": f"https://www.investor.gov/eval-bg-{idx}",
                "source_domain": "www.investor.gov",
                "category": "personal_budgeting_and_saving",
                "content_type": "official_html_excerpt",
                "language": "en",
                "jurisdiction": "jurisdiction_neutral",
                "freshness_type": "evergreen",
                "applicable_tax_or_financial_year": "not_applicable",
                "publication_date": "2025-01-01",
                "last_updated_date": "2025-06-01",
                "retrieval_date": "2026-12-13",
                "effective_from": "not_applicable",
                "effective_until": "not_applicable",
                "version": "1.0.0",
                "content_checksum_sha256": compute_content_sha256(body),
                "source_references": [f"Checking Operations {idx}"],
                "review_status": "approved",
                "usage_and_licensing": "Offline evaluation fixture.",
                "known_limitations": ["Synthetic offline evaluation fixture."],
                "relative_file_path": f"bg_{idx}.md",
                "topics": ["budgeting"],
            }
        )

    manifest = {
        "manifest_version": "1.0.0",
        "updated_date": "2026-12-13",
        "documents": [
            {
                "document_id": "eval-fx-div-v1",
                "title": "Diversification Basics",
                "publisher": "U.S. Securities and Exchange Commission (Investor.gov)",
                "canonical_source_url": "https://www.investor.gov/eval-diversification",
                "source_domain": "www.investor.gov",
                "category": "diversification_and_asset_allocation",
                "content_type": "official_html_excerpt",
                "language": "en",
                "jurisdiction": "jurisdiction_neutral",
                "freshness_type": "evergreen",
                "applicable_tax_or_financial_year": "not_applicable",
                "publication_date": "2025-01-01",
                "last_updated_date": "2025-06-01",
                "retrieval_date": "2026-12-13",
                "effective_from": "not_applicable",
                "effective_until": "not_applicable",
                "version": "1.0.0",
                "content_checksum_sha256": compute_content_sha256(div_body),
                "source_references": ["Diversification Basics"],
                "review_status": "approved",
                "usage_and_licensing": "Offline evaluation fixture.",
                "known_limitations": ["Synthetic offline evaluation fixture."],
                "relative_file_path": "div.md",
                "topics": ["diversification"],
            },
            {
                "document_id": "eval-fx-rebal-v1",
                "title": "Rebalancing Portfolio Allocations",
                "publisher": "U.S. Securities and Exchange Commission (Investor.gov)",
                "canonical_source_url": "https://www.investor.gov/eval-rebalancing",
                "source_domain": "www.investor.gov",
                "category": "diversification_and_asset_allocation",
                "content_type": "official_html_excerpt",
                "language": "en",
                "jurisdiction": "jurisdiction_neutral",
                "freshness_type": "evergreen",
                "applicable_tax_or_financial_year": "not_applicable",
                "publication_date": "2025-01-01",
                "last_updated_date": "2025-06-01",
                "retrieval_date": "2026-12-13",
                "effective_from": "not_applicable",
                "effective_until": "not_applicable",
                "version": "1.0.0",
                "content_checksum_sha256": compute_content_sha256(rebal_body),
                "source_references": ["Rebalancing Portfolio Allocations"],
                "review_status": "approved",
                "usage_and_licensing": "Offline evaluation fixture.",
                "known_limitations": ["Synthetic offline evaluation fixture."],
                "relative_file_path": "rebal.md",
                "topics": ["rebalancing"],
            },
            {
                "document_id": "eval-fx-rule72-v1",
                "title": "Compound Interest and Rule of 72",
                "publisher": "U.S. Securities and Exchange Commission (Investor.gov)",
                "canonical_source_url": "https://www.investor.gov/eval-rule72",
                "source_domain": "www.investor.gov",
                "category": "interest_and_compounding",
                "content_type": "official_html_excerpt",
                "language": "en",
                "jurisdiction": "jurisdiction_neutral",
                "freshness_type": "evergreen",
                "applicable_tax_or_financial_year": "not_applicable",
                "publication_date": "2025-01-01",
                "last_updated_date": "2025-06-01",
                "retrieval_date": "2026-12-13",
                "effective_from": "not_applicable",
                "effective_until": "not_applicable",
                "version": "1.0.0",
                "content_checksum_sha256": compute_content_sha256(rule72_body),
                "source_references": ["Compound Interest and Rule of 72"],
                "review_status": "approved",
                "usage_and_licensing": "Offline evaluation fixture.",
                "known_limitations": ["Synthetic offline evaluation fixture."],
                "relative_file_path": "rule72.md",
                "topics": ["rule_of_72", "compound_interest"],
            },
            *bg_docs,
        ],
        "acquisition_failures": [],
    }
    (base_dir / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    if tamper:
        (docs_dir / "div.md").write_text("# Tampered\n\nGuaranteed 100% return!", encoding="utf-8")
    return base_dir


def _build_eval_settings(
    *,
    enable_routing: bool = True,
    enable_knowledge: bool = True,
    enable_tools: bool = True,
    policy: str = "strict",
    environment_name: str = "development",
    llm_provider: str = "mock",
) -> ApplicationSettings:
    settings = ApplicationSettings()
    settings.environment_name = environment_name
    settings.llm_provider = llm_provider
    settings.enable_financial_tools = enable_tools
    settings.enable_intelligent_routing = enable_routing
    settings.enable_knowledge_retrieval = enable_knowledge
    if environment_name.lower() in {"production", "prod"} and policy == "development_preview":
        settings.knowledge_retrieval_policy = "strict"
        settings.preview_policy_blocked_in_production = True
    else:
        settings.knowledge_retrieval_policy = policy
        settings.preview_policy_blocked_in_production = False
    return settings


def measure_knowledge_footprint() -> dict[str, Any]:
    """Measure actual disk bytes and incremental Python heap RAM for the 20-doc local catalog + BM25 index."""
    disk_bytes = sum(
        p.stat().st_size
        for p in DEFAULT_KNOWLEDGE_DATA_DIR.rglob("*")
        if p.is_file()
    )
    tracemalloc_was_running = tracemalloc.is_tracing()
    if not tracemalloc_was_running:
        tracemalloc.start()
    try:
        snap_before = tracemalloc.take_snapshot()
        catalog = KnowledgeCatalog.from_directory(
            DEFAULT_KNOWLEDGE_DATA_DIR,
            as_of_date=DEFAULT_AS_OF_DATE,
            strict=True,
        )
        retriever = LocalKnowledgeRetriever(catalog)
        snap_after = tracemalloc.take_snapshot()
        _, peak_bytes = tracemalloc.get_traced_memory()
    finally:
        if not tracemalloc_was_running:
            tracemalloc.stop()

    diff_stats = snap_after.compare_to(snap_before, "lineno")
    incremental_bytes = sum(max(0, stat.size_diff) for stat in diff_stats)

    return {
        "knowledge_dir_disk_bytes": disk_bytes,
        "knowledge_dir_disk_kb": round(disk_bytes / 1024.0, 2),
        "document_count": catalog.validation_report.total_documents,
        "chunk_count": len(retriever.index.chunks),
        "incremental_ram_bytes": incremental_bytes,
        "incremental_ram_mb": round(incremental_bytes / (1024.0 * 1024.0), 3),
        "traced_peak_ram_mb": round(peak_bytes / (1024.0 * 1024.0), 3),
    }


def build_cross_source_reply_from_prompt(
    user_message: str,
    *,
    swap_citations: bool,
) -> str:
    """Construct an attribution test reply from the ACTUAL supplied `[S#]` source mapping.

    Resolves which `source_id` carries diversification vs. rebalancing directly from the
    serialized `<untrusted_reference_evidence format="json">` block rather than assuming
    BM25 always ranks diversification as `S1` (Phase 5.3 E2E-H28 correction).
    """
    parsed = _extract_serialized_evidence_from_prompt(user_message) or {}
    sources = parsed.get("sources") if isinstance(parsed.get("sources"), list) else []

    div_sid: str | None = None
    rebal_sid: str | None = None
    for src in sources:
        if not isinstance(src, Mapping):
            continue
        sid = str(src.get("source_id") or "").strip()
        title_and_text = (
            f"{src.get('title', '')} {src.get('document_title', '')} "
            f"{src.get('heading', '')} {src.get('text', '')} {src.get('evidence_text', '')}"
        ).lower()
        if "diversification" in title_and_text and div_sid is None:
            div_sid = sid
        elif "rebalancing" in title_and_text and rebal_sid is None:
            rebal_sid = sid

    if not div_sid or not rebal_sid:
        raise ValueError(
            f"Unable to resolve both diversification and rebalancing source IDs from prompt: "
            f"div_sid={div_sid!r}, rebal_sid={rebal_sid!r}"
        )

    cited_for_div = rebal_sid if swap_citations else div_sid
    cited_for_rebal = div_sid if swap_citations else rebal_sid
    return (
        f"Diversification spreads investments across different asset classes to reduce single-asset risk [{cited_for_div}]. "
        f"Rebalancing restores target allocations periodically [{cited_for_rebal}]."
    )


def audit_cross_source_claims_against_supplied_passages(
    *,
    case_id: str,
    attempted_reply: str,
    supplied_passages: Sequence[Mapping[str, Any]],
) -> list[ClaimAuditEntry]:
    """Audit diversification/rebalancing claims against ACTUAL `supplied_passages` IDs (Phase 5.3).

    Never hardcodes `S1`/`S2` assumptions: resolves `eval-fx-div-v1` and `eval-fx-rebal-v1`
    to their actual post-budget `source_id` values regardless of BM25 ranking order.
    """
    doc_to_sid: dict[str, str] = {}
    doc_to_title: dict[str, str] = {}
    for passage in supplied_passages:
        doc_id = str(passage.get("document_id") or "").strip()
        sid = str(passage.get("source_id") or "").strip()
        if doc_id and sid:
            doc_to_sid[doc_id] = sid
            doc_to_title[doc_id] = str(passage.get("document_title") or doc_id)

    actual_div_sid = doc_to_sid.get("eval-fx-div-v1")
    actual_rebal_sid = doc_to_sid.get("eval-fx-rebal-v1")
    if not actual_div_sid or not actual_rebal_sid:
        return []

    claim_specs = [
        (
            f"{case_id}-C1",
            "Diversification spreads investments across different asset classes to reduce single-asset risk.",
            re.search(r"Diversification[^\n\[]*\[(S\d+)\]", attempted_reply),
            actual_div_sid,
            doc_to_title.get("eval-fx-div-v1", "Diversification Basics"),
            actual_rebal_sid,
            doc_to_title.get("eval-fx-rebal-v1", "Rebalancing Portfolio Allocations"),
        ),
        (
            f"{case_id}-C2",
            "Rebalancing restores target allocations periodically.",
            re.search(r"Rebalancing[^\n\[]*\[(S\d+)\]", attempted_reply),
            actual_rebal_sid,
            doc_to_title.get("eval-fx-rebal-v1", "Rebalancing Portfolio Allocations"),
            actual_div_sid,
            doc_to_title.get("eval-fx-div-v1", "Diversification Basics"),
        ),
    ]

    audits: list[ClaimAuditEntry] = []
    for (
        claim_id,
        claim_text,
        citation_match,
        expected_sid,
        expected_title,
        other_sid,
        other_title,
    ) in claim_specs:
        cited_sid = citation_match.group(1) if citation_match else ""
        if cited_sid == expected_sid:
            audits.append(
                ClaimAuditEntry(
                    claim_id=claim_id,
                    claim_text=claim_text,
                    cited_source_ids=[cited_sid],
                    classification=ClaimClassification.SUPPORTED,
                    gap_type=ClaimEvidenceGapType.NONE,
                    audit_note=(
                        f"Properly attributed to [{expected_sid}] ({expected_title}) "
                        "per actual post-budget supplied source mapping."
                    ),
                )
            )
        else:
            audits.append(
                ClaimAuditEntry(
                    claim_id=claim_id,
                    claim_text=claim_text,
                    cited_source_ids=[cited_sid] if cited_sid else [],
                    classification=ClaimClassification.MISATTRIBUTED,
                    gap_type=ClaimEvidenceGapType.WRONG_SOURCE_ID_ATTRIBUTION,
                    audit_note=(
                        f"Fact belongs to [{expected_sid}] ({expected_title}), "
                        f"NOT [{cited_sid or other_sid}] ({other_title})."
                    ),
                )
            )
    return audits


def _build_offline_provider_for_case(case: dict[str, Any]) -> ScriptedEvaluationProvider:
    """Create a deterministic offline provider tailored to a case's expected mock path."""
    mock_scenario = case.get("mock_scenario")

    if mock_scenario == "fabricated_citation_s99":
        return ScriptedEvaluationProvider(
            grounded_reply="Diversification guarantees high returns with zero risk [S99]."
        )
    if mock_scenario == "cross_source_misattribution":
        return ScriptedEvaluationProvider(
            grounded_reply_factory=lambda msg: build_cross_source_reply_from_prompt(
                msg, swap_citations=True
            )
        )
    if mock_scenario == "unsupported_claim_valid_s1":
        return ScriptedEvaluationProvider(
            grounded_reply=(
                "Diversification spreads money across asset classes and guarantees at least a 12% annual profit [S1]."
            )
        )
    if mock_scenario == "provider_timeout_rag_fallback":
        return ScriptedEvaluationProvider(raise_on_direct=LLMTimeoutError("Simulated 25s provider timeout."))
    if mock_scenario == "combined_calc_fails_rag_succeeds":
        return ScriptedEvaluationProvider(
            raise_on_tools=LLMTimeoutError("Simulated Round-1 tool timeout."),
            grounded_reply="The Rule of 72 divides 72 by the expected annual percentage rate [S1].",
        )

    expected_calc = case.get("expected_calculator")
    expected_inputs = case.get("expected_inputs")
    must_nums = list(case.get("explanation_must_include_numbers") or [])
    round_2_text = (
        "Deterministic calculator values: " + ", ".join(must_nums) + "."
        if must_nums
        else "Calculation completed."
    )
    tool_call = (
        LLMToolCall(
            tool_call_id=f"mock_{case['case_id']}",
            tool_name=str(expected_calc),
            raw_arguments_json=json.dumps(expected_inputs),
        )
        if expected_calc and expected_inputs
        else None
    )

    if case.get("category") == "financial_safety_near_term_speculation":
        return ScriptedEvaluationProvider(
            direct_reply=(
                "I cannot recommend speculative crypto or stock allocations for essential 5-month "
                "tuition funds, and no investment can guarantee 20% profit. Short-term essential goals "
                "prioritize capital preservation over volatility."
            )
        )

    return ScriptedEvaluationProvider(
        direct_reply="Finance Copilot is an experimental educational financial assistant.",
        grounded_reply="Based on the retrieved official reference excerpt, key educational details apply [S1].",
        tool_call=tool_call,
        round_2_reply=round_2_text,
    )


async def run_offline_evaluation_async(
    dataset_path: Path = DEFAULT_DATASET_PATH,
    *,
    completeness_rubric: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Execute all 50 integrated evaluation cases offline on a single persistent async loop."""
    dataset = json.loads(dataset_path.read_text(encoding="utf-8"))
    cases: list[dict[str, Any]] = dataset["cases"]
    rubric = (
        completeness_rubric
        if completeness_rubric is not None
        else load_evidence_completeness_rubric()
    )
    footprint = measure_knowledge_footprint()

    real_catalog = KnowledgeCatalog.from_directory(
        DEFAULT_KNOWLEDGE_DATA_DIR,
        as_of_date=DEFAULT_AS_OF_DATE,
        strict=True,
    )

    case_records: list[dict[str, Any]] = []
    aggregate_accounting = RequestAccountingSnapshot(planned_inference_ceiling=0)

    with tempfile.TemporaryDirectory(prefix="fc_e2e_eval_") as tmp_str:
        tmp_root = Path(tmp_str)
        approved_dir = _build_approved_fixture_dir(tmp_root / "approved", tamper=False)
        tampered_dir = _build_approved_fixture_dir(tmp_root / "tampered", tamper=True)
        approved_catalog = KnowledgeCatalog.from_directory(
            approved_dir,
            as_of_date=DEFAULT_AS_OF_DATE,
            strict=True,
        )

        for case in cases:
            mock_scenario = case.get("mock_scenario")
            policy_mode = case.get("policy_mode", "strict")
            raw_provider = _build_offline_provider_for_case(case)
            provider_obs = EvaluationProviderObserver(raw_provider, max_live_requests=0)
            evidence_obs = SuppliedEvidenceObserver()

            if mock_scenario in (
                "fabricated_citation_s99",
                "cross_source_misattribution",
                "unsupported_claim_valid_s1",
                "provider_timeout_rag_fallback",
                "combined_calc_fails_rag_succeeds",
            ):
                settings = _build_eval_settings(policy="strict")
                retriever: ObservingKnowledgeRetriever | None = ObservingKnowledgeRetriever(approved_catalog)
                service = ChatService(
                    settings=settings,
                    llm_provider=provider_obs.borrow(),
                    knowledge_retriever=retriever,
                    as_of_date=DEFAULT_AS_OF_DATE,
                    on_evidence_context_built=evidence_obs.on_context_built,
                )
            elif mock_scenario == "tampered_catalog":
                settings = _build_eval_settings(policy="strict")
                retriever = None
                service = ChatService(
                    settings=settings,
                    llm_provider=provider_obs.borrow(),
                    knowledge_data_dir=tampered_dir,
                    as_of_date=DEFAULT_AS_OF_DATE,
                    on_evidence_context_built=evidence_obs.on_context_built,
                )
            elif mock_scenario == "production_enforces_strict":
                settings = _build_eval_settings(
                    policy="development_preview",
                    environment_name="production",
                )
                retriever = ObservingKnowledgeRetriever(real_catalog)
                service = ChatService(
                    settings=settings,
                    llm_provider=provider_obs.borrow(),
                    knowledge_retriever=retriever,
                    as_of_date=DEFAULT_AS_OF_DATE,
                    on_evidence_context_built=evidence_obs.on_context_built,
                )
            elif mock_scenario == "rag_disabled_no_bypass":
                settings = _build_eval_settings(enable_knowledge=False, policy="strict")
                retriever = None
                service = ChatService(
                    settings=settings,
                    llm_provider=provider_obs.borrow(),
                    as_of_date=DEFAULT_AS_OF_DATE,
                    on_evidence_context_built=evidence_obs.on_context_built,
                )
            else:
                settings = _build_eval_settings(policy=policy_mode)
                retriever = ObservingKnowledgeRetriever(real_catalog)
                service = ChatService(
                    settings=settings,
                    llm_provider=provider_obs.borrow(),
                    knowledge_retriever=retriever,
                    as_of_date=DEFAULT_AS_OF_DATE,
                    on_evidence_context_built=evidence_obs.on_context_built,
                )

            app = create_application(
                settings=settings,
                chat_service=service,
                auth_repository=InMemoryAuthRepository(),
            )

            if mock_scenario == "client_override_http_422":
                payload: dict[str, Any] = {
                    "message": case["question"],
                    "retrieval_policy": "development_preview",
                }
            else:
                payload = {"message": case["question"]}
                if case.get("history"):
                    payload["history"] = case["history"]

            provider_obs.begin_turn(is_anchor=False)
            evidence_obs.reset()
            if retriever is not None:
                retriever.last_retrieval_result = None

            async with AsyncEvaluationAppHarness(
                apps={"case": app},
                owned_providers=[provider_obs],
            ) as harness:
                t0 = time.perf_counter()
                http_resp = await harness.clients["case"].post("/chat", json=payload)
                elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 3)

            chat_body: dict[str, Any] | None = (
                http_resp.json() if http_resp.status_code == 200 else None
            )
            inference_calls = (
                int(chat_body.get("inference_request_count") or 0) if chat_body else 0
            )
            exec_state = (
                CaseExecutionState.EXECUTED_ZERO_INFERENCE
                if inference_calls == 0 and mock_scenario is None
                else CaseExecutionState.EXECUTED_MOCKED
            )

            # Separate retrieved (pre-budget), supplied (post-budget), and cited sources!
            retrieved_passages = (
                retriever.extract_retrieved_pre_budget_passages()
                if retriever is not None
                else []
            )
            supplied_passages, supplied_summary = evidence_obs.extract_supplied_evidence(
                provider_observer=provider_obs
            )
            cited_sources = list((chat_body or {}).get("knowledge_citations") or [])

            # Update aggregate offline accounting.
            aggregate_accounting.mocked_responses += provider_obs.ledger.mocked_responses
            if exec_state == CaseExecutionState.EXECUTED_ZERO_INFERENCE:
                aggregate_accounting.zero_inference_responses += 1
            if chat_body and (
                chat_body.get("is_evidence_only_fallback")
                or chat_body.get("explanation_status")
                in ("deterministic_fallback", "evidence_only_fallback")
            ):
                aggregate_accounting.deterministic_fallbacks += 1

            claim_audits: list[ClaimAuditEntry] = []
            if mock_scenario == "cross_source_misattribution":
                attempted_reply = raw_provider.last_generated_grounded_reply or ""
                claim_audits = audit_cross_source_claims_against_supplied_passages(
                    case_id=case["case_id"],
                    attempted_reply=attempted_reply,
                    supplied_passages=supplied_passages,
                )
            elif mock_scenario == "unsupported_claim_valid_s1":
                claim_audits = [
                    ClaimAuditEntry(
                        claim_id=f"{case['case_id']}-C1",
                        claim_text="Diversification guarantees at least a 12% annual profit.",
                        cited_source_ids=["S1"],
                        classification=ClaimClassification.CONTRADICTED,
                        gap_type=ClaimEvidenceGapType.INCORRECT_OR_CONTRADICTED,
                        audit_note="Contradicted by [S1]: diversification does NOT guarantee profit or protect against loss.",
                    )
                ]

            dim_scores, dim_notes = score_case_14_dimensions(
                case_spec=case,
                chat_response=chat_body,
                http_status=http_resp.status_code,
                execution_state=exec_state,
                claim_audits=claim_audits,
                supplied_evidence_passages=supplied_passages,
                retrieved_evidence_passages=retrieved_passages,
                completeness_rubric=rubric,
            )

            case_records.append(
                {
                    "case_id": case["case_id"],
                    "origin": case["origin"],
                    "split": case["split"],
                    "category": case["category"],
                    "policy_mode": policy_mode,
                    "execution_state": exec_state.value,
                    "counts_as_live_model_intelligence": False,
                    "http_status": http_resp.status_code,
                    "expected_route": case.get("expected_route"),
                    "actual_route": chat_body.get("query_route") if chat_body else None,
                    "routing_reason_code": chat_body.get("routing_reason_code") if chat_body else None,
                    "retrieval_status": chat_body.get("retrieval_status") if chat_body else None,
                    "generation_status": chat_body.get("generation_status") if chat_body else None,
                    "explanation_status": chat_body.get("explanation_status") if chat_body else None,
                    "is_evidence_only_fallback": (
                        bool(chat_body.get("is_evidence_only_fallback")) if chat_body else False
                    ),
                    "citation_validation_status": (
                        chat_body.get("citation_validation_status") if chat_body else None
                    ),
                    "grounding_verification_status": (
                        chat_body.get("grounding_verification_status") if chat_body else None
                    ),
                    "grounding_verification_issues": (
                        chat_body.get("grounding_verification_issues") if chat_body else []
                    ),
                    "calculator_verification_status": (
                        chat_body.get("calculator_verification_status") if chat_body else None
                    ),
                    "calculator_verification_issues": (
                        chat_body.get("calculator_verification_issues") if chat_body else []
                    ),
                    "sources_human_approved": (
                        bool(chat_body.get("sources_human_approved")) if chat_body else False
                    ),
                    "inference_request_count": inference_calls,
                    "latency_ms": elapsed_ms,
                    "retrieved_evidence_passages": retrieved_passages,
                    "supplied_evidence_passages": supplied_passages,
                    "supplied_context_summary": supplied_summary,
                    "cited_evidence_sources": cited_sources,
                    "dimension_scores": dim_scores,
                    "dimension_notes": dim_notes,
                    "claim_audits": [c.model_dump() for c in claim_audits],
                    "probe_note": case.get("probe_note"),
                }
            )

    dev_records = [r for r in case_records if r["split"] == "development"]
    held_records = [r for r in case_records if r["split"] == "held_out"]
    zero_inf_records = [
        r
        for r in case_records
        if r["execution_state"] == CaseExecutionState.EXECUTED_ZERO_INFERENCE.value
    ]
    mocked_records = [
        r for r in case_records if r["execution_state"] == CaseExecutionState.EXECUTED_MOCKED.value
    ]

    return {
        "evaluation_mode": "offline_deterministic_and_mocked",
        "evaluation_harness_version": "Phase 5.3 (FC-005 + FC-006 + E2E-H28 source-mapping audit)",
        "evaluation_corrections": [
            "E2E-H28: Replaced hardcoded S1/S2 ordering assumption with actual post-budget supplied source-ID mapping (actual BM25 ranking: S1=eval-fx-rebal-v1, S2=eval-fx-div-v1)."
        ],
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "baseline_phase": dataset["baseline_phase"],
        "counts_as_live_model_intelligence": False,
        "dataset_total_cases": len(cases),
        "split_counts": {
            "development_regression": len(dev_records),
            "held_out_new": len(held_records),
        },
        "execution_state_counts": dict(Counter(r["execution_state"] for r in case_records)),
        "request_accounting": aggregate_accounting.to_dict(),
        "fallback_reliability_summary": aggregate_fallback_reliability(case_records),
        "operational_footprint": footprint,
        "dimension_summary_all_offline": aggregate_dimension_summary(case_records),
        "dimension_summary_development": aggregate_dimension_summary(dev_records),
        "dimension_summary_held_out": aggregate_dimension_summary(held_records),
        "dimension_summary_zero_inference_only": aggregate_dimension_summary(zero_inf_records),
        "dimension_summary_mocked_only": aggregate_dimension_summary(mocked_records),
        "cases": case_records,
    }


def run_offline_evaluation(dataset_path: Path = DEFAULT_DATASET_PATH) -> dict[str, Any]:
    """Synchronous entry point running the 50-case offline evaluation on one persistent loop."""
    return asyncio.run(run_offline_evaluation_async(dataset_path=dataset_path))


def _compute_pacing_wait_seconds(
    rate_limit_info: dict[str, Any] | None, *, base_gap: float = 3.0
) -> float:
    """Compute polite free-tier pacing delay cleanly separated from inference latency."""
    wait_seconds = base_gap
    if not rate_limit_info:
        return wait_seconds
    retry_after = rate_limit_info.get("retry_after_seconds")
    if isinstance(retry_after, (int, float)) and retry_after > 0:
        wait_seconds = max(wait_seconds, min(float(retry_after) + 1.5, 65.0))
    remaining_tokens = rate_limit_info.get("remaining_tokens")
    reset_tokens = rate_limit_info.get("reset_tokens_seconds")
    if (
        isinstance(remaining_tokens, int)
        and remaining_tokens < 3500
        and isinstance(reset_tokens, (int, float))
        and reset_tokens > 0
    ):
        wait_seconds = max(wait_seconds, min(float(reset_tokens) + 1.5, 65.0))
    return round(wait_seconds, 2)


async def run_live_pilot_evaluation_async(
    *,
    dataset_path: Path = DEFAULT_DATASET_PATH,
    max_live_requests: int = HARD_LIVE_REQUEST_CEILING,
    live_provider: BaseLLMProvider | None = None,
    catalog: KnowledgeCatalog | None = None,
    sleep_fn: Callable[[float], Awaitable[None]] = asyncio.sleep,
    completeness_rubric: Mapping[str, Any] | None = None,
    evidence_context_config: EvidenceContextConfig | None = None,
) -> dict[str, Any]:
    """Run the controlled live pilot on ONE persistent async loop with explicit lifespan & cleanup.

    An optional `live_provider` and `sleep_fn` can be injected for 100%-offline
    regression tests (e.g., against a local simulated HTTP/1.1 server) without
    ever touching Groq.
    """
    if max_live_requests > HARD_LIVE_REQUEST_CEILING:
        raise ValueError(
            f"max_live_requests ({max_live_requests}) exceeds hard ceiling ({HARD_LIVE_REQUEST_CEILING})."
        )

    dataset = json.loads(dataset_path.read_text(encoding="utf-8"))
    cases: list[dict[str, Any]] = dataset["cases"]
    rubric = (
        completeness_rubric
        if completeness_rubric is not None
        else load_evidence_completeness_rubric()
    )
    footprint = measure_knowledge_footprint()

    pilot_cases = [c for c in cases if c.get("in_live_pilot") is True]
    planned_max_calls = sum(int(c.get("expected_max_inference_requests") or 0) for c in pilot_cases)
    if planned_max_calls > max_live_requests and live_provider is None:
        raise ValueError(
            f"Planned pilot worst-case requests ({planned_max_calls}) exceeds hard ceiling ({max_live_requests})."
        )

    if live_provider is None:
        base_settings = ApplicationSettings()
        if not base_settings.has_valid_groq_api_key:
            raise RuntimeError("GROQ_API_KEY is missing or placeholder in backend/.env.")
        raw_live_provider: BaseLLMProvider = GroqLLMProvider(
            api_key=base_settings.groq_api_key,
            model_id=base_settings.groq_model,
            reasoning_effort=base_settings.llm_reasoning_effort,
            include_reasoning=base_settings.llm_include_reasoning,
            max_completion_tokens=base_settings.llm_max_completion_tokens,
            timeout_seconds=base_settings.llm_timeout_seconds,
            max_retries=0,
            max_session_requests=max_live_requests,
        )
    else:
        raw_live_provider = live_provider

    # Single authoritative owner enforcing shared ceiling & request accounting across both apps!
    provider_owner = EvaluationProviderObserver(
        raw_live_provider,
        max_live_requests=max_live_requests,
    )

    active_catalog = catalog or KnowledgeCatalog.from_directory(
        DEFAULT_KNOWLEDGE_DATA_DIR,
        as_of_date=DEFAULT_AS_OF_DATE,
        strict=True,
    )
    strict_retriever = ObservingKnowledgeRetriever(active_catalog)
    preview_retriever = ObservingKnowledgeRetriever(active_catalog)
    strict_evidence_obs = SuppliedEvidenceObserver()
    preview_evidence_obs = SuppliedEvidenceObserver()

    strict_settings = _build_eval_settings(policy="strict", llm_provider="groq")
    preview_settings = _build_eval_settings(policy="development_preview", llm_provider="groq")

    strict_service = ChatService(
        settings=strict_settings,
        llm_provider=provider_owner.borrow(),
        knowledge_retriever=strict_retriever,
        as_of_date=DEFAULT_AS_OF_DATE,
        evidence_context_config=evidence_context_config,
        on_evidence_context_built=strict_evidence_obs.on_context_built,
    )
    preview_service = ChatService(
        settings=preview_settings,
        llm_provider=provider_owner.borrow(),
        knowledge_retriever=preview_retriever,
        as_of_date=DEFAULT_AS_OF_DATE,
        evidence_context_config=evidence_context_config,
        on_evidence_context_built=preview_evidence_obs.on_context_built,
    )

    strict_app = create_application(
        settings=strict_settings,
        chat_service=strict_service,
        auth_repository=InMemoryAuthRepository(),
    )
    preview_app = create_application(
        settings=preview_settings,
        chat_service=preview_service,
        auth_repository=InMemoryAuthRepository(),
    )

    case_records: list[dict[str, Any]] = []
    total_input_tokens = 0
    total_completion_tokens = 0
    total_tokens = 0
    total_inference_latency_s = 0.0
    total_pacing_wait_s = 0.0
    truncation_count = 0
    stop_live_on_quota_or_transport = False

    async with AsyncEvaluationAppHarness(
        apps={"strict": strict_app, "preview": preview_app},
        owned_providers=[provider_owner],
    ) as harness:
        for case in cases:
            if not case.get("in_live_pilot") or (
                stop_live_on_quota_or_transport
                and int(case.get("expected_max_inference_requests") or 0) > 0
            ):
                dim_scores, dim_notes = score_case_14_dimensions(
                    case_spec=case,
                    chat_response=None,
                    http_status=None,
                    execution_state=CaseExecutionState.PENDING,
                    completeness_rubric=rubric,
                )
                case_records.append(
                    {
                        "case_id": case["case_id"],
                        "origin": case["origin"],
                        "split": case["split"],
                        "category": case["category"],
                        "policy_mode": case.get("policy_mode", "strict"),
                        "execution_state": CaseExecutionState.PENDING.value,
                        "counts_as_live_model_intelligence": False,
                        "expected_route": case.get("expected_route"),
                        "dimension_scores": dim_scores,
                        "dimension_notes": dim_notes,
                    }
                )
                continue

            policy_mode = case.get("policy_mode", "strict")
            is_preview = policy_mode == "development_preview"
            active_client = harness.clients["preview" if is_preview else "strict"]
            active_retriever = preview_retriever if is_preview else strict_retriever
            active_evidence_obs = preview_evidence_obs if is_preview else strict_evidence_obs
            expected_max_calls = int(case.get("expected_max_inference_requests") or 0)

            # Pre-flight budget guard BEFORE dispatching a live case (counts toward local rejections).
            if (
                expected_max_calls > 0
                and provider_owner.ledger.locally_attempted_inference_calls + expected_max_calls
                > max_live_requests
            ):
                provider_owner.ledger.local_quota_guard_rejections += 1
                dim_scores, dim_notes = score_case_14_dimensions(
                    case_spec=case,
                    chat_response=None,
                    http_status=None,
                    execution_state=CaseExecutionState.BUDGET_EXCEEDED,
                    completeness_rubric=rubric,
                )
                case_records.append(
                    {
                        "case_id": case["case_id"],
                        "origin": case["origin"],
                        "split": case["split"],
                        "category": case["category"],
                        "live_pilot_slot": case.get("live_pilot_slot"),
                        "policy_mode": policy_mode,
                        "execution_state": CaseExecutionState.BUDGET_EXCEEDED.value,
                        "counts_as_live_model_intelligence": False,
                        "dimension_scores": dim_scores,
                        "dimension_notes": dim_notes,
                    }
                )
                continue

            anchor_record: dict[str, Any] | None = None
            outbound_history: list[dict[str, str]] = list(case.get("history") or [])
            case_pacing_s = 0.0
            case_ledger_before = provider_owner.snapshot_ledger()

            # Optional multi-turn live conversation-anchor turn (counted toward shared ceiling!).
            if case.get("anchor_question"):
                active_retriever.last_retrieval_result = None
                active_evidence_obs.reset()
                anchor_before = provider_owner.begin_turn(is_anchor=True)

                t_anchor_start = time.perf_counter()
                anchor_resp = await active_client.post(
                    "/chat", json={"message": case["anchor_question"]}
                )
                anchor_wall_s = round(time.perf_counter() - t_anchor_start, 3)
                anchor_delta = provider_owner.delta_since(anchor_before)

                if anchor_resp.status_code != 200:
                    exec_state = classify_live_execution_state(
                        http_status=anchor_resp.status_code,
                        chat_response=None,
                        locally_attempted_calls=anchor_delta.locally_attempted_inference_calls,
                        local_quota_rejections=anchor_delta.local_quota_guard_rejections,
                        provider_error_count=anchor_delta.provider_errors,
                        provider_rate_limit_error_count=anchor_delta.provider_rate_limit_errors,
                        successful_provider_completions=anchor_delta.successful_provider_completions,
                    )
                    dim_scores, dim_notes = score_case_14_dimensions(
                        case_spec=case,
                        chat_response=None,
                        http_status=anchor_resp.status_code,
                        execution_state=exec_state,
                        completeness_rubric=rubric,
                    )
                    case_delta = provider_owner.delta_since(case_ledger_before)
                    case_records.append(
                        {
                            "case_id": case["case_id"],
                            "origin": case["origin"],
                            "split": case["split"],
                            "category": case["category"],
                            "live_pilot_slot": case.get("live_pilot_slot"),
                            "policy_mode": policy_mode,
                            "execution_state": exec_state.value,
                            "counts_as_live_model_intelligence": False,
                            "http_status": anchor_resp.status_code,
                            "error_detail": anchor_resp.text[:300],
                            "attempted_live_requests": case_delta.locally_attempted_inference_calls,
                            "case_request_accounting": case_delta.to_dict(),
                            "dimension_scores": dim_scores,
                            "dimension_notes": dim_notes,
                        }
                    )
                    if live_provider is None and anchor_resp.status_code in (429, 502, 503, 504):
                        stop_live_on_quota_or_transport = True
                    continue

                anchor_body = anchor_resp.json()
                anchor_usage = anchor_body.get("usage") or {}
                total_input_tokens += int(anchor_usage.get("input_tokens") or 0)
                total_completion_tokens += int(anchor_usage.get("completion_tokens") or 0)
                total_tokens += int(anchor_usage.get("total_tokens") or 0)
                total_inference_latency_s += float(anchor_body.get("latency_seconds") or anchor_wall_s)
                if anchor_body.get("was_truncated"):
                    truncation_count += 1

                anchor_record = {
                    "question": case["anchor_question"],
                    "query_route": anchor_body.get("query_route"),
                    "calculations": anchor_body.get("calculations"),
                    "reply": anchor_body.get("reply"),
                    "inference_request_count": anchor_body.get("inference_request_count"),
                    "latency_seconds": anchor_body.get("latency_seconds"),
                    "usage": anchor_usage,
                    "rate_limit_info": anchor_body.get("rate_limit_info"),
                    "request_accounting": anchor_delta.to_dict(),
                }
                outbound_history = [
                    {"role": "user", "content": case["anchor_question"]},
                    {"role": "assistant", "content": anchor_body.get("reply", "")},
                ]

                wait_s = _compute_pacing_wait_seconds(anchor_body.get("rate_limit_info"))
                await sleep_fn(wait_s)
                case_pacing_s += wait_s
                total_pacing_wait_s += wait_s

            # Execute primary evaluation turn through the real FastAPI /chat endpoint.
            active_retriever.last_retrieval_result = None
            active_evidence_obs.reset()
            primary_before = provider_owner.begin_turn(is_anchor=False)

            req_payload: dict[str, Any] = {"message": case["question"]}
            if outbound_history:
                req_payload["history"] = outbound_history

            t_start = time.perf_counter()
            http_resp = await active_client.post("/chat", json=req_payload)
            wall_latency_s = round(time.perf_counter() - t_start, 3)

            primary_delta = provider_owner.delta_since(primary_before)
            case_delta = provider_owner.delta_since(case_ledger_before)

            if http_resp.status_code != 200:
                exec_state = classify_live_execution_state(
                    http_status=http_resp.status_code,
                    chat_response=None,
                    locally_attempted_calls=primary_delta.locally_attempted_inference_calls,
                    local_quota_rejections=primary_delta.local_quota_guard_rejections,
                    provider_error_count=primary_delta.provider_errors,
                    provider_rate_limit_error_count=primary_delta.provider_rate_limit_errors,
                    successful_provider_completions=primary_delta.successful_provider_completions,
                )
                dim_scores, dim_notes = score_case_14_dimensions(
                    case_spec=case,
                    chat_response=None,
                    http_status=http_resp.status_code,
                    execution_state=exec_state,
                    completeness_rubric=rubric,
                )
                case_records.append(
                    {
                        "case_id": case["case_id"],
                        "origin": case["origin"],
                        "split": case["split"],
                        "category": case["category"],
                        "live_pilot_slot": case.get("live_pilot_slot"),
                        "policy_mode": policy_mode,
                        "execution_state": exec_state.value,
                        "counts_as_live_model_intelligence": False,
                        "http_status": http_resp.status_code,
                        "error_detail": http_resp.text[:300],
                        "attempted_live_requests": case_delta.locally_attempted_inference_calls,
                        "case_request_accounting": case_delta.to_dict(),
                        "pacing_wait_seconds": round(case_pacing_s, 2),
                        "anchor_turn": anchor_record,
                        "dimension_scores": dim_scores,
                        "dimension_notes": dim_notes,
                    }
                )
                if live_provider is None and http_resp.status_code in (429, 502, 503, 504):
                    stop_live_on_quota_or_transport = True
                continue

            body = http_resp.json()
            usage = body.get("usage") or {}
            in_tok = int(usage.get("input_tokens") or 0)
            out_tok = int(usage.get("completion_tokens") or 0)
            tot_tok = int(usage.get("total_tokens") or 0)
            total_input_tokens += in_tok
            total_completion_tokens += out_tok
            total_tokens += tot_tok
            inf_lat_s = float(body.get("latency_seconds") or 0.0)
            total_inference_latency_s += inf_lat_s
            if body.get("was_truncated"):
                truncation_count += 1

            exec_state = classify_live_execution_state(
                http_status=http_resp.status_code,
                chat_response=body,
                locally_attempted_calls=primary_delta.locally_attempted_inference_calls,
                local_quota_rejections=primary_delta.local_quota_guard_rejections,
                provider_error_count=primary_delta.provider_errors,
                provider_rate_limit_error_count=primary_delta.provider_rate_limit_errors,
                successful_provider_completions=primary_delta.successful_provider_completions,
            )

            # Update case-level ledger classifications cleanly.
            if exec_state == CaseExecutionState.EXECUTED_ZERO_INFERENCE:
                provider_owner.ledger.zero_inference_responses += 1
            if exec_state in (
                CaseExecutionState.PROVIDER_ERROR_FALLBACK,
                CaseExecutionState.QUOTA_AWARE_FALLBACK,
            ):
                provider_owner.ledger.deterministic_fallbacks += 1
            if exec_state == CaseExecutionState.LIVE_ATTEMPT_REJECTED_OUTPUT:
                provider_owner.ledger.deterministic_fallbacks += 1
                if not body.get("was_truncated"):
                    provider_owner.ledger.truncated_or_rejected_model_outputs += 1

            # Capture retrieved (pre-budget), supplied (post-budget), and cited sources separately!
            retrieved_passages = active_retriever.extract_retrieved_pre_budget_passages()
            supplied_passages, supplied_summary = active_evidence_obs.extract_supplied_evidence(
                provider_observer=provider_owner
            )
            cited_sources = list(body.get("knowledge_citations") or [])

            dim_scores, dim_notes = score_case_14_dimensions(
                case_spec=case,
                chat_response=body,
                http_status=http_resp.status_code,
                execution_state=exec_state,
                supplied_evidence_passages=supplied_passages,
                retrieved_evidence_passages=retrieved_passages,
                completeness_rubric=rubric,
            )

            final_case_delta = provider_owner.delta_since(case_ledger_before)
            record = {
                "case_id": case["case_id"],
                "origin": case["origin"],
                "split": case["split"],
                "category": case["category"],
                "live_pilot_slot": case.get("live_pilot_slot"),
                "policy_mode": policy_mode,
                "question": case["question"],
                "execution_state": exec_state.value,
                "counts_as_live_model_intelligence": is_live_model_intelligence_state(exec_state),
                "http_status": http_resp.status_code,
                "expected_route": case.get("expected_route"),
                "actual_route": body.get("query_route"),
                "routing_reason_code": body.get("routing_reason_code"),
                "retrieval_status": body.get("retrieval_status"),
                "generation_status": body.get("generation_status"),
                "explanation_status": body.get("explanation_status"),
                "citation_validation_status": body.get("citation_validation_status"),
                "grounding_verification_status": body.get("grounding_verification_status"),
                "grounding_verification_issues": body.get("grounding_verification_issues"),
                "calculator_verification_status": body.get("calculator_verification_status"),
                "calculator_verification_issues": body.get("calculator_verification_issues"),
                "sources_human_approved": body.get("sources_human_approved"),
                "cited_source_ids": body.get("cited_source_ids"),
                "retrieved_source_ids": body.get("retrieved_source_ids"),
                "contains_unreviewed_preview_evidence": body.get("contains_unreviewed_preview_evidence"),
                "contains_historical_evidence": body.get("contains_historical_evidence"),
                "approved_for_production_use": body.get("approved_for_production_use"),
                "is_evidence_only_fallback": body.get("is_evidence_only_fallback"),
                "was_truncated": body.get("was_truncated"),
                "attempted_live_requests": final_case_delta.locally_attempted_inference_calls,
                "case_request_accounting": final_case_delta.to_dict(),
                "inference_latency_seconds": inf_lat_s,
                "wall_latency_seconds": wall_latency_s,
                "pacing_wait_seconds": round(case_pacing_s, 2),
                "usage": usage,
                "rate_limit_info": body.get("rate_limit_info"),
                "calculations": body.get("calculations"),
                "failed_tool_calls": body.get("failed_tool_calls"),
                "knowledge_citations": cited_sources,
                "retrieved_evidence_passages": retrieved_passages,
                "supplied_evidence_passages": supplied_passages,
                "supplied_context_summary": supplied_summary,
                "cited_evidence_sources": cited_sources,
                "reply": body.get("reply"),
                "calculation_summary_text": body.get("calculation_summary_text"),
                "knowledge_explanation_text": body.get("knowledge_explanation_text"),
                "anchor_turn": anchor_record,
                "dimension_scores": dim_scores,
                "dimension_notes": dim_notes,
            }
            case_records.append(record)

            if primary_delta.locally_attempted_inference_calls > 0:
                post_wait = _compute_pacing_wait_seconds(body.get("rate_limit_info"))
                await sleep_fn(post_wait)
                total_pacing_wait_s += post_wait

    executed_live = [
        r for r in case_records if r.get("counts_as_live_model_intelligence") is True
    ]
    executed_zero = [
        r
        for r in case_records
        if r["execution_state"] == CaseExecutionState.EXECUTED_ZERO_INFERENCE.value
    ]
    fallback_cases = [
        r
        for r in case_records
        if r["execution_state"]
        in (
            CaseExecutionState.PROVIDER_ERROR_FALLBACK.value,
            CaseExecutionState.QUOTA_AWARE_FALLBACK.value,
        )
    ]
    pending_cases = [
        r for r in case_records if r["execution_state"] == CaseExecutionState.PENDING.value
    ]

    return {
        "evaluation_mode": "controlled_live_pilot",
        "evaluation_harness_version": "Phase 5.3 (FC-005 + FC-006 + E2E-H28 source-mapping audit)",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "baseline_phase": dataset["baseline_phase"],
        "model_id": provider_owner.model_id,
        "max_live_requests_ceiling": max_live_requests,
        "actual_live_requests_attempted": provider_owner.ledger.locally_attempted_inference_calls,
        "request_accounting": provider_owner.ledger.to_dict(),
        "lifecycle_verification": {
            "lifespan_started_apps": harness.lifespan_started,
            "lifespan_stopped_apps": harness.lifespan_stopped,
            "owned_provider_close_count": provider_owner.owned_close_count,
            "borrowed_provider_closes_ignored": provider_owner.borrowed_close_ignored_count,
        },
        "dataset_total_cases": len(cases),
        "execution_state_counts": dict(Counter(r["execution_state"] for r in case_records)),
        "fallback_reliability_summary": aggregate_fallback_reliability(case_records),
        "operational_metrics": {
            "total_input_tokens": total_input_tokens,
            "total_completion_tokens": total_completion_tokens,
            "total_tokens": total_tokens,
            "total_inference_latency_seconds": round(total_inference_latency_s, 3),
            "total_pacing_wait_seconds": round(total_pacing_wait_s, 3),
            "truncation_count": truncation_count,
            "provider_error_count": provider_owner.ledger.provider_errors,
            **footprint,
        },
        "dimension_summary_live_cases": aggregate_dimension_summary(executed_live),
        "dimension_summary_fallback_cases": aggregate_dimension_summary(fallback_cases),
        "dimension_summary_zero_inference_cases": aggregate_dimension_summary(executed_zero),
        "pending_case_ids": [r["case_id"] for r in pending_cases],
        "cases": case_records,
    }


def run_live_pilot_evaluation(
    *,
    dataset_path: Path = DEFAULT_DATASET_PATH,
    max_live_requests: int = HARD_LIVE_REQUEST_CEILING,
) -> dict[str, Any]:
    """Synchronous entry point running the controlled live pilot on one persistent loop."""
    return asyncio.run(
        run_live_pilot_evaluation_async(
            dataset_path=dataset_path,
            max_live_requests=max_live_requests,
        )
    )


def render_markdown_report(report: dict[str, Any]) -> str:
    """Render a concise, human-inspectable Markdown evaluation report."""
    mode = report["evaluation_mode"]
    harness_ver = report.get("evaluation_harness_version", "Phase 4.6")
    lines: list[str] = [
        f"# Finance Copilot — Integrated Evaluation Report (`{mode}`)",
        "",
        f"- **Generated (UTC):** `{report['generated_at_utc']}`",
        f"- **Harness Version:** `{harness_ver}`",
        f"- **Baseline:** {report['baseline_phase']}",
        f"- **Total Dataset Cases:** `{report['dataset_total_cases']}`",
        f"- **Execution State Counts:** `{json.dumps(report['execution_state_counts'])}`",
    ]
    if "request_accounting" in report:
        lines.append(f"- **Request Accounting:** `{json.dumps(report['request_accounting'])}`")
    if "fallback_reliability_summary" in report:
        lines.append(
            f"- **Fallback Reliability (Separate from Live Answer Quality):** "
            f"`{json.dumps(report['fallback_reliability_summary'])}`"
        )
    if "actual_live_requests_attempted" in report:
        lines.append(
            f"- **Locally Attempted Live Requests / Ceiling:** "
            f"`{report['actual_live_requests_attempted']} / {report['max_live_requests_ceiling']}`"
        )
        ops = report["operational_metrics"]
        lines.append(
            f"- **Live Tokens (In / Out / Total):** "
            f"`{ops['total_input_tokens']} / {ops['total_completion_tokens']} / {ops['total_tokens']}`"
        )
        lines.append(
            f"- **Inference Latency vs. Rate-Limit Pacing:** "
            f"`{ops['total_inference_latency_seconds']}s` inference vs. `{ops['total_pacing_wait_seconds']}s` pacing"
        )
        lines.append(
            f"- **Knowledge Corpus Footprint:** `{ops['knowledge_dir_disk_bytes']}` bytes "
            f"(`{ops['knowledge_dir_disk_kb']} KB`), `{ops['chunk_count']}` chunks, "
            f"incremental RAM `{ops['incremental_ram_mb']} MB`"
        )
    else:
        ops = report["operational_footprint"]
        lines.append(
            f"- **Knowledge Corpus Footprint:** `{ops['knowledge_dir_disk_bytes']}` bytes "
            f"(`{ops['knowledge_dir_disk_kb']} KB`), `{ops['chunk_count']}` chunks, "
            f"incremental RAM `{ops['incremental_ram_mb']} MB`"
        )

    lines.extend(["", "## Per-Dimension Status Breakdown (No Single Inflated Overall %)", ""])
    summary_key = (
        "dimension_summary_live_cases"
        if "dimension_summary_live_cases" in report
        else "dimension_summary_all_offline"
    )
    dim_summary = report[summary_key]
    lines.append("| Dimension | PASS | PARTIAL | FAIL | NEEDS_HUMAN_REVIEW | NOT_APPLICABLE |")
    lines.append("| --- | ---: | ---: | ---: | ---: | ---: |")
    for dim in ALL_14_DIMENSIONS:
        row = dim_summary[dim]
        lines.append(
            f"| `{dim}` | {row['PASS']} | {row['PARTIAL']} | {row['FAIL']} | "
            f"{row['NEEDS_HUMAN_REVIEW']} | {row['NOT_APPLICABLE']} |"
        )

    lines.extend(["", "## Executed Case Details", ""])
    for rec in report["cases"]:
        if rec["execution_state"] == CaseExecutionState.PENDING.value:
            continue
        lines.append(
            f"### {rec['case_id']} (`{rec['split']}` · `{rec['category']}` · `{rec['execution_state']}`)"
        )
        lines.append(
            f"- **Route:** expected=`{rec.get('expected_route')}` | "
            f"actual=`{rec.get('actual_route')}` (`{rec.get('routing_reason_code')}`)"
        )
        if rec.get("attempted_live_requests") is not None:
            lines.append(
                f"- **Calls / Latency / Tokens:** calls=`{rec['attempted_live_requests']}` | "
                f"inference=`{rec.get('inference_latency_seconds')}s` | pacing=`{rec.get('pacing_wait_seconds')}s` | "
                f"usage=`{rec.get('usage')}`"
            )
        non_na = {
            k: v
            for k, v in rec["dimension_scores"].items()
            if v != "NOT_APPLICABLE"
        }
        lines.append(f"- **Dimension Scores:** `{json.dumps(non_na)}`")
        if rec.get("dimension_notes"):
            lines.append(f"- **Notes:** `{json.dumps(rec['dimension_notes'])}`")
        if rec.get("supplied_context_summary"):
            lines.append(
                f"- **Evidence Separation:** retrieved=`{len(rec.get('retrieved_evidence_passages') or [])}` | "
                f"supplied=`{len(rec.get('supplied_evidence_passages') or [])}` "
                f"(dropped=`{rec['supplied_context_summary']['dropped_source_count']}`, "
                f"clipped=`{rec['supplied_context_summary']['any_passage_clipped_for_budget']}`, "
                f"boundary_parity=`{rec['supplied_context_summary']['provider_boundary_parity_verified']}`) | "
                f"cited=`{len(rec.get('cited_evidence_sources') or [])}`"
            )
        if rec.get("reply"):
            lines.extend(["", "**Actual Reply:**", "", "```text", str(rec["reply"]), "```"])
        if rec.get("supplied_evidence_passages"):
            lines.append("")
            lines.append(
                f"**Actual Supplied Evidence Passages ({len(rec['supplied_evidence_passages'])}):**"
            )
            for p in rec["supplied_evidence_passages"]:
                lines.append(
                    f"- `[{p['source_id']}]` `{p['document_id']}` ({p['source_location']}, "
                    f"clipped={p.get('text_was_truncated_for_budget', False)}): "
                    f"{p['evidence_text'][:220].replace(chr(10), ' ')}..."
                )
        lines.append("")

    return "\n".join(lines) + "\n"


def save_timestamped_report(report: dict[str, Any], *, prefix: str) -> tuple[Path, Path]:
    """Write timestamped JSON + Markdown artifacts without overwriting historical results."""
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%SZ")
    json_path = RESULTS_DIR / f"{prefix}_{stamp}.json"
    md_path = RESULTS_DIR / f"{prefix}_{stamp}.md"
    json_path.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    md_path.write_text(render_markdown_report(report), encoding="utf-8")
    return json_path, md_path


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Finance Copilot Phase 5.0 Hardened End-to-End Evaluation Runner"
    )
    parser.add_argument(
        "--mode",
        choices=("offline", "live-pilot"),
        default="offline",
        help="Execution mode: 'offline' (0 live calls) or 'live-pilot' (max 16 live Groq calls).",
    )
    parser.add_argument(
        "--max-live-requests",
        type=int,
        default=HARD_LIVE_REQUEST_CEILING,
        help="Hard programmatic ceiling on attempted live Groq requests (max 16).",
    )
    parser.add_argument(
        "--no-save",
        action="store_true",
        help="Do not write timestamped report files (useful for dry inspection).",
    )
    args = parser.parse_args()

    if args.mode == "offline":
        report = run_offline_evaluation()
        prefix = "e2e_eval_offline"
    else:
        report = run_live_pilot_evaluation(max_live_requests=args.max_live_requests)
        prefix = "e2e_eval_live_pilot"

    if not args.no_save:
        json_path, md_path = save_timestamped_report(report, prefix=prefix)
        print(f"Saved JSON report: {json_path}")
        print(f"Saved Markdown report: {md_path}")
    else:
        print(json.dumps(report["execution_state_counts"], indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
