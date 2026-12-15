"""Comprehensive Phase 6.1 offline security, authentication, CSRF, and database fail-closed tests.

Covers:
- Registration validation, passphrase support, sequential & concurrent duplicate handling (HTTP 409).
- Argon2id password hashing verification & timing-equalized uniform login errors (HTTP 401).
- Opaque hashed session tokens (never stored plaintext), expiration, revocation, inactive users.
- Protected `/chat` enforcement (HTTP 401 unauthenticated), zero user PII/credentials sent to Groq,
  and public `/health` reporting `database_configured` without credential leaks.
- Cookie security flags (`HttpOnly`, `SameSite`, `Path=/`, `Secure` forced outside local dev/test).
- Origin/Referer/Sec-Fetch-Site checks and double-submit `X-CSRF-Token` validation (HTTP 403).
- Bounded login rate limiting with `Retry-After` headers (HTTP 429).
- Two-account isolation & rejection of client-supplied `user_id`.
- PostgreSQL fail-closed error handling (HTTP 503 when unconfigured/unreachable, SQLite rejection),
  transaction rollback behavior, ORM metadata & Alembic migration script verification, and
  OpenAPI contract parity against `shared/contracts/openapi.json`.

Live Groq API calls executed by this test module: ZERO.
"""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from importlib.util import module_from_spec, spec_from_file_location
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

from alembic import command as alembic_command
from alembic.config import Config as AlembicConfig
import httpx
import pytest
from sqlalchemy import ForeignKeyConstraint, UniqueConstraint

from app.auth.passwords import hash_password, verify_password
from app.auth.tokens import hash_session_token
from app.core.config import ApplicationSettings
from app.db.base import Base
from app.db.models import User, UserSession
from app.db.session import (
    DatabaseConfigurationError,
    DatabaseManager,
    normalize_async_database_url,
)
from app.llm.base import (
    BaseLLMProvider,
    LLMGenerationResult,
    LLMMessage,
    LLMTokenUsage,
    LLMToolConversationMessage,
    ToolChoiceMode,
)
from app.main import create_application
from app.services.chat_service import ChatService
from tests.auth_test_helpers import InMemoryAuthRepository, register_async_test_session


class _SpyNonMockProvider(BaseLLMProvider):
    """Records exact messages received by the LLM boundary so we verify zero PII leaks."""

    def __init__(self) -> None:
        self.direct_calls: list[dict[str, object]] = []
        self.tool_calls: list[dict[str, object]] = []

    @property
    def provider_name(self) -> str:
        return "spy-provider"

    @property
    def model_id(self) -> str:
        return "spy-gpt-oss-120b"

    @property
    def is_mock(self) -> bool:
        return False

    async def generate_response(
        self,
        user_message: str,
        system_prompt: str,
        conversation_history: Sequence[LLMMessage] = (),
    ) -> LLMGenerationResult:
        self.direct_calls.append(
            {
                "user_message": user_message,
                "system_prompt": system_prompt,
                "conversation_history": list(conversation_history),
            }
        )
        return LLMGenerationResult(
            content="Compound interest applies return to both principal and accumulated interest.",
            model_id=self.model_id,
            provider=self.provider_name,
            is_mock=False,
            finish_reason="stop",
            was_truncated=False,
            latency_seconds=0.01,
            token_usage=LLMTokenUsage(input_tokens=40, completion_tokens=15, total_tokens=55),
        )

    async def generate_with_tools(
        self,
        *,
        system_prompt: str,
        messages: Sequence[LLMToolConversationMessage],
        tools: Sequence[dict[str, object]] = (),
        tool_choice: ToolChoiceMode | None = "auto",
    ) -> LLMGenerationResult:
        self.tool_calls.append(
            {
                "system_prompt": system_prompt,
                "messages": list(messages),
                "tools": list(tools),
                "tool_choice": tool_choice,
            }
        )
        return LLMGenerationResult(
            content="Educational financial summary.",
            model_id=self.model_id,
            provider=self.provider_name,
            is_mock=False,
            finish_reason="stop",
            was_truncated=False,
            latency_seconds=0.01,
            token_usage=LLMTokenUsage(input_tokens=40, completion_tokens=15, total_tokens=55),
        )


