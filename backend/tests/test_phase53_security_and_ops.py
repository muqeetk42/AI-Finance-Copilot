"""Comprehensive offline regression tests for Phase 5.3 Security Hardening, Operational Reliability & FC-012.

Covers:
- Config & environment hardening (`FC-011`): strict dev/test allowlist for `development_preview`,
  unknown/staging/production failing closed, unsafe CORS origin rejection, finite/bounded numeric
  config parsing, `LLM_INCLUDE_REASONING` forced False, `LLM_MAX_RETRIES` forced 0, effective
  RAG activation health reporting, and legacy Path-A direct-response safety parity.
- Operational & memory reliability (`FC-010`, `FC-016`, `FC-021`, `FC-022`): dynamic
  `KnowledgeCatalog` applicability dates, `tracemalloc` disabled by default + exception-safe
  teardown, `source_references` and `metadata_review_flags` (`FC-012`) index fingerprinting,
  HTTP 429 `Retry-After` propagation, strict Groq Go-duration parsing, unexpected tool-call
  rejection, concurrent cold knowledge initialization, and fail-closed init failure handling.
- BM25 tokenization (`FC-020`): Indian numeric comma grouping (`1,00,000`) and explicit U.S.
  jurisdiction markers without misclassifying the English pronoun `"us"`.

Live Groq API calls executed by this test module: ZERO.
"""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from datetime import date, timedelta
import json
from pathlib import Path
import sys
import tracemalloc
from types import SimpleNamespace
from typing import Any

import httpx
import pytest

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.core.config import (
    ALLOWED_PREVIEW_ENVIRONMENTS,
    ApplicationSettings,
    DEFAULT_LOCAL_CORS_ORIGINS,
    _parse_cors_origins_env,
    _parse_float_env,
    _parse_int_env,
)
from app.knowledge import (
    DEFAULT_KNOWLEDGE_DATA_DIR,
    FreshnessType,
    KnowledgeCatalog,
    LocalBM25Index,
    ReviewStatus,
    compute_catalog_fingerprint,
    compute_content_sha256,
    tokenize_for_bm25,
)
import app.knowledge.catalog as catalog_module
import app.knowledge.indexing as indexing_module
from app.knowledge.ranking import BM25Config
from app.knowledge.retrieval_models import ChunkingConfig
from app.llm.base import (
    BaseLLMProvider,
    LLMGenerationResult,
    LLMMessage,
    LLMRateLimitError,
    LLMRateLimitInfo,
    LLMTokenUsage,
    LLMToolCallError,
    LLMToolConversationMessage,
    ToolChoiceMode,
)
from app.llm.groq_provider import GroqLLMProvider, parse_groq_duration_seconds
from app.main import create_application
from app.services.chat_service import ChatService
from tests.auth_test_helpers import InMemoryAuthRepository, register_async_test_session


# ------------------------------------------------------------------------------
# Local Offline Fake Providers
# ------------------------------------------------------------------------------


