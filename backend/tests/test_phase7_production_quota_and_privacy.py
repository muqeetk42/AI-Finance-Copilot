"""Phase 7 tests: Production config hardening, PostgreSQL shared quotas (FC-016),
in-flight coordinator edge cases, and account privacy/export/deletion cascades.

Safety guarantees:
- ZERO live Groq API calls.
- Real PostgreSQL tests target ONLY the isolated `finance_copilot_test` database and refuse
  to run against `finance_copilot` or any non-test database.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import os
from pathlib import Path
import ssl
from types import SimpleNamespace
from unittest.mock import AsyncMock
from urllib.parse import urlsplit
import uuid

from alembic import command as alembic_command
from alembic.config import Config as AlembicConfig
from dotenv import load_dotenv
import httpx
import pytest
from sqlalchemy import func, inspect, select

from app.core.config import ApplicationSettings
from app.db.models import (
    Conversation,
    FinancialGoal,
    FinancialProfile,
    LLMConcurrencyLease,
    Message,
    RateLimitCounter,
    User,
    UserSession,
)
from app.db.session import (
    _extract_asyncpg_ssl_and_clean_url,
    normalize_async_database_url,
)
from app.llm.base import (
    BaseLLMProvider,
    LLMGenerationResult,
    LLMMessage,
    LLMTokenUsage,
    LLMToolCall,
    LLMToolConversationMessage,
)
from app.main import create_application
from app.schemas.chat import ChatResponse
from app.services.chat_service import ChatService
from tests.auth_test_helpers import InMemoryAuthRepository

BACKEND_DIR = Path(__file__).resolve().parents[1]
load_dotenv(dotenv_path=BACKEND_DIR / ".env", override=False)

RAW_TEST_DATABASE_URL = os.getenv("TEST_DATABASE_URL", "").strip()
ALLOW_DESTRUCTIVE_TEST_DB = (
    os.getenv("ALLOW_DESTRUCTIVE_TEST_DB", "").strip().lower() == "true"
)


def _validated_isolated_test_db_url() -> str:
    normalized = normalize_async_database_url(RAW_TEST_DATABASE_URL)
    db_name = urlsplit(normalized).path.lstrip("/").lower()
    if db_name == "finance_copilot" or (
        "test" not in db_name and not ALLOW_DESTRUCTIVE_TEST_DB
    ):
        pytest.fail(
            f"Refusing destructive PostgreSQL test against non-test DB '{db_name}'. "
            "Target finance_copilot_test only."
        )
    return normalized


def _alembic_config_for_url(database_url: str) -> AlembicConfig:
    cfg = AlembicConfig(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    cfg.set_main_option("sqlalchemy.url", database_url)
    return cfg


def _build_pg_settings(db_url: str) -> ApplicationSettings:
    settings = ApplicationSettings()
    settings.environment_name = "test"
    settings.database_url = db_url
    settings.llm_provider = "mock"
    settings.enable_intelligent_routing = True
    settings.enable_financial_tools = True
    settings.enable_knowledge_retrieval = False
    settings.auth_allow_insecure_http_cookies = True
    settings.enable_shared_quota_enforcement = True
    settings.auth_login_rate_limit_max_attempts = 20
    settings.auth_login_rate_limit_window_seconds = 300
    return settings


# ------------------------------------------------------------------------------
# 1. Production Configuration, SSL URL Normalization & Security Headers (Offline)
# ------------------------------------------------------------------------------


def test_production_startup_validation_fails_closed_on_missing_or_unsafe_config(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("DATABASE_URL", "")
    monkeypatch.setenv("CORS_ORIGINS", "http://localhost:3000")
    monkeypatch.setenv("LLM_PROVIDER", "mock")
    monkeypatch.setenv("GROQ_API_KEY", "your_groq_api_key_here")
    monkeypatch.setenv("KNOWLEDGE_RETRIEVAL_POLICY", "development_preview")
    monkeypatch.setenv("ENABLE_SHARED_QUOTA_ENFORCEMENT", "false")

    bad_prod = ApplicationSettings()
    assert bad_prod.knowledge_retrieval_policy == "strict"
    assert bad_prod.effective_auth_cookie_secure is True
    assert bad_prod.enable_shared_quota_enforcement is True

    with pytest.raises(RuntimeError) as exc_info:
        create_application(settings=bad_prod)
    msg = str(exc_info.value)
    assert "DATABASE_URL" in msg
    assert "CORS_ORIGINS" in msg
    assert "LLM_PROVIDER='mock'" in msg

    # Valid production configuration passes startup validation and disables /docs & /redoc.
    monkeypatch.setenv(
        "DATABASE_URL",
        "postgresql://app_user:placeholder@db.example.com:5432/finance_copilot?sslmode=require",
    )
    monkeypatch.setenv("CORS_ORIGINS", "https://copilot.example.com")
    monkeypatch.setenv("LLM_PROVIDER", "groq")
    monkeypatch.setenv("GROQ_API_KEY", "gsk_valid_format_not_real_prod_check")
    good_prod = ApplicationSettings()
    good_prod.validate_production_configuration()

    prod_app = create_application(settings=good_prod)
    assert prod_app.docs_url is None
    assert prod_app.redoc_url is None
    assert prod_app.openapi_url is None


def test_asyncpg_sslmode_and_channel_binding_url_normalization() -> None:
    clean_url, ssl_ctx = _extract_asyncpg_ssl_and_clean_url(
        "postgresql://user:pw@ep-demo.neon.tech/neondb?sslmode=require&channel_binding=require"
    )
    assert clean_url == "postgresql+asyncpg://user:pw@ep-demo.neon.tech/neondb"
    assert isinstance(ssl_ctx, ssl.SSLContext)

    clean_local, local_ssl = _extract_asyncpg_ssl_and_clean_url(
        "postgresql+asyncpg://user:pw@localhost:5432/finance_copilot"
    )
    assert clean_local == "postgresql+asyncpg://user:pw@localhost:5432/finance_copilot"
    assert local_ssl is None


@pytest.mark.anyio
async def test_security_headers_and_controlled_registration_gate() -> None:
    settings = ApplicationSettings()
    settings.environment_name = "test"
    settings.auth_allow_insecure_http_cookies = True
    settings.allow_public_registration = False

    app = create_application(
        settings=settings,
        auth_repository=InMemoryAuthRepository(),
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://localhost:8000",
    ) as client:
        health = await client.get("/health")
        assert health.status_code == 200
        assert health.headers["X-Content-Type-Options"] == "nosniff"
        assert health.headers["X-Frame-Options"] == "DENY"
        assert health.headers["Referrer-Policy"] == "strict-origin-when-cross-origin"
        assert health.json()["public_registration_enabled"] is False

        reg_blocked = await client.post(
            "/auth/register",
            headers={"Origin": "http://localhost:3000"},
            json={
                "display_name": "Blocked User",
                "email": "blocked@example.com",
                "password": "blocked strong passphrase",
            },
        )
        assert reg_blocked.status_code == 403
        assert "disabled" in reg_blocked.json()["detail"].lower()


@pytest.mark.anyio
async def test_in_flight_coordinator_handles_leader_cancellation_and_exception_recovery() -> None:
    from app.api.chat_execution import execute_authenticated_chat_turn
    from app.services.conversation_service import InFlightTurnCoordinator

    settings = ApplicationSettings()
    settings.environment_name = "test"
    settings.database_url = ""
    settings.enable_shared_quota_enforcement = False

    conv_id = uuid.uuid4()
    user_id = uuid.uuid4()

    class _StubConvService:
        def __init__(self) -> None:
            self.in_flight_coordinator = InFlightTurnCoordinator()

        async def prepare_turn(self, **_kwargs):
            return [], None

        async def persist_completed_exchange(self, *, chat_response, conversation_id, **_kwargs):
            return chat_response.model_copy(
                update={"conversation_id": conversation_id, "message_id": uuid.uuid4()}
            )

    class _StubProfileService:
        async def get_profile_snapshot_for_ai(self, _user_id):
            return None

    entered = asyncio.Event()
    mode = {"behavior": "hang"}

    class _ControlledChatService(ChatService):
        async def generate_chat_response(self, **_kwargs) -> ChatResponse:
            entered.set()
            if mode["behavior"] == "hang":
                await asyncio.sleep(10)
            if mode["behavior"] == "fail":
                raise RuntimeError("transient test failure")
            return ChatResponse(
                reply="Recovered successfully.",
                is_mock=True,
                disclaimer="Educational only.",
                timestamp=datetime.now(timezone.utc),
                provider="mock",
            )

    conv_srv = _StubConvService()
    prof_srv = _StubProfileService()
    chat_srv = _ControlledChatService(settings=settings)

    # 1. Leader cancelled -> waiter also receives CancelledError and key is released.
    t_leader = asyncio.create_task(
        execute_authenticated_chat_turn(
            user_id=user_id,
            user_message="Cancel test",
            fallback_client_history=[],
            conversation_id=conv_id,
            client_request_id="req-cancel-1",
            chat_service=chat_srv,
            profile_service=prof_srv,  # type: ignore[arg-type]
            conversation_service=conv_srv,  # type: ignore[arg-type]
            settings=settings,
        )
    )
    await entered.wait()
    t_waiter = asyncio.create_task(
        execute_authenticated_chat_turn(
            user_id=user_id,
            user_message="Cancel test",
            fallback_client_history=[],
            conversation_id=conv_id,
            client_request_id="req-cancel-1",
            chat_service=chat_srv,
            profile_service=prof_srv,  # type: ignore[arg-type]
            conversation_service=conv_srv,  # type: ignore[arg-type]
            settings=settings,
        )
    )
    await asyncio.sleep(0.01)
    t_leader.cancel()
    with pytest.raises(asyncio.CancelledError):
        await t_leader
    with pytest.raises(asyncio.CancelledError):
        await t_waiter

    # 2. Leader exception -> propagates to waiter, releases key, subsequent retry succeeds!
    mode["behavior"] = "fail"
    with pytest.raises(RuntimeError, match="transient test failure"):
        await execute_authenticated_chat_turn(
            user_id=user_id,
            user_message="Fail test",
            fallback_client_history=[],
            conversation_id=conv_id,
            client_request_id="req-cancel-1",
            chat_service=chat_srv,
            profile_service=prof_srv,  # type: ignore[arg-type]
            conversation_service=conv_srv,  # type: ignore[arg-type]
            settings=settings,
        )

    mode["behavior"] = "ok"
    recovered = await execute_authenticated_chat_turn(
        user_id=user_id,
        user_message="Retry after failure",
        fallback_client_history=[],
        conversation_id=conv_id,
        client_request_id="req-cancel-1",
        chat_service=chat_srv,
        profile_service=prof_srv,  # type: ignore[arg-type]
        conversation_service=conv_srv,  # type: ignore[arg-type]
        settings=settings,
    )
    assert recovered.reply == "Recovered successfully."


# ------------------------------------------------------------------------------
# 2. Real PostgreSQL Shared Quota, Concurrency, Restart Persistence & Account Privacy
# ------------------------------------------------------------------------------


@pytest.mark.skipif(
    not RAW_TEST_DATABASE_URL,
    reason="Requires an isolated PostgreSQL TEST_DATABASE_URL environment variable.",
)
@pytest.mark.anyio
async def test_phase7_real_postgres_shared_quota_concurrency_and_account_privacy() -> None:
    db_url = _validated_isolated_test_db_url()

    # Step 1: Migrate cleanly from base -> 0002 -> 0003 (preserving existing users across 0003).
    await asyncio.to_thread(
        alembic_command.downgrade, _alembic_config_for_url(db_url), "base"
    )
    await asyncio.to_thread(
        alembic_command.upgrade,
        _alembic_config_for_url(db_url),
        "0002_profiles_and_conversations",
    )
    await asyncio.to_thread(
        alembic_command.upgrade, _alembic_config_for_url(db_url), "head"
    )

    class _CountingTwoRoundToolProvider(BaseLLMProvider):
        """Mock provider emitting 2 inference calls for EMI questions (Round 1 + Round 2)."""

        def __init__(self) -> None:
            self.dispatch_count = 0
            self.gate_entered: asyncio.Event | None = None
            self.gate_release: asyncio.Event | None = None

        @property
        def provider_name(self) -> str:
            return "groq"

        @property
        def model_id(self) -> str:
            return "openai/gpt-oss-120b"

        @property
        def is_mock(self) -> bool:
            return False

        async def generate_response(
            self,
            user_message: str,
            system_prompt: str,
            conversation_history=(),
        ) -> LLMGenerationResult:
            self.dispatch_count += 1
            if self.gate_entered is not None and self.gate_release is not None:
                self.gate_entered.set()
                await self.gate_release.wait()
            return LLMGenerationResult(
                content=f"Educational reply #{self.dispatch_count} (general concept).",
                model_id=self.model_id,
                provider=self.provider_name,
                is_mock=False,
                finish_reason="stop",
                was_truncated=False,
                latency_seconds=0.01,
                token_usage=LLMTokenUsage(10, 10, 20),
            )

        async def generate_with_tools(
            self,
            *,
            system_prompt: str,
            messages: list[LLMToolConversationMessage] | tuple[LLMToolConversationMessage, ...],
            tools=(),
            tool_choice="auto",
        ) -> LLMGenerationResult:
            self.dispatch_count += 1
            if self.gate_entered is not None and self.gate_release is not None:
                self.gate_entered.set()
                await self.gate_release.wait()
            has_tool_result = any(m.role == "tool" for m in messages)
            if not has_tool_result and tools and tool_choice != "none":
                return LLMGenerationResult(
                    content="",
                    model_id=self.model_id,
                    provider=self.provider_name,
                    is_mock=False,
                    finish_reason="tool_calls",
                    was_truncated=False,
                    latency_seconds=0.01,
                    token_usage=LLMTokenUsage(10, 10, 20),
                    tool_calls=(
                        LLMToolCall(
                            tool_call_id="call_emi_q1",
                            tool_name="calculate_loan_emi",
                            raw_arguments_json='{"principal":"10000","nominal_annual_rate_percent":"10","duration_months":12}',
                        ),
                    ),
                )
            return LLMGenerationResult(
                content="Your monthly EMI is $879.16 over 12 months at 10% annual interest.",
                model_id=self.model_id,
                provider=self.provider_name,
                is_mock=False,
                finish_reason="stop",
                was_truncated=False,
                latency_seconds=0.01,
                token_usage=LLMTokenUsage(10, 10, 20),
            )

    settings = _build_pg_settings(db_url)
    settings.quota_user_hourly_inference_limit = 3
    settings.quota_user_daily_inference_limit = 10
    settings.quota_global_hourly_inference_limit = 4
    settings.quota_global_daily_inference_limit = 4
    settings.quota_max_concurrent_inferences = 1
    settings.quota_max_concurrent_per_user = 1

    provider_one = _CountingTwoRoundToolProvider()
    app_one = create_application(
        settings=settings,
        chat_service=ChatService(settings=settings, llm_provider=provider_one),
    )

    try:
        # Confirm both Phase 7 tables exist in PostgreSQL.
        async with app_one.state.database_manager.session_scope() as session:
            conn = await session.connection()
            tables = set(await conn.run_sync(lambda sc: inspect(sc).get_table_names()))
            assert {"rate_limit_counters", "llm_concurrency_leases"}.issubset(tables)

        async with (
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app_one),
                base_url="http://localhost:8000",
            ) as alice_client,
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app_one),
                base_url="http://localhost:8000",
            ) as bob_client,
        ):
            reg_alice = await alice_client.post(
                "/auth/register",
                headers={"Origin": "http://localhost:3000"},
                json={
                    "display_name": "Alice Quota",
                    "email": "alice.phase7@example.com",
                    "password": "alice phase7 strong passphrase",
                },
            )
            assert reg_alice.status_code == 201
            alice_csrf = reg_alice.json()["csrf_token"]
            alice_id = uuid.UUID(reg_alice.json()["user"]["id"])

            reg_bob = await bob_client.post(
                "/auth/register",
                headers={"Origin": "http://localhost:3000"},
                json={
                    "display_name": "Bob Quota",
                    "email": "bob.phase7@example.com",
                    "password": "bob phase7 strong passphrase",
                },
            )
            assert reg_bob.status_code == 201
            bob_csrf = reg_bob.json()["csrf_token"]
            bob_id = uuid.UUID(reg_bob.json()["user"]["id"])

            # Non-AI actions MUST consume ZERO inference quota!
            assert (
                await alice_client.put(
                    "/profile",
                    headers={"Origin": "http://localhost:3000", "X-CSRF-Token": alice_csrf},
                    json={
                        "preferred_currency": "USD",
                        "monthly_income": "6500.00",
                        "monthly_essential_expenses": "2500.00",
                        "personalization_enabled": True,
                    },
                )
            ).status_code == 200
            assert (
                await alice_client.post(
                    "/goals",
                    headers={"Origin": "http://localhost:3000", "X-CSRF-Token": alice_csrf},
                    json={
                        "name": "Safety Net",
                        "category": "emergency_fund",
                        "target_amount": "15000.00",
                        "currency": "USD",
                        "current_saved_amount": "5000.00",
                    },
                )
            ).status_code == 201
            assert (await alice_client.get("/dashboard")).status_code == 200
            conv_a = await alice_client.post(
                "/conversations",
                headers={"Origin": "http://localhost:3000", "X-CSRF-Token": alice_csrf},
                json={"title": "Alice Quota Thread"},
            )
            assert conv_a.status_code == 201
            conv_a_id = conv_a.json()["id"]

            conv_b = await bob_client.post(
                "/conversations",
                headers={"Origin": "http://localhost:3000", "X-CSRF-Token": bob_csrf},
                json={"title": "Bob Thread"},
            )
            assert conv_b.status_code == 201
            conv_b_id = conv_b.json()["id"]

            async with app_one.state.database_manager.session_scope() as session:
                llm_rows = (
                    await session.execute(
                        select(RateLimitCounter).where(
                            RateLimitCounter.scope.like("llm_%")
                        )
                    )
                ).scalars().all()
                assert llm_rows == []

            # 1. Two-round tool call counts 2 actual inference attempts (Round 1 + Round 2).
            emi_res = await alice_client.post(
                f"/conversations/{conv_a_id}/messages",
                headers={"Origin": "http://localhost:3000", "X-CSRF-Token": alice_csrf},
                json={
                    "message": "Calculate loan EMI for $10,000 at 10% over 12 months.",
                    "client_request_id": "req-emi-1",
                },
            )
            assert emi_res.status_code == 200
            assert provider_one.dispatch_count == 2

            # Duplicate replay with same client_request_id consumes ZERO additional quota.
            emi_dup = await alice_client.post(
                f"/conversations/{conv_a_id}/messages",
                headers={"Origin": "http://localhost:3000", "X-CSRF-Token": alice_csrf},
                json={
                    "message": "Calculate loan EMI for $10,000 at 10% over 12 months.",
                    "client_request_id": "req-emi-1",
                },
            )
            assert emi_dup.status_code == 200
            assert provider_one.dispatch_count == 2

            # 2. Bounded concurrency: hold Alice's 3rd inference open -> Bob hits 429 concurrency cap!
            provider_one.gate_entered = asyncio.Event()
            provider_one.gate_release = asyncio.Event()
            alice_third_task = asyncio.create_task(
                alice_client.post(
                    f"/conversations/{conv_a_id}/messages",
                    headers={"Origin": "http://localhost:3000", "X-CSRF-Token": alice_csrf},
                    json={
                        "message": "Hello, how can you help me learn personal finance habits?",
                        "client_request_id": "req-a-3",
                    },
                )
            )
            await asyncio.wait_for(provider_one.gate_entered.wait(), timeout=5.0)

            bob_concurrent = await bob_client.post(
                f"/conversations/{conv_b_id}/messages",
                headers={"Origin": "http://localhost:3000", "X-CSRF-Token": bob_csrf},
                json={
                    "message": "Hello, how can you help me organize my personal goals?",
                    "client_request_id": "req-b-conc",
                },
            )
            assert bob_concurrent.status_code == 429
            assert int(bob_concurrent.headers["Retry-After"]) >= 1

            provider_one.gate_release.set()
            alice_third = await alice_third_task
            assert alice_third.status_code == 200
            assert provider_one.dispatch_count == 3

            # Cleanly reset concurrency gates; leases table MUST be empty now!
            provider_one.gate_entered = None
            provider_one.gate_release = None
            async with app_one.state.database_manager.session_scope() as session:
                remaining_leases = int(
                    (await session.execute(select(func.count(LLMConcurrencyLease.id)))).scalar_one()
                )
                assert remaining_leases == 0

            # 3. Alice hits per-user hourly limit (3/3 used -> 4th attempt returns HTTP 429 + Retry-After).
            alice_fourth = await alice_client.post(
                f"/conversations/{conv_a_id}/messages",
                headers={"Origin": "http://localhost:3000", "X-CSRF-Token": alice_csrf},
                json={
                    "message": "Hello, can you suggest a simple weekly money check-in habit?",
                    "client_request_id": "req-a-4",
                },
            )
            assert alice_fourth.status_code == 429
            assert int(alice_fourth.headers["Retry-After"]) >= 1
            assert provider_one.dispatch_count == 3

            # Capture cookies before simulating a full backend process restart.
            alice_cookie = alice_client.cookies.get(settings.auth_cookie_name)
            bob_cookie = bob_client.cookies.get(settings.auth_cookie_name)
            assert alice_cookie and bob_cookie
    finally:
        await app_one.state.database_manager.dispose()

    # 4. Simulate backend restart (fresh app + fresh provider) -> PostgreSQL quota persists!
    provider_two = _CountingTwoRoundToolProvider()
    app_two = create_application(
        settings=settings,
        chat_service=ChatService(settings=settings, llm_provider=provider_two),
    )
    try:
        async with (
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app_two),
                base_url="http://localhost:8000",
                cookies={settings.auth_cookie_name: alice_cookie},
            ) as alice_after,
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app_two),
                base_url="http://localhost:8000",
                cookies={settings.auth_cookie_name: bob_cookie},
            ) as bob_after,
        ):
            alice_me = await alice_after.get("/auth/me")
            assert alice_me.status_code == 200
            alice_csrf_2 = alice_me.json()["csrf_token"]

            bob_me = await bob_after.get("/auth/me")
            assert bob_me.status_code == 200
            bob_csrf_2 = bob_me.json()["csrf_token"]

            # Alice is STILL rate-limited after restart!
            alice_after_restart = await alice_after.post(
                f"/conversations/{conv_a_id}/messages",
                headers={"Origin": "http://localhost:3000", "X-CSRF-Token": alice_csrf_2},
                json={"message": "Still blocked after restart?", "client_request_id": "req-a-5"},
            )
            assert alice_after_restart.status_code == 429
            assert provider_two.dispatch_count == 0

            # Bob uses global slot #4 (succeeds!), then slot #5 hits shared global daily limit (4/4)!
            bob_ok = await bob_after.post(
                f"/conversations/{conv_b_id}/messages",
                headers={"Origin": "http://localhost:3000", "X-CSRF-Token": bob_csrf_2},
                json={
                    "message": "Hello, what good questions should I ask when starting a money review?",
                    "client_request_id": "req-b-1",
                },
            )
            assert bob_ok.status_code == 200
            assert provider_two.dispatch_count == 1

            bob_global_cap = await bob_after.post(
                f"/conversations/{conv_b_id}/messages",
                headers={"Origin": "http://localhost:3000", "X-CSRF-Token": bob_csrf_2},
                json={
                    "message": "Hello, can you suggest another weekly review tip?",
                    "client_request_id": "req-b-2",
                },
            )
            assert bob_global_cap.status_code == 429
            assert "shared application" in bob_global_cap.json()["detail"].lower()
            assert int(bob_global_cap.headers["Retry-After"]) >= 1
            assert provider_two.dispatch_count == 1

            # 5. Account Data Export (strictly scoped, ZERO password_hash or token_hash!).
            export_res = await alice_after.get("/account/export")
            assert export_res.status_code == 200
            assert "no-store" in export_res.headers.get("cache-control", "").lower()
            export_body = export_res.json()
            serialized_export = export_res.text
            assert "password_hash" not in serialized_export
            assert "token_hash" not in serialized_export
            assert "bob.phase7@example.com" not in serialized_export
            assert export_body["account"]["email"] == "alice.phase7@example.com"
            assert export_body["financial_profile"]["monthly_income"] == "6500.00"
            assert len(export_body["financial_goals"]) == 1
            assert len(export_body["conversations"]) == 1
            assert len(export_body["conversations"][0]["messages"]) == 4

            # 6. Account Deletion requires exact confirmation AND Argon2id password reauth.
            bad_confirm = await alice_after.post(
                "/account/delete",
                headers={"Origin": "http://localhost:3000", "X-CSRF-Token": alice_csrf_2},
                json={
                    "password": "alice phase7 strong passphrase",
                    "confirmation_text": "delete",
                },
            )
            assert bad_confirm.status_code == 422

            bad_pw = await alice_after.post(
                "/account/delete",
                headers={"Origin": "http://localhost:3000", "X-CSRF-Token": alice_csrf_2},
                json={
                    "password": "incorrect password",
                    "confirmation_text": "DELETE MY ACCOUNT",
                },
            )
            assert bad_pw.status_code == 401
            # Wrong password must NOT delete Alice or invalidate her session.
            assert (await alice_after.get("/auth/me")).status_code == 200

            # Valid reauthenticated deletion cascades all Alice records and revokes sessions.
            del_ok = await alice_after.post(
                "/account/delete",
                headers={"Origin": "http://localhost:3000", "X-CSRF-Token": alice_csrf_2},
                json={
                    "password": "alice phase7 strong passphrase",
                    "confirmation_text": "DELETE MY ACCOUNT",
                },
            )
            assert del_ok.status_code == 200
            assert del_ok.json()["deleted"] is True

            # Old session cookie is rejected immediately with 401.
            alice_post_delete = await alice_after.get("/auth/me")
            assert alice_post_delete.status_code == 401

            # Verify PostgreSQL cascaded 100% of Alice's rows while leaving Bob intact!
            async with app_two.state.database_manager.session_scope() as session:
                assert (
                    await session.execute(select(func.count(User.id)).where(User.id == alice_id))
                ).scalar_one() == 0
                assert (
                    await session.execute(
                        select(func.count(UserSession.id)).where(UserSession.user_id == alice_id)
                    )
                ).scalar_one() == 0
                assert (
                    await session.execute(
                        select(func.count(FinancialProfile.user_id)).where(
                            FinancialProfile.user_id == alice_id
                        )
                    )
                ).scalar_one() == 0
                assert (
                    await session.execute(
                        select(func.count(FinancialGoal.id)).where(FinancialGoal.user_id == alice_id)
                    )
                ).scalar_one() == 0
                assert (
                    await session.execute(
                        select(func.count(Conversation.id)).where(Conversation.user_id == alice_id)
                    )
                ).scalar_one() == 0
                assert (
                    await session.execute(
                        select(func.count(Message.id)).where(
                            Message.conversation_id == uuid.UUID(conv_a_id)
                        )
                    )
                ).scalar_one() == 0
                # Bob remains untouched.
                assert (
                    await session.execute(select(func.count(User.id)).where(User.id == bob_id))
                ).scalar_one() == 1
                assert (
                    await session.execute(
                        select(func.count(Conversation.id)).where(Conversation.user_id == bob_id)
                    )
                ).scalar_one() == 1

            # Bob's session and export still work cleanly.
            bob_export = await bob_after.get("/account/export")
            assert bob_export.status_code == 200
            assert bob_export.json()["account"]["email"] == "bob.phase7@example.com"

            # 7. Deleting Bob's account WHILE a chat turn is in flight fails Phase 3 cleanly (HTTP 404)
            # without reviving deleted user/conversation/message rows!
            settings.quota_global_daily_inference_limit = 20
            settings.quota_global_hourly_inference_limit = 20
            provider_two.gate_entered = asyncio.Event()
            provider_two.gate_release = asyncio.Event()
            bob_inflight_chat = asyncio.create_task(
                bob_after.post(
                    f"/conversations/{conv_b_id}/messages",
                    headers={"Origin": "http://localhost:3000", "X-CSRF-Token": bob_csrf_2},
                    json={
                        "message": "How should someone think about needs versus wants?",
                        "client_request_id": "req-b-del-race",
                    },
                )
            )
            await asyncio.wait_for(provider_two.gate_entered.wait(), timeout=5.0)

            del_bob = await bob_after.post(
                "/account/delete",
                headers={"Origin": "http://localhost:3000", "X-CSRF-Token": bob_csrf_2},
                json={
                    "password": "bob phase7 strong passphrase",
                    "confirmation_text": "DELETE MY ACCOUNT",
                },
            )
            assert del_bob.status_code == 200
            provider_two.gate_release.set()

            race_chat_resp = await bob_inflight_chat
            assert race_chat_resp.status_code == 404
            async with app_two.state.database_manager.session_scope() as session:
                assert (
                    await session.execute(select(func.count(User.id)).where(User.id == bob_id))
                ).scalar_one() == 0
                assert (
                    await session.execute(
                        select(func.count(Conversation.id)).where(Conversation.user_id == bob_id)
                    )
                ).scalar_one() == 0
                assert (
                    await session.execute(select(func.count(LLMConcurrencyLease.id)))
                ).scalar_one() == 0
    finally:
        await app_two.state.database_manager.dispose()