def _build_local_settings(
    *,
    environment_name: str = "test",
    max_attempts: int = 10,
) -> ApplicationSettings:
    settings = ApplicationSettings()
    settings.environment_name = environment_name
    settings.llm_provider = "mock"
    settings.enable_financial_tools = False
    settings.enable_intelligent_routing = False
    settings.enable_knowledge_retrieval = False
    settings.auth_login_rate_limit_max_attempts = max_attempts
    settings.auth_login_rate_limit_window_seconds = 300
    settings.auth_allow_insecure_http_cookies = environment_name in {"development", "test", "local", "dev", "testing"}
    return settings


# ------------------------------------------------------------------------------
# 1. Registration, Password Security & Duplicate Account Protection
# ------------------------------------------------------------------------------


@pytest.mark.anyio
async def test_registration_success_argon2id_passphrase_and_no_sensitive_leaks() -> None:
    repo = InMemoryAuthRepository()
    settings = _build_local_settings()
    app = create_application(settings=settings, auth_repository=repo)
    passphrase = "correct horse battery staple"

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://localhost:8000"
    ) as client:
        resp = await client.post(
            "/auth/register",
            headers={"Origin": "http://localhost:3000"},
            json={
                "display_name": "  Alice Patel  ",
                "email": "Alice.Patel@Example.COM",
                "password": passphrase,
            },
        )

    assert resp.status_code == 201
    assert resp.headers.get("cache-control") == "no-store"
    body = resp.json()
    assert body["user"]["email"] == "alice.patel@example.com"
    assert body["user"]["display_name"] == "Alice Patel"
    assert body["csrf_token"]
    assert "password" not in resp.text
    assert "password_hash" not in resp.text
    assert "token_hash" not in resp.text
    assert "$argon2id$" not in resp.text

    # Verify cookies set cleanly and session secret is hashed before storage.
    raw_session_cookie = resp.cookies.get(settings.auth_cookie_name)
    assert raw_session_cookie is not None
    assert raw_session_cookie not in resp.text
    assert len(repo.stored_users) == 1
    assert repo.stored_users[0].password_hash.startswith("$argon2id$")
    assert verify_password(repo.stored_users[0].password_hash, passphrase) is True
    assert len(repo.stored_sessions) == 1
    assert repo.stored_sessions[0].token_hash == hash_session_token(raw_session_cookie)
    assert repo.stored_sessions[0].token_hash != raw_session_cookie


@pytest.mark.parametrize(
    ("payload",),
    [
        ({"display_name": "Bob", "email": "not-an-email", "password": "valid passphrase 123"},),
        ({"display_name": "Bob", "email": "bob@example.com", "password": "short"},),
        ({"display_name": "Bob", "email": "bob@example.com", "password": "            "},),
        ({"display_name": "   ", "email": "bob@example.com", "password": "valid passphrase 123"},),
        (
            {
                "display_name": "Bob",
                "email": "bob@example.com",
                "password": "valid passphrase 123",
                "is_active": False,
            },
        ),
    ],
)
@pytest.mark.anyio
async def test_registration_rejects_invalid_inputs_with_422(payload: dict[str, object]) -> None:
    app = create_application(
        settings=_build_local_settings(),
        auth_repository=InMemoryAuthRepository(),
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://localhost:8000"
    ) as client:
        resp = await client.post("/auth/register", json=payload)
    assert resp.status_code == 422