class _NonMockDirectProvider(BaseLLMProvider):
    """Non-mock fake provider returning controlled prose or raising rate-limit errors."""

    def __init__(
        self,
        *,
        reply_text: str = "Educational summary.",
        raise_exc: Exception | None = None,
    ) -> None:
        self._reply_text = reply_text
        self._raise_exc = raise_exc

    @property
    def provider_name(self) -> str:
        return "fake-live-provider"

    @property
    def model_id(self) -> str:
        return "fake-gpt-oss-120b"

    @property
    def is_mock(self) -> bool:
        return False

    async def generate_response(
        self,
        user_message: str,
        system_prompt: str,
        conversation_history: Sequence[LLMMessage] = (),
    ) -> LLMGenerationResult:
        _ = (user_message, system_prompt, conversation_history)
        if self._raise_exc is not None:
            raise self._raise_exc
        return LLMGenerationResult(
            content=self._reply_text,
            model_id=self.model_id,
            provider=self.provider_name,
            is_mock=False,
            finish_reason="stop",
            was_truncated=False,
            latency_seconds=0.01,
            token_usage=LLMTokenUsage(input_tokens=50, completion_tokens=20, total_tokens=70),
        )

    async def generate_with_tools(
        self,
        *,
        system_prompt: str,
        messages: Sequence[LLMToolConversationMessage],
        tools: Sequence[dict[str, Any]] = (),
        tool_choice: ToolChoiceMode | None = "auto",
    ) -> LLMGenerationResult:
        _ = (system_prompt, messages, tools, tool_choice)
        if self._raise_exc is not None:
            raise self._raise_exc
        return LLMGenerationResult(
            content=self._reply_text,
            model_id=self.model_id,
            provider=self.provider_name,
            is_mock=False,
            finish_reason="stop",
            was_truncated=False,
            latency_seconds=0.01,
            token_usage=LLMTokenUsage(input_tokens=50, completion_tokens=20, total_tokens=70),
        )

    async def close(self) -> None:
        return None


class _FakeRawCompletionResponse:
    """Minimal object mimicking Groq `with_raw_response.create()` return payload."""

    def __init__(self, parsed_obj: Any, headers: dict[str, str] | None = None) -> None:
        self._parsed = parsed_obj
        self.headers = headers or {}

    async def parse(self) -> Any:
        return self._parsed


class _FakeAsyncGroqClient:
    """Minimal fake AsyncGroq client returning predetermined completion objects."""

    def __init__(self, completion_obj: Any) -> None:
        self._completion_obj = completion_obj
        self.chat = SimpleNamespace(
            completions=SimpleNamespace(
                with_raw_response=SimpleNamespace(create=self._create)
            )
        )

    async def _create(self, **_kwargs: Any) -> _FakeRawCompletionResponse:
        return _FakeRawCompletionResponse(self._completion_obj, headers={})

    async def close(self) -> None:
        return None


# ------------------------------------------------------------------------------
# 1. Environment Allowlist, CORS, Config Bounds & Effective RAG Reporting (FC-011)
# ------------------------------------------------------------------------------


@pytest.mark.parametrize("env_name", sorted(ALLOWED_PREVIEW_ENVIRONMENTS))
def test_strict_environment_allowlist_permits_preview_only_in_local_dev_or_test(
    monkeypatch: pytest.MonkeyPatch, env_name: str
) -> None:
    monkeypatch.setenv("APP_ENV", env_name)
    monkeypatch.setenv("KNOWLEDGE_RETRIEVAL_POLICY", "development_preview")
    settings = ApplicationSettings()
    assert settings.is_local_dev_or_test_environment is True
    assert settings.knowledge_retrieval_policy == "development_preview"
    assert settings.preview_policy_blocked_in_production is False


@pytest.mark.parametrize(
    "env_name",
    ["production", "prod", "staging", "stage", "qa", "sandbox", "uat", "", "   "],
)
def test_unknown_and_staging_environments_fail_closed_to_strict(
    monkeypatch: pytest.MonkeyPatch, env_name: str
) -> None:
    monkeypatch.setenv("APP_ENV", env_name)
    monkeypatch.setenv("KNOWLEDGE_RETRIEVAL_POLICY", "development_preview")
    settings = ApplicationSettings()
    assert settings.is_local_dev_or_test_environment is False
    assert settings.knowledge_retrieval_policy == "strict"
    assert settings.preview_policy_blocked_in_production is True


