"""Real PostgreSQL persistence, migration, personalization, and isolation tests (Phase 6.2).

IMPORTANT SAFETY GUARD:
- Runs ONLY when `TEST_DATABASE_URL` is configured (loaded from env or `backend/.env`).
- Refuses to execute destructive schema resets against `finance_copilot` or any database
  whose name does not contain `test` unless `ALLOW_DESTRUCTIVE_TEST_DB=true`.
- Uses mocked LLM client calls — ZERO live Groq API requests.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from decimal import Decimal
import json
import os
from pathlib import Path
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
from app.db.models import Conversation, FinancialGoal, FinancialProfile, Message, User
from app.db.session import DatabaseManager, normalize_async_database_url
from app.main import create_application
from app.services.chat_service import ChatService

BACKEND_DIR = Path(__file__).resolve().parents[1]
load_dotenv(dotenv_path=BACKEND_DIR / ".env", override=False)

RAW_TEST_DATABASE_URL = os.getenv("TEST_DATABASE_URL", "").strip()
ALLOW_DESTRUCTIVE_TEST_DB = (
    os.getenv("ALLOW_DESTRUCTIVE_TEST_DB", "").strip().lower() == "true"
)

pytestmark = pytest.mark.skipif(
    not RAW_TEST_DATABASE_URL,
    reason="Requires an isolated PostgreSQL TEST_DATABASE_URL environment variable.",
)


def _validated_isolated_test_db_url() -> str:
    normalized = normalize_async_database_url(RAW_TEST_DATABASE_URL)
    db_name = urlsplit(normalized).path.lstrip("/").lower()
    if db_name == "finance_copilot" or (
        "test" not in db_name and not ALLOW_DESTRUCTIVE_TEST_DB
    ):
        pytest.fail(
            f"Refusing destructive PostgreSQL integration test against non-test DB '{db_name}'. "
            "Target finance_copilot_test only."
        )
    return normalized


def _alembic_config_for_url(database_url: str) -> AlembicConfig:
    cfg = AlembicConfig(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    cfg.set_main_option("sqlalchemy.url", database_url)
    return cfg


def _migrate_to_revision_sync(database_url: str, target_revision: str) -> None:
    cfg = _alembic_config_for_url(database_url)
    if target_revision == "0001_initial_users_and_sessions":
        alembic_command.downgrade(cfg, "base")
    alembic_command.upgrade(cfg, target_revision)


def _build_pg_settings(
    db_url: str,
    *,
    llm_provider: str = "mock",
    enable_routing: bool = True,
    enable_tools: bool = True,
    enable_rag: bool = True,
) -> ApplicationSettings:
    settings = ApplicationSettings()
    settings.environment_name = "test"
    settings.database_url = db_url
    settings.llm_provider = llm_provider
    settings.groq_api_key = "gsk_test_fake_key_not_real" if llm_provider == "groq" else ""
    settings.enable_intelligent_routing = enable_routing
    settings.enable_financial_tools = enable_tools
    settings.enable_knowledge_retrieval = enable_rag
    settings.auth_allow_insecure_http_cookies = True
    settings.auth_login_rate_limit_max_attempts = 20
    return settings


def _make_tool_call_completion(*, tool_call_id: str, name: str, arguments: dict) -> SimpleNamespace:
    return SimpleNamespace(
        model="openai/gpt-oss-120b",
        choices=[
            SimpleNamespace(
                finish_reason="tool_calls",
                message=SimpleNamespace(
                    content=None,
                    reasoning="HIDDEN",
                    tool_calls=[
                        SimpleNamespace(
                            id=tool_call_id,
                            type="function",
                            function=SimpleNamespace(name=name, arguments=json.dumps(arguments)),
                        )
                    ],
                ),
            )
        ],
        usage=SimpleNamespace(prompt_tokens=120, completion_tokens=25, total_tokens=145),
    )


def _make_text_completion(content: str) -> SimpleNamespace:
    return SimpleNamespace(
        model="openai/gpt-oss-120b",
        choices=[
            SimpleNamespace(
                finish_reason="stop",
                message=SimpleNamespace(content=content, reasoning="HIDDEN", tool_calls=[]),
            )
        ],
        usage=SimpleNamespace(prompt_tokens=140, completion_tokens=40, total_tokens=180),
    )


@pytest.mark.anyio
async def test_phase62_migration_preserves_users_and_enforces_persistence_and_isolation() -> None:
    db_url = _validated_isolated_test_db_url()

    # Step 1: Migrate empty test DB to Phase 6.1 (0001), register a user, then upgrade -> 0002.
    await asyncio.to_thread(_migrate_to_revision_sync, db_url, "0001_initial_users_and_sessions")

    settings_v1 = _build_pg_settings(db_url, llm_provider="mock", enable_routing=False, enable_tools=False, enable_rag=False)
    app_v1 = create_application(settings=settings_v1)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app_v1),
        base_url="http://localhost:8000",
    ) as client_legacy:
        reg_legacy = await client_legacy.post(
            "/auth/register",
            headers={"Origin": "http://localhost:3000"},
            json={
                "display_name": "Legacy Phase61 User",
                "email": "legacy.phase61@example.com",
                "password": "legacy passphrase one",
            },
        )
        assert reg_legacy.status_code == 201
        legacy_cookie = client_legacy.cookies.get(settings_v1.auth_cookie_name)
        assert legacy_cookie is not None
    await app_v1.state.database_manager.dispose()

    # Upgrade to Phase 6.2 head while Phase 6.1 user + session exist.
    await asyncio.to_thread(_migrate_to_revision_sync, db_url, "head")

    # Step 2: Boot fresh Phase 6.2 app with mocked Groq SDK capturing outbound payloads.
    captured_provider_calls: list[dict] = []

    async def fake_groq_create(**kwargs):
        captured_provider_calls.append(kwargs)
        last_user = next(
            (m.get("content", "") for m in reversed(kwargs.get("messages", [])) if m.get("role") == "user"),
            "",
        )
        system_msg = next(
            (m.get("content", "") for m in kwargs.get("messages", []) if m.get("role") == "system"),
            "",
        )
        # Inspect whether tool results were already supplied (Round 2)
        if any(m.get("role") == "tool" for m in kwargs.get("messages", [])):
            if "3,000" in last_user or "3000" in last_user:
                return _make_text_completion(
                    "Using USD 3,000.00 monthly essential expenses and USD 4,000.00 existing "
                    "liquid savings, a 6-month target is USD 18,000.00 (remaining gap USD 14,000.00)."
                )
            return _make_text_completion(
                "Using your saved USD 2,500.00 monthly essential expenses and USD 4,000.00 "
                "liquid savings, a 6-month target is USD 15,000.00 (remaining gap USD 11,000.00)."
            )

        if "emergency fund" in last_user.lower() and kwargs.get("tools"):
            if "3,000" in last_user or "3000" in last_user:
                return _make_tool_call_completion(
                    tool_call_id="call_override_ef",
                    name="calculate_emergency_fund",
                    arguments={
                        "essential_monthly_expenses": "3000.00",
                        "target_months": 6,
                        "existing_savings": "4000.00",
                    },
                )
            if "2500" in system_msg or "2,500" in system_msg:
                return _make_tool_call_completion(
                    tool_call_id="call_saved_ef",
                    name="calculate_emergency_fund",
                    arguments={
                        "essential_monthly_expenses": "2500.00",
                        "target_months": 6,
                        "existing_savings": "4000.00",
                    },
                )
        return _make_text_completion(
            "An educational overview without saved financial figures."
        )

    from app.llm.groq_provider import GroqLLMProvider

    mock_client = SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(create=AsyncMock(side_effect=fake_groq_create))),
        close=AsyncMock(),
    )
    settings_v2 = _build_pg_settings(db_url, llm_provider="groq", enable_routing=True, enable_tools=True, enable_rag=True)
    provider_v2 = GroqLLMProvider(
        api_key="gsk_test_fake_key_not_real",
        model_id="openai/gpt-oss-120b",
        async_client=mock_client,
    )
    app_v2 = create_application(
        settings=settings_v2,
        chat_service=ChatService(settings=settings_v2, llm_provider=provider_v2),
    )

    try:
        # Verify schema tables exist and pre-existing user session still works!
        async with app_v2.state.database_manager.session_scope() as session:
            conn = await session.connection()
            tables = set(await conn.run_sync(lambda sc: inspect(sc).get_table_names()))
            assert {
                "users",
                "user_sessions",
                "financial_profiles",
                "financial_goals",
                "conversations",
                "messages",
            }.issubset(tables)

        async with (
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app_v2),
                base_url="http://localhost:8000",
                cookies={settings_v2.auth_cookie_name: legacy_cookie},
            ) as client_legacy_after,
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app_v2),
                base_url="http://localhost:8000",
            ) as client_a,
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app_v2),
                base_url="http://localhost:8000",
            ) as client_b,
        ):
            # Legacy user & session preserved cleanly across migration 0002!
            legacy_me = await client_legacy_after.get("/auth/me")
            assert legacy_me.status_code == 200
            assert legacy_me.json()["user"]["email"] == "legacy.phase61@example.com"

            # Register two independent fictional accounts A and B.
            reg_a = await client_a.post(
                "/auth/register",
                headers={"Origin": "http://localhost:3000"},
                json={
                    "display_name": "Alice Phase62",
                    "email": "alice.p62@example.com",
                    "password": "alice passphrase p62",
                },
            )
            assert reg_a.status_code == 201
            csrf_a = reg_a.json()["csrf_token"]
            cookie_a = client_a.cookies.get(settings_v2.auth_cookie_name)
            assert cookie_a is not None

            reg_b = await client_b.post(
                "/auth/register",
                headers={"Origin": "http://localhost:3000"},
                json={
                    "display_name": "Bob Phase62",
                    "email": "bob.p62@example.com",
                    "password": "bob passphrase p62",
                },
            )
            assert reg_b.status_code == 201
            csrf_b = reg_b.json()["csrf_token"]

            headers_a = {"Origin": "http://localhost:3000", "X-CSRF-Token": csrf_a}
            headers_b = {"Origin": "http://localhost:3000", "X-CSRF-Token": csrf_b}

            # Profile precision & unknown-vs-zero persistence for Account A
            put_prof = await client_a.put(
                "/profile",
                headers=headers_a,
                json={
                    "preferred_currency": "USD",
                    "monthly_income": "6500.00",
                    "monthly_essential_expenses": "2500.00",
                    "monthly_other_expenses": None,  # unknown
                    "monthly_debt_payments": "0",    # explicit zero
                    "existing_liquid_savings": "4000.00",
                    "personalization_enabled": True,
                    "onboarding_status": "completed",
                },
            )
            assert put_prof.status_code == 200
            prof_body = put_prof.json()
            assert prof_body["monthly_income"] == "6500.00"
            assert prof_body["monthly_other_expenses"] is None
            assert prof_body["monthly_debt_payments"] == "0.00"
            assert prof_body["personalization_enabled"] is True

            # Reject JPY fractional input cleanly
            bad_jpy = await client_a.put(
                "/profile",
                headers=headers_a,
                json={"preferred_currency": "JPY", "monthly_income": "50000.5"},
            )
            assert bad_jpy.status_code == 422

            # Goal CRUD for Account A
            create_goal = await client_a.post(
                "/goals",
                headers=headers_a,
                json={
                    "name": "Emergency Buffer",
                    "category": "emergency_fund",
                    "target_amount": "15000.00",
                    "currency": "USD",
                    "current_saved_amount": "4000.00",
                },
            )
            assert create_goal.status_code == 201
            goal_a_id = create_goal.json()["id"]

            patch_goal = await client_a.patch(
                f"/goals/{goal_a_id}",
                headers=headers_a,
                json={"current_saved_amount": "4500.00"},
            )
            assert patch_goal.status_code == 200
            assert patch_goal.json()["current_saved_amount"] == "4500.00"

            # Conversation create + personalized calculator turn + idempotency deduplication
            conv_res = await client_a.post("/conversations", headers=headers_a, json={})
            assert conv_res.status_code == 201
            conv_a_id = conv_res.json()["id"]

            req_id = f"req-{uuid.uuid4()}"
            turn1 = await client_a.post(
                f"/conversations/{conv_a_id}/messages",
                headers=headers_a,
                json={
                    "message": "Calculate my 6-month emergency fund.",
                    "client_request_id": req_id,
                },
            )
            assert turn1.status_code == 200
            turn1_json = turn1.json()
            assert turn1_json["personalization_used"] is True
            assert turn1_json["calculations"][0]["result"]["target_emergency_fund"] == "15000.00"
            assert turn1_json["calculations"][0]["result"]["remaining_funding_gap"] == "11000.00"

            # Duplicate submission with identical client_request_id returns exact response without extra DB rows or LLM calls!
            calls_before_dup = len(captured_provider_calls)
            dup_turn1 = await client_a.post(
                f"/conversations/{conv_a_id}/messages",
                headers=headers_a,
                json={
                    "message": "Calculate my 6-month emergency fund.",
                    "client_request_id": req_id,
                },
            )
            assert dup_turn1.status_code == 200
            assert dup_turn1.json()["message_id"] == turn1_json["message_id"]
            assert len(captured_provider_calls) == calls_before_dup

            # Turn 2 overrides expenses to USD 3,000 without mutating stored DB profile (still 2500.00!)
            turn2 = await client_a.post(
                f"/conversations/{conv_a_id}/messages",
                headers=headers_a,
                json={
                    "message": "Actually calculate a 6-month emergency fund with USD 3,000 essential monthly expenses.",
                    "client_request_id": f"req-{uuid.uuid4()}",
                },
            )
            assert turn2.status_code == 200
            assert turn2.json()["calculations"][0]["result"]["target_emergency_fund"] == "18000.00"
            prof_after_override = await client_a.get("/profile")
            assert prof_after_override.json()["monthly_essential_expenses"] == "2500.00"

            # Currency conflict -> 0 LLM calls deterministic clarification
            calls_before_conflict = len(captured_provider_calls)
            conflict_turn = await client_a.post(
                f"/conversations/{conv_a_id}/messages",
                headers=headers_a,
                json={
                    "message": "Calculate my 6-month emergency fund in INR",
                    "client_request_id": f"req-{uuid.uuid4()}",
                },
            )
            assert conflict_turn.status_code == 200
            assert conflict_turn.json()["inference_request_count"] == 0
            assert len(captured_provider_calls) == calls_before_conflict

            # Disabled personalization sends ZERO profile data
            disable_res = await client_a.put(
                "/profile",
                headers=headers_a,
                json={"personalization_enabled": False},
            )
            assert disable_res.status_code == 200
            no_pers_turn = await client_a.post(
                "/chat",
                headers=headers_a,
                json={"message": "What is compounding?"},
            )
            assert no_pers_turn.status_code == 200
            assert no_pers_turn.json()["personalization_used"] is False

            # Rename conversation + verify cross-account UUID isolation from Account B
            rename_res = await client_a.patch(
                f"/conversations/{conv_a_id}",
                headers=headers_a,
                json={"title": "Alice Emergency Plan"},
            )
            assert rename_res.status_code == 200
            assert rename_res.json()["title"] == "Alice Emergency Plan"

            assert (await client_b.get(f"/conversations/{conv_a_id}")).status_code == 404
            assert (await client_b.patch(f"/conversations/{conv_a_id}", headers=headers_b, json={"title": "Hijack"})).status_code == 404
            assert (await client_b.delete(f"/conversations/{conv_a_id}", headers=headers_b)).status_code == 404
            assert (await client_b.post(f"/conversations/{conv_a_id}/messages", headers=headers_b, json={"message": "Hijack"})).status_code == 404
            assert (await client_b.patch(f"/goals/{goal_a_id}", headers=headers_b, json={"name": "Hijack"})).status_code == 404
            assert (await client_b.delete(f"/goals/{goal_a_id}", headers=headers_b)).status_code == 404
            assert (await client_b.get("/goals")).json()["goals"] == []
            assert (await client_b.get("/conversations")).json()["conversations"] == []

            # Confirm zero PII / unrelated income leaked to Groq payloads
            all_provider_json = json.dumps(captured_provider_calls)
            assert "alice.p62@example.com" not in all_provider_json
            assert "bob.p62@example.com" not in all_provider_json
            assert "6500" not in all_provider_json  # monthly_income must never leak into emergency-fund tool calls

            # Simulate failed + truncated rows in PostgreSQL -> verify authoritative history drops them
            async with app_v2.state.database_manager.session_scope() as session:
                max_seq = int(
                    (
                        await session.execute(
                            select(func.coalesce(func.max(Message.sequence_number), 0)).where(
                                Message.conversation_id == uuid.UUID(conv_a_id)
                            )
                        )
                    ).scalar_one()
                )
                session.add(
                    Message(
                        conversation_id=uuid.UUID(conv_a_id),
                        sequence_number=max_seq + 1,
                        role="user",
                        content="Aborted question",
                        status="completed",
                    )
                )
                session.add(
                    Message(
                        conversation_id=uuid.UUID(conv_a_id),
                        sequence_number=max_seq + 2,
                        role="assistant",
                        content="Partial truncated output",
                        status="truncated",
                        metadata_json={"was_truncated": True},
                    )
                )
            prepared_hist, _ = await app_v2.state.conversation_service.prepare_turn(
                uuid.UUID(reg_a.json()["user"]["id"]),
                uuid.UUID(conv_a_id),
                client_request_id=None,
            )
            assert all("Aborted question" not in h.content for h in prepared_hist)
    finally:
        await app_v2.state.chat_service.close()
        await app_v2.state.database_manager.dispose()

    # Step 3: Restart Simulation — Fresh FastAPI app & DatabaseManager verify full PostgreSQL persistence!
    app_restarted = create_application(settings=_build_pg_settings(db_url, llm_provider="mock"))
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app_restarted),
            base_url="http://localhost:8000",
            cookies={
                app_restarted.state.settings.auth_cookie_name: cookie_a,
                app_restarted.state.settings.auth_csrf_cookie_name: csrf_a,
            },
        ) as client_restarted:
            conv_detail = await client_restarted.get(f"/conversations/{conv_a_id}")
            assert conv_detail.status_code == 200
            detail_json = conv_detail.json()
            assert detail_json["conversation"]["title"] == "Alice Emergency Plan"
            first_assistant = detail_json["messages"][1]
            assert first_assistant["role"] == "assistant"
            assert first_assistant["metadata"]["calculations"][0]["result"]["target_emergency_fund"] == "15000.00"
            assert first_assistant["metadata"]["personalization_used"] is True

            # Verify Clear Profile works and removes profile values while preserving user/conversations.
            clear_res = await client_restarted.delete(
                "/profile",
                headers={"Origin": "http://localhost:3000", "X-CSRF-Token": csrf_a},
            )
            assert clear_res.status_code == 200
            assert clear_res.json()["monthly_income"] is None
            assert clear_res.json()["personalization_enabled"] is False
    finally:
        await app_restarted.state.database_manager.dispose()