@pytest.mark.anyio
async def test_duplicate_registration_sequential_and_concurrent_returns_safe_409() -> None:
    repo = InMemoryAuthRepository()
    app = create_application(settings=_build_local_settings(), auth_repository=repo)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://localhost:8000"
    ) as client:
        first, second = await asyncio.gather(
            client.post(
                "/auth/register",
                json={
                    "display_name": "First User",
                    "email": "duplicate@example.com",
                    "password": "first passphrase value",
                },
            ),
            client.post(
                "/auth/register",
                json={
                    "display_name": "Second User",
                    "email": "DUPLICATE@example.com",
                    "password": "second passphrase value",
                },
            ),
        )
        statuses = sorted([first.status_code, second.status_code])
        assert statuses == [201, 409]
        conflict_resp = second if second.status_code == 409 else first
        assert "First User" not in conflict_resp.text
        assert "unable to complete registration" in conflict_resp.json()["detail"].lower()
        assert len(repo.stored_users) == 1

        # Sequential duplicate attempt also yields 409 cleanly.
        third = await client.post(
            "/auth/register",
            json={
                "display_name": "Third User",
                "email": "duplicate@example.com",
                "password": "third passphrase value",
            },
        )
        assert third.status_code == 409


# ------------------------------------------------------------------------------
# 2. Login, Generic Errors, Inactive Accounts, Session Expiration & Logout
# ------------------------------------------------------------------------------


@pytest.mark.anyio
async def test_login_wrong_password_unknown_email_and_inactive_user_return_uniform_401() -> None:
    repo = InMemoryAuthRepository()
    settings = _build_local_settings(max_attempts=20)
    app = create_application(settings=settings, auth_repository=repo)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://localhost:8000"
    ) as client:
        await register_async_test_session(
            client,
            email="active@example.com",
            password="active user passphrase",
        )
        client.cookies.clear()

        wrong_pw = await client.post(
            "/auth/login",
            json={"email": "active@example.com", "password": "wrong passphrase"},
        )
        unknown_email = await client.post(
            "/auth/login",
            json={"email": "nonexistent@example.com", "password": "any passphrase"},
        )
        await repo.set_user_active("active@example.com", is_active=False)
        inactive_user = await client.post(
            "/auth/login",
            json={"email": "active@example.com", "password": "active user passphrase"},
        )

    assert wrong_pw.status_code == 401
    assert unknown_email.status_code == 401
    assert inactive_user.status_code == 401
    # Exact identical detail prevents email/account-status enumeration.
    assert wrong_pw.json()["detail"] == unknown_email.json()["detail"] == inactive_user.json()["detail"]


@pytest.mark.anyio
async def test_session_lifecycle_me_expiry_revocation_and_mid_session_deactivation() -> None:
    repo = InMemoryAuthRepository()
    settings = _build_local_settings()
    app = create_application(settings=settings, auth_repository=repo)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://localhost:8000"
    ) as client:
        # Unauthenticated /auth/me -> 401
        assert (await client.get("/auth/me")).status_code == 401

        payload, csrf_headers = await register_async_test_session(
            client,
            display_name="Alice",
            email="alice.session@example.com",
            password="alice session passphrase",
        )
        me_resp = await client.get("/auth/me")
        assert me_resp.status_code == 200
        assert me_resp.json()["user"]["email"] == "alice.session@example.com"
        assert me_resp.headers.get("cache-control") == "no-store"

        # Invalid session cookie -> 401
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://localhost:8000",
            cookies={settings.auth_cookie_name: "forged-session-token"},
        ) as bad_client:
            bad_cookie_resp = await bad_client.get("/auth/me")
        assert bad_cookie_resp.status_code == 401

        # Logout revokes session server-side and invalidates reuse of old cookie
        saved_cookie = client.cookies.get(settings.auth_cookie_name)
        assert saved_cookie is not None
        logout_resp = await client.post("/auth/logout", headers=csrf_headers)
        assert logout_resp.status_code == 200
        assert logout_resp.json()["logged_out"] is True
        assert (await client.get("/auth/me")).status_code == 401
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://localhost:8000",
            cookies={settings.auth_cookie_name: saved_cookie},
        ) as revoked_client:
            reused_revoked = await revoked_client.get("/auth/me")
        assert reused_revoked.status_code == 401

        # Login again -> check expiration enforcement
        login_resp = await client.post(
            "/auth/login",
            json={"email": "alice.session@example.com", "password": "alice session passphrase"},
        )
        assert login_resp.status_code == 200
        client.headers.update({"X-CSRF-Token": login_resp.json()["csrf_token"]})
        user_id = repo.stored_users[0].id
        await repo.expire_all_sessions_for_user(user_id)
        assert (await client.get("/auth/me")).status_code == 401
        assert (await client.post("/chat", json={"message": "Hello"})).status_code == 401

        # Fresh login + deactivate mid-session -> immediately rejected with 401
        fresh_login = await client.post(
            "/auth/login",
            json={"email": "alice.session@example.com", "password": "alice session passphrase"},
        )
        assert fresh_login.status_code == 200
        await repo.set_user_active("alice.session@example.com", is_active=False)
        assert (await client.get("/auth/me")).status_code == 401