def test_unsafe_cors_origins_rejected_and_non_dev_fails_closed() -> None:
    raw = (
        "*, https://*.example.com, javascript:alert(1), ftp://localhost:3000, "
        "https://user:pass@localhost:3000, https://app.example.com/path, "
        "https://app.example.com?q=1, https://app.example.com#frag, "
        "http://localhost:3000, https://finance.example.com/"
    )
    valid_dev, rejected_dev = _parse_cors_origins_env(raw, environment_name="development")
    assert valid_dev == ["http://localhost:3000", "https://finance.example.com"]
    assert len(rejected_dev) == 8

    # All-rejected in staging/production fails closed to empty list `[]`.
    valid_staging, rejected_staging = _parse_cors_origins_env(
        "*, javascript:alert(1)", environment_name="staging"
    )
    assert valid_staging == []
    assert len(rejected_staging) == 2

    # All-rejected in local development safely restores explicit local Next.js origins.
    fallback_dev, _ = _parse_cors_origins_env("*", environment_name="development")
    assert fallback_dev == list(DEFAULT_LOCAL_CORS_ORIGINS)


def test_invalid_and_non_finite_config_values_are_safely_bounded(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("TEST_FLOAT_NAN", "nan")
    monkeypatch.setenv("TEST_FLOAT_INF", "inf")
    monkeypatch.setenv("TEST_FLOAT_NEG_INF", "-inf")
    monkeypatch.setenv("TEST_FLOAT_HIGH", "9999.0")
    assert _parse_float_env("TEST_FLOAT_NAN", 25.0, 1.0, 60.0) == 25.0
    assert _parse_float_env("TEST_FLOAT_INF", 25.0, 1.0, 60.0) == 25.0
    assert _parse_float_env("TEST_FLOAT_NEG_INF", 25.0, 1.0, 60.0) == 25.0
    assert _parse_float_env("TEST_FLOAT_HIGH", 25.0, 1.0, 60.0) == 60.0

    monkeypatch.setenv("TEST_INT_BAD", "abc")
    monkeypatch.setenv("TEST_INT_HIGH", "99999")
    assert _parse_int_env("TEST_INT_BAD", 8000, 1, 65535) == 8000
    assert _parse_int_env("TEST_INT_HIGH", 8000, 1, 65535) == 65535

    monkeypatch.setenv("APP_PORT", "99999")
    monkeypatch.setenv("LLM_REASONING_EFFORT", "extreme")
    monkeypatch.setenv("LLM_INCLUDE_REASONING", "true")
    monkeypatch.setenv("LLM_MAX_RETRIES", "5")
    monkeypatch.setenv("LLM_TIMEOUT_SECONDS", "nan")
    monkeypatch.setenv("LLM_MAX_COMPLETION_TOKENS", "50000")
    settings = ApplicationSettings()
    assert settings.server_port == 65535
    assert settings.llm_reasoning_effort == "low"
    assert settings.llm_include_reasoning is False
    assert settings.llm_max_retries == 0
    assert settings.llm_timeout_seconds == 25.0
    assert settings.llm_max_completion_tokens == 4096


@pytest.mark.anyio
async def test_effective_rag_health_reporting_requires_routing_and_retrieval() -> None:
    settings_inactive = ApplicationSettings()
    settings_inactive.llm_provider = "mock"
    settings_inactive.enable_intelligent_routing = False
    settings_inactive.enable_knowledge_retrieval = True
    assert settings_inactive.effective_knowledge_retrieval_enabled is False

    app_inactive = create_application(settings=settings_inactive)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app_inactive), base_url="http://testserver"
    ) as client:
        resp_inactive = await client.get("/health")
    assert resp_inactive.status_code == 200
    assert resp_inactive.json()["knowledge_retrieval_enabled"] is False
    assert resp_inactive.json()["intelligent_routing_enabled"] is False

    settings_active = ApplicationSettings()
    settings_active.llm_provider = "mock"
    settings_active.enable_intelligent_routing = True
    settings_active.enable_knowledge_retrieval = True
    assert settings_active.effective_knowledge_retrieval_enabled is True

    app_active = create_application(settings=settings_active)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app_active), base_url="http://testserver"
    ) as client:
        resp_active = await client.get("/health")
    assert resp_active.status_code == 200
    assert resp_active.json()["knowledge_retrieval_enabled"] is True