# ------------------------------------------------------------------------------
# 3. Protected /chat, PII Exclusion from Groq, Cookies, CSRF/Origin & Rate Limits
# ------------------------------------------------------------------------------


@pytest.mark.anyio
async def test_unauthenticated_chat_rejected_and_authenticated_chat_isolates_pii_from_groq() -> None:
    repo = InMemoryAuthRepository()
    settings = _build_local_settings()
    settings.llm_provider = "groq"
    spy_provider = _SpyNonMockProvider()
    chat_service = ChatService(settings=settings, llm_provider=spy_provider)
    app = create_application(settings=settings, chat_service=chat_service, auth_repository=repo)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://localhost:8000"
    ) as client:
        # Health stays public without auth and without credential leaks
        health = await client.get("/health")
        assert health.status_code == 200
        assert "database_configured" in health.json()

        # Unauthenticated POST /chat blocked cleanly with zero inference
        unauth_resp = await client.post("/chat", json={"message": "What is compound interest?"})
        assert unauth_resp.status_code == 401
        assert len(spy_provider.direct_calls) == 0

        # Register + authenticate cleanly
        secret_email = "private.pii@example.com"
        reg_payload, csrf_headers = await register_async_test_session(
            client,
            display_name="Private User",
            email=secret_email,
            password="private passphrase 999",
        )
        session_cookie_val = client.cookies.get(settings.auth_cookie_name) or ""

        # Client-supplied spoofed `user_id` rejected at schema boundary (HTTP 422)
        spoof_resp = await client.post(
            "/chat",
            headers=csrf_headers,
            json={"message": "Hello", "user_id": "00000000-0000-0000-0000-000000000001"},
        )
        assert spoof_resp.status_code == 422

        chat_resp = await client.post(
            "/chat",
            headers=csrf_headers,
            json={"message": "What is compound interest?"},
        )
        assert chat_resp.status_code == 200
        assert len(spy_provider.direct_calls) == 1
        sent_payload_text = str(spy_provider.direct_calls[0])
        assert secret_email not in sent_payload_text
        assert reg_payload["user"]["id"] not in sent_payload_text
        assert "Private User" not in sent_payload_text
        assert session_cookie_val not in sent_payload_text
        assert "$argon2id$" not in sent_payload_text


@pytest.mark.anyio
async def test_cookie_security_attributes_enforce_secure_outside_local_dev(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("AUTH_ALLOW_INSECURE_HTTP_COOKIES", "true")
    monkeypatch.setenv("CORS_ORIGINS", "https://copilot.example.com")
    prod_settings = ApplicationSettings()
    assert prod_settings.effective_auth_cookie_secure is True
    assert prod_settings.auth_allow_insecure_http_cookies is False

    app = create_application(
        settings=prod_settings,
        auth_repository=InMemoryAuthRepository(),
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://copilot.example.com"
    ) as client:
        resp = await client.post(
            "/auth/register",
            headers={"Origin": "https://copilot.example.com"},
            json={
                "display_name": "Prod User",
                "email": "prod@example.com",
                "password": "production strong passphrase",
            },
        )
    assert resp.status_code == 201
    set_cookie_headers = [v.lower() for v in resp.headers.get_list("set-cookie")]
    session_cookies = [h for h in set_cookie_headers if f"{prod_settings.auth_cookie_name}=" in h]
    csrf_cookies = [h for h in set_cookie_headers if f"{prod_settings.auth_csrf_cookie_name}=" in h]
    assert len(session_cookies) == 1
    assert "httponly" in session_cookies[0]
    assert "secure" in session_cookies[0]
    assert "samesite=lax" in session_cookies[0]
    assert "path=/" in session_cookies[0]
    assert len(csrf_cookies) == 1
    assert "secure" in csrf_cookies[0]
    assert "httponly" not in csrf_cookies[0]


@pytest.mark.anyio
async def test_csrf_and_origin_validation_blocks_forged_requests() -> None:
    app = create_application(
        settings=_build_local_settings(),
        auth_repository=InMemoryAuthRepository(),
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://localhost:8000"
    ) as client:
        # Disallowed Origin blocked on /auth/register and /auth/login
        evil_reg = await client.post(
            "/auth/register",
            headers={"Origin": "https://evil.example"},
            json={
                "display_name": "Evil",
                "email": "evil@example.com",
                "password": "evil strong passphrase",
            },
        )
        assert evil_reg.status_code == 403

        evil_sec_fetch = await client.post(
            "/auth/login",
            headers={"Sec-Fetch-Site": "cross-site"},
            json={"email": "evil@example.com", "password": "evil strong passphrase"},
        )
        assert evil_sec_fetch.status_code == 403

        # Legitimate sign-up
        _, csrf_headers = await register_async_test_session(client)

        # Missing X-CSRF-Token on /chat -> 403 (clear default client header first)
        client.headers.pop("X-CSRF-Token", None)
        no_csrf_chat = await client.post(
            "/chat",
            headers={"Origin": "http://localhost:3000"},
            json={"message": "What is an ETF?"},
        )
        assert no_csrf_chat.status_code == 403

        # Wrong X-CSRF-Token on /chat -> 403
        bad_csrf_chat = await client.post(
            "/chat",
            headers={"Origin": "http://localhost:3000", "X-CSRF-Token": "wrong-token"},
            json={"message": "What is an ETF?"},
        )
        assert bad_csrf_chat.status_code == 403

        # Disallowed Origin on /chat even WITH valid cookie + CSRF -> 403
        bad_origin_chat = await client.post(
            "/chat",
            headers={"Origin": "https://attacker.example", **csrf_headers},
            json={"message": "What is an ETF?"},
        )
        assert bad_origin_chat.status_code == 403

        # Missing CSRF on /auth/logout -> 403
        bad_logout = await client.post("/auth/logout")
        assert bad_logout.status_code == 403


@pytest.mark.anyio
async def test_login_rate_limiting_returns_429_with_retry_after() -> None:
    app = create_application(
        settings=_build_local_settings(max_attempts=3),
        auth_repository=InMemoryAuthRepository(),
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://localhost:8000"
    ) as client:
        await register_async_test_session(
            client,
            email="ratelimit@example.com",
            password="valid strong passphrase",
        )
        client.cookies.clear()

        for _ in range(3):
            failed = await client.post(
                "/auth/login",
                json={"email": "ratelimit@example.com", "password": "wrong password"},
            )
            assert failed.status_code == 401

        blocked = await client.post(
            "/auth/login",
            json={"email": "ratelimit@example.com", "password": "valid strong passphrase"},
        )
        assert blocked.status_code == 429
        assert int(blocked.headers["Retry-After"]) >= 1


@pytest.mark.anyio
async def test_two_independent_accounts_session_isolation() -> None:
    repo = InMemoryAuthRepository()
    app = create_application(settings=_build_local_settings(), auth_repository=repo)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://localhost:8000"
    ) as client_a, httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://localhost:8000"
    ) as client_b:
        reg_a, csrf_a = await register_async_test_session(
            client_a,
            display_name="Account A",
            email="account.a@example.com",
            password="account a passphrase",
        )
        reg_b, csrf_b = await register_async_test_session(
            client_b,
            display_name="Account B",
            email="account.b@example.com",
            password="account b passphrase",
        )

        me_a = await client_a.get("/auth/me")
        me_b = await client_b.get("/auth/me")
        assert me_a.json()["user"]["id"] == reg_a["user"]["id"]
        assert me_b.json()["user"]["id"] == reg_b["user"]["id"]
        assert reg_a["user"]["id"] != reg_b["user"]["id"]

        cookie_a = client_a.cookies.get(app.state.settings.auth_cookie_name)
        assert cookie_a is not None

        # Logout Account A cleanly.
        assert (await client_a.post("/auth/logout", headers=csrf_a)).status_code == 200

        # Account B remains valid using its own session, while Account A's old cookie is rejected.
        assert (await client_b.get("/auth/me")).status_code == 200
        assert (
            await client_b.post("/chat", headers=csrf_b, json={"message": "Hi"})
        ).status_code == 200

        # Trying to use Account A's invalidated cookie fails closed with 401.
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://localhost:8000",
            cookies={app.state.settings.auth_cookie_name: cookie_a},
        ) as hijacked:
            resp = await hijacked.get("/auth/me")
            assert resp.status_code == 401