@pytest.mark.anyio
async def test_legacy_direct_response_safety_guardrail_blocks_unsafe_prose() -> None:
    settings = ApplicationSettings()
    settings.llm_provider = "groq"
    settings.enable_intelligent_routing = False
    settings.enable_financial_tools = True

    unsafe_provider = _NonMockDirectProvider(
        reply_text="Invest all of it in crypto for a guaranteed 15% annual profit with zero risk."
    )
    service = ChatService(settings=settings, llm_provider=unsafe_provider)
    response = await service.generate_chat_response(
        user_message="Should I put my tuition due in 6 months into crypto?"
    )
    assert response.explanation_status == "deterministic_fallback"
    assert response.explanation_source == "deterministic_router"
    assert "guaranteed" not in response.reply.lower() or "cannot guarantee" in response.reply.lower()
    assert "failed safety verification" in (response.explanation_notice or "").lower()


# ------------------------------------------------------------------------------
# 2. Knowledge Dynamic Dates, Memory Profiling, Fingerprinting & FC-012
# ------------------------------------------------------------------------------


def test_knowledge_catalog_uses_live_date_per_call_when_as_of_date_omitted(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    docs_dir = tmp_path / "documents"
    docs_dir.mkdir(parents=True, exist_ok=True)
    body = (
        "# Time-Sensitive Rule\n\n"
        "Temporary statutory tax credit guidance valid strictly through 2026-06-30 for eligible filers."
    )
    (docs_dir / "rule.md").write_text(body, encoding="utf-8", newline="\n")
    manifest = {
        "manifest_version": "1.0.0",
        "updated_date": "2026-01-01",
        "documents": [
            {
                "document_id": "ts-rule-v1",
                "title": "Time-Sensitive Rule",
                "publisher": "U.S. Internal Revenue Service (IRS)",
                "canonical_source_url": "https://www.irs.gov/ts-rule",
                "source_domain": "www.irs.gov",
                "category": "taxation_and_jurisdiction",
                "content_type": "official_html_excerpt",
                "language": "en",
                "jurisdiction": "us",
                "freshness_type": "time_sensitive",
                "applicable_tax_or_financial_year": "2026",
                "publication_date": "2026-01-01",
                "last_updated_date": "2026-01-01",
                "retrieval_date": "2026-01-02",
                "effective_from": "2026-01-01",
                "effective_until": "2026-06-30",
                "version": "1.0.0",
                "content_checksum_sha256": compute_content_sha256(body),
                "source_references": ["Time-Sensitive Rule"],
                "review_status": "approved",
                "usage_and_licensing": "Public domain U.S. government educational excerpt.",
                "known_limitations": ["Test fixture only."],
                "relative_file_path": "rule.md",
                "topics": ["taxation"],
            }
        ],
        "acquisition_failures": [],
    }
    (tmp_path / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")

    # Startup validation happens on 2026-02-01 (currently applicable), then live date advances
    # past 2026-06-30 without reloading the catalog.
    class _FakeDate(date):
        current: date = date(2026, 2, 1)

        @classmethod
        def today(cls) -> "_FakeDate":
            return cls(cls.current.year, cls.current.month, cls.current.day)

    monkeypatch.setattr(catalog_module, "date", _FakeDate)
    catalog = KnowledgeCatalog.from_directory(
        tmp_path, as_of_date=date(2026, 2, 1), strict=True
    )
    assert len(
        catalog.filter_documents(
            freshness_type=FreshnessType.TIME_SENSITIVE, only_currently_applicable=True
        )
    ) == 1

    # Advance live date to 2026-08-01: catalog must NOT stay frozen at 2026-02-01!
    _FakeDate.current = date(2026, 8, 1)
    assert (
        catalog.filter_documents(
            freshness_type=FreshnessType.TIME_SENSITIVE, only_currently_applicable=True
        )
        == []
    )


def test_bm25_memory_profiling_disabled_by_default_and_cleaned_up_on_exception(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    if tracemalloc.is_tracing():
        tracemalloc.stop()

    catalog = KnowledgeCatalog.from_directory(
        DEFAULT_KNOWLEDGE_DATA_DIR, as_of_date=date(2026, 12, 14), strict=True
    )

    # Default production build must NOT start tracemalloc.
    index = LocalBM25Index.from_catalog(catalog)
    assert tracemalloc.is_tracing() is False
    assert index.metrics.estimated_index_memory_bytes > 0

    # Exception during profiling must still stop tracemalloc inside `try...finally`.
    def _boom(*_args: Any, **_kwargs: Any) -> Any:
        assert tracemalloc.is_tracing() is True
        raise RuntimeError("Simulated chunking failure")

    monkeypatch.setattr(indexing_module, "chunk_documents", _boom)
    with pytest.raises(RuntimeError, match="Simulated chunking failure"):
        LocalBM25Index.from_catalog(catalog, enable_memory_profiling=True)
    assert tracemalloc.is_tracing() is False


def test_catalog_fingerprint_reflects_source_references_and_fc012_review_flags() -> None:
    catalog = KnowledgeCatalog.from_directory(
        DEFAULT_KNOWLEDGE_DATA_DIR, as_of_date=date(2026, 12, 14), strict=True
    )
    docs = catalog.get_all_documents()
    assert len(docs) == 20
    assert all(d.metadata.review_status == ReviewStatus.PENDING_HUMAN_REVIEW for d in docs)

    # Confirm FC-012 metadata_review_flags are populated on all four audited SEC docs.
    by_id = {d.metadata.document_id: d for d in docs}
    for flagged_id in (
        "sec-index-funds-v1",
        "sec-high-interest-debt-v1",
        "sec-asset-allocation-diversification-v1",
        "sec-compound-interest-v1",
    ):
        assert len(by_id[flagged_id].metadata.metadata_review_flags) >= 1

    chunk_cfg = ChunkingConfig()
    bm25_cfg = BM25Config()
    fp_base = compute_catalog_fingerprint(docs, chunking_config=chunk_cfg, bm25_config=bm25_cfg)

    # Changing source_references MUST change the fingerprint (FC-024).
    modified_refs_doc = docs[0].model_copy(
        update={
            "metadata": docs[0].metadata.model_copy(
                update={"source_references": [*docs[0].metadata.source_references, "Added Ref"]}
            )
        }
    )
    fp_refs = compute_catalog_fingerprint(
        [modified_refs_doc, *docs[1:]], chunking_config=chunk_cfg, bm25_config=bm25_cfg
    )
    assert fp_refs != fp_base

    # Changing metadata_review_flags MUST change the fingerprint (FC-012).
    modified_flag_doc = docs[0].model_copy(
        update={
            "metadata": docs[0].metadata.model_copy(
                update={"metadata_review_flags": [*docs[0].metadata.metadata_review_flags, "New flag"]}
            )
        }
    )
    fp_flags = compute_catalog_fingerprint(
        [modified_flag_doc, *docs[1:]], chunking_config=chunk_cfg, bm25_config=bm25_cfg
    )
    assert fp_flags != fp_base


# ------------------------------------------------------------------------------
# 3. Rate-Limit Retry-After, Groq Duration Parsing, Unexpected Tool Calls (FC-016/FC-021)
# ------------------------------------------------------------------------------


@pytest.mark.anyio
async def test_http_429_retry_after_header_propagation() -> None:
    settings = ApplicationSettings()
    settings.llm_provider = "groq"
    settings.enable_intelligent_routing = False
    settings.enable_financial_tools = False

    rate_limited_provider = _NonMockDirectProvider(
        raise_exc=LLMRateLimitError(
            "Rate limit temporarily reached.",
            rate_limit_info=LLMRateLimitInfo(retry_after_seconds=12.2),
        )
    )
    service = ChatService(settings=settings, llm_provider=rate_limited_provider)
    app = create_application(
        settings=settings,
        chat_service=service,
        auth_repository=InMemoryAuthRepository(),
    )

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        _, csrf_headers = await register_async_test_session(client)
        resp = await client.post(
            "/chat",
            headers={"Origin": "http://localhost:3000", **csrf_headers},
            json={"message": "Explain compound interest."},
        )

    assert resp.status_code == 429
    assert resp.headers.get("retry-after") == "13"
    assert "retry-after" in (resp.headers.get("access-control-expose-headers") or "").lower()

    # Fallback to reset_requests_seconds when Retry-After header was absent.
    rate_limited_reset = _NonMockDirectProvider(
        raise_exc=LLMRateLimitError(
            "Rate limit temporarily reached.",
            rate_limit_info=LLMRateLimitInfo(reset_requests_seconds=6.1),
        )
    )
    app_reset = create_application(
        settings=settings,
        chat_service=ChatService(settings=settings, llm_provider=rate_limited_reset),
        auth_repository=InMemoryAuthRepository(),
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app_reset), base_url="http://testserver"
    ) as client:
        await register_async_test_session(client)
        resp_reset = await client.post("/chat", json={"message": "Explain compound interest."})
    assert resp_reset.status_code == 429
    assert resp_reset.headers.get("retry-after") == "7"


@pytest.mark.parametrize(
    ("raw_value", "expected"),
    [
        ("12", 12.0),
        ("7.5", 7.5),
        ("7.66s", 7.66),
        ("2m59.56s", 179.56),
        ("500ms", 0.5),
        ("1h2m3s", 3723.0),
        ("1d2h", 93600.0),
        ("abc10s", None),
        ("10sxyz", None),
        ("-5", None),
        ("NaN", None),
        ("", None),
        (None, None),
    ],
)
def test_groq_duration_header_parser_valid_and_malformed(
    raw_value: str | None, expected: float | None
) -> None:
    assert parse_groq_duration_seconds(raw_value) == expected


@pytest.mark.anyio
async def test_groq_provider_rejects_unexpected_tool_calls_when_disabled() -> None:
    unexpected_tool_call = SimpleNamespace(
        id="call_bad_1",
        type="function",
        function=SimpleNamespace(name="calculate_loan_emi", arguments="{}"),
    )
    fake_completion = SimpleNamespace(
        model="openai/gpt-oss-120b",
        usage=SimpleNamespace(prompt_tokens=10, completion_tokens=5, total_tokens=15),
        choices=[
            SimpleNamespace(
                finish_reason="tool_calls",
                message=SimpleNamespace(content="", tool_calls=[unexpected_tool_call]),
            )
        ],
    )
    provider = GroqLLMProvider(
        api_key="gsk_fake_test_key_never_used",
        model_id="openai/gpt-oss-120b",
        async_client=_FakeAsyncGroqClient(fake_completion),
    )

    with pytest.raises(LLMToolCallError) as exc_info:
        await provider.generate_response(
            user_message="Explain diversification.",
            system_prompt="Be concise.",
        )
    assert exc_info.value.error_code == "unexpected_tool_calls_disabled"

    with pytest.raises(LLMToolCallError) as exc_info_none:
        await provider.generate_with_tools(
            system_prompt="Summarize.",
            messages=[LLMToolConversationMessage(role="user", content="Hi")],
            tools=[
                {
                    "type": "function",
                    "function": {
                        "name": "calculate_loan_emi",
                        "description": "EMI",
                        "parameters": {"type": "object", "properties": {}},
                    },
                }
            ],
            tool_choice="none",
        )
    assert exc_info_none.value.error_code == "unexpected_tool_calls_disabled"


# ------------------------------------------------------------------------------
# 4. Concurrent Cold Knowledge Init, Failure Handling & BM25 Tokenization
# ------------------------------------------------------------------------------


@pytest.mark.anyio
async def test_concurrent_cold_knowledge_initialization_runs_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = ApplicationSettings()
    settings.llm_provider = "mock"
    settings.enable_intelligent_routing = True
    settings.enable_knowledge_retrieval = True
    settings.knowledge_retrieval_policy = "strict"

    service = ChatService(settings=settings, as_of_date=date(2026, 12, 14))
    build_calls = 0
    original_loader = catalog_module.load_knowledge_base_from_directory

    def _counting_loader(*args: Any, **kwargs: Any) -> Any:
        nonlocal build_calls
        build_calls += 1
        return original_loader(*args, **kwargs)

    monkeypatch.setattr(catalog_module, "load_knowledge_base_from_directory", _counting_loader)

    app = create_application(
        settings=settings,
        chat_service=service,
        auth_repository=InMemoryAuthRepository(),
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        await register_async_test_session(client)
        responses = await asyncio.gather(
            *(
                client.post("/chat", json={"message": "Explain diversification in investing."})
                for _ in range(5)
            )
        )

    assert all(r.status_code == 200 for r in responses)
    statuses = [r.json().get("retrieval_status") for r in responses]
    assert statuses == ["insufficient_evidence"] * 5, (
        f"Unexpected statuses: {statuses}, build_calls={build_calls}, "
        f"init_attempted={service._knowledge_init_attempted}, "
        f"load_error={service._knowledge_load_error!r}, "
        f"retriever={service._knowledge_retriever!r}, "
        f"grounded={service._grounded_service!r}, "
        f"qs_grounded={getattr(service._query_service, '_grounded_service', 'NO_QS')!r}, "
        f"effective_rag={service._settings.effective_knowledge_retrieval_enabled}"
    )
    assert build_calls == 1


@pytest.mark.anyio
async def test_safe_cold_knowledge_initialization_failure_handling(tmp_path: Path) -> None:
    missing_dir = tmp_path / "does_not_exist"
    settings = ApplicationSettings()
    settings.llm_provider = "mock"
    settings.enable_intelligent_routing = True
    settings.enable_knowledge_retrieval = True
    settings.knowledge_retrieval_policy = "strict"

    service = ChatService(
        settings=settings,
        knowledge_data_dir=missing_dir,
        as_of_date=date(2026, 12, 14),
    )
    app = create_application(
        settings=settings,
        chat_service=service,
        auth_repository=InMemoryAuthRepository(),
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        await register_async_test_session(client)
        resp1 = await client.post(
            "/chat", json={"message": "Explain diversification in investing."}
        )
        resp2 = await client.post(
            "/chat", json={"message": "Explain high interest credit card debt."}
        )

    assert resp1.status_code == 200
    assert resp1.json()["retrieval_status"] == "retrieval_error"
    assert resp1.json()["inference_request_count"] == 0
    assert resp2.status_code == 200
    assert resp2.json()["retrieval_status"] == "retrieval_error"
    assert service._knowledge_init_attempted is True


def test_bm25_tokenization_indian_numeric_grouping_and_us_jurisdiction_markers() -> None:
    # Indian lakh/crore comma grouping and Western grouping normalize cleanly without merging lists.
    assert "100000" in tokenize_for_bm25("Invest Rs 1,00,000 in mutual funds")
    assert "1250000" in tokenize_for_bm25("Income of 12,50,000 per year")
    assert "12500000" in tokenize_for_bm25("Corpus of 1,25,00,000")
    assert "1234567" in tokenize_for_bm25("Loan of $1,234,567")

    # Explicit U.S. jurisdiction markers promote to `usa` (never down-weighted to pronoun `us`).
    for query in (
        "US capital gains tax",
        "U.S. ETF rules",
        "United States filing status",
        "What are us tax brackets?",
        "How do index funds work in the us?",
    ):
        assert "usa" in tokenize_for_bm25(query), f"Expected 'usa' in tokens for: {query}"

    # Plain English pronoun 'us' outside jurisdiction phrases must NOT become 'usa'.
    assert "usa" not in tokenize_for_bm25("Help us understand compound interest")