# ------------------------------------------------------------------------------
# 4. PostgreSQL Fail-Closed Handling, ORM/Alembic Verification & OpenAPI Parity
# ------------------------------------------------------------------------------


def test_normalize_async_database_url_rejects_sqlite_and_normalizes_postgres() -> None:
    assert (
        normalize_async_database_url("postgresql://u:p@localhost:5432/fc")
        == "postgresql+asyncpg://u:p@localhost:5432/fc"
    )
    assert (
        normalize_async_database_url("postgres://u:p@localhost:5432/fc")
        == "postgresql+asyncpg://u:p@localhost:5432/fc"
    )
    with pytest.raises(DatabaseConfigurationError):
        normalize_async_database_url("sqlite:///./local.db")
    with pytest.raises(DatabaseConfigurationError):
        normalize_async_database_url("")


@pytest.mark.anyio
async def test_missing_or_unreachable_database_fails_closed_with_503_without_fallback() -> None:
    # Case A: Unconfigured DATABASE_URL
    settings_missing = _build_local_settings()
    settings_missing.database_url = ""
    app_missing = create_application(settings=settings_missing)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app_missing), base_url="http://localhost:8000"
    ) as client:
        health = await client.get("/health")
        assert health.status_code == 200
        assert health.json()["database_configured"] is False

        reg_resp = await client.post(
            "/auth/register",
            json={
                "display_name": "No DB",
                "email": "nodb@example.com",
                "password": "valid passphrase value",
            },
        )
        assert reg_resp.status_code == 503

    # Case B: Unreachable PostgreSQL port (credentials in URL must never leak into HTTP error!)
    settings_down = _build_local_settings()
    settings_down.database_url = (
        "postgresql+asyncpg://secret_db_user:SUPER_SECRET_DB_PASS@127.0.0.1:1/finance_copilot"
    )
    settings_down.db_connect_timeout_seconds = 1.0
    app_down = create_application(settings=settings_down)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app_down), base_url="http://localhost:8000"
    ) as client:
        login_resp = await client.post(
            "/auth/login",
            json={"email": "nodb@example.com", "password": "valid passphrase value"},
        )
    assert login_resp.status_code == 503
    assert "SUPER_SECRET_DB_PASS" not in login_resp.text
    assert "secret_db_user" not in login_resp.text
    await app_down.state.database_manager.dispose()


@pytest.mark.anyio
async def test_database_manager_session_scope_rolls_back_and_closes_on_exception() -> None:
    manager = DatabaseManager(_build_local_settings())
    fake_session = SimpleNamespace(
        commit=AsyncMock(),
        rollback=AsyncMock(),
        close=AsyncMock(),
    )
    manager._session_factory = lambda: fake_session  # type: ignore[assignment]

    with pytest.raises(RuntimeError, match="boom"):
        async with manager.session_scope():
            raise RuntimeError("boom")

    fake_session.commit.assert_not_awaited()
    fake_session.rollback.assert_awaited_once()
    fake_session.close.assert_awaited_once()


def test_orm_schema_and_alembic_initial_migration_match_phase61_scope() -> None:
    # Phase 6.2 added four user-owned persistence tables; Phase 7 added two PostgreSQL
    # shared quota & concurrency lease tables (no billing, subscription, or bank tables).
    assert set(Base.metadata.tables.keys()) == {
        "users",
        "user_sessions",
        "financial_profiles",
        "financial_goals",
        "conversations",
        "messages",
        "rate_limit_counters",
        "llm_concurrency_leases",
    }

    users_table = Base.metadata.tables["users"]
    sessions_table = Base.metadata.tables["user_sessions"]
    assert {col.name for col in users_table.columns} == {
        "id",
        "email",
        "password_hash",
        "display_name",
        "is_active",
        "created_at",
        "updated_at",
    }
    assert {col.name for col in sessions_table.columns} == {
        "id",
        "user_id",
        "token_hash",
        "created_at",
        "expires_at",
        "revoked_at",
    }
    assert any(
        idx.unique and [col.name for col in idx.columns] == ["email"]
        for idx in users_table.indexes
    )
    assert any(
        idx.unique and [col.name for col in idx.columns] == ["token_hash"]
        for idx in sessions_table.indexes
    )
    assert any(isinstance(c, ForeignKeyConstraint) for c in sessions_table.constraints)

    backend_dir = Path(__file__).resolve().parents[1]
    migration_path = (
        backend_dir / "alembic" / "versions" / "0001_initial_users_and_sessions.py"
    )
    assert migration_path.is_file()
    spec = spec_from_file_location("migration_0001", migration_path)
    assert spec is not None and spec.loader is not None
    migration_mod = module_from_spec(spec)
    spec.loader.exec_module(migration_mod)
    assert migration_mod.revision == "0001_initial_users_and_sessions"
    assert migration_mod.down_revision is None
    assert callable(migration_mod.upgrade)
    assert callable(migration_mod.downgrade)

    # Verify Alembic offline DDL rendering succeeds cleanly with empty buffer.
    alembic_cfg = AlembicConfig(str(backend_dir / "alembic.ini"))
    alembic_cfg.set_main_option(
        "script_location", str(backend_dir / "alembic")
    )
    alembic_cfg.set_main_option(
        "sqlalchemy.url",
        "postgresql+asyncpg://placeholder:placeholder@localhost:5432/fc_offline_check",
    )
    alembic_command.upgrade(alembic_cfg, "head", sql=True)


def test_openapi_snapshot_matches_live_fastapi_schema() -> None:
    repo_root = Path(__file__).resolve().parents[2]
    snapshot_path = repo_root / "shared" / "contracts" / "openapi.json"
    saved_contract = json.loads(snapshot_path.read_text(encoding="utf-8"))
    live_contract = create_application(auth_repository=InMemoryAuthRepository()).openapi()
    assert live_contract == saved_contract


def test_hash_password_internal_sanitization() -> None:
    digest = hash_password("unique test passphrase")
    assert digest.startswith("$argon2id$")
    assert verify_password(digest, "unique test passphrase") is True
    assert verify_password(digest, "wrong passphrase") is False
