"""Phase 6.3 tests: Deterministic Dashboard Decimal math, concurrency single-flight, and PostgreSQL integration.

Safety guarantees:
- Unit & ASGI concurrency tests run offline with mocked inference (ZERO Groq calls).
- Real PostgreSQL integration tests refuse to target `finance_copilot` or any non-test database.
"""

from __future__ import annotations

import asyncio
from datetime import date, datetime, timezone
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
from sqlalchemy import func, select

from app.core.config import ApplicationSettings
from app.db.models import Message
from app.db.session import DatabaseManager, normalize_async_database_url
from app.main import create_application
from app.schemas.chat import ChatResponse
from app.schemas.conversations import ConversationSummaryResponse
from app.schemas.profile import (
    FINANCIAL_DATA_COLLECTION_DISCLOSURE,
    FinancialGoalResponse,
    FinancialProfileResponse,
)
from app.services.chat_service import ChatService
from app.services.dashboard_service import build_dashboard_summary_from_records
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


def _sample_profile(
    user_id: uuid.UUID | None = None,
    **overrides: object,
) -> FinancialProfileResponse:
    base: dict[str, object] = {
        "user_id": user_id or uuid.uuid4(),
        "preferred_currency": "USD",
        "country_or_jurisdiction": None,
        "monthly_income": None,
        "monthly_essential_expenses": None,
        "monthly_other_expenses": None,
        "monthly_debt_payments": None,
        "existing_liquid_savings": None,
        "risk_preference": None,
        "personalization_enabled": False,
        "personalization_consent_at": None,
        "onboarding_status": "not_started",
        "has_profile_data": False,
        "data_use_disclosure": FINANCIAL_DATA_COLLECTION_DISCLOSURE,
        "created_at": None,
        "updated_at": None,
    }
    base.update(overrides)
    return FinancialProfileResponse(**base)  # type: ignore[arg-type]


def _sample_goal(
    user_id: uuid.UUID,
    **overrides: object,
) -> FinancialGoalResponse:
    now = datetime.now(timezone.utc)
    base: dict[str, object] = {
        "id": uuid.uuid4(),
        "user_id": user_id,
        "name": "Emergency Buffer",
        "category": "emergency_fund",
        "target_amount": "10000.00",
        "currency": "USD",
        "current_saved_amount": None,
        "target_date": None,
        "status": "active",
        "created_at": now,
        "updated_at": now,
    }
    base.update(overrides)
    return FinancialGoalResponse(**base)  # type: ignore[arg-type]


def test_dashboard_missing_and_partial_fields_never_default_to_zero() -> None:
    uid = uuid.uuid4()
    empty_summary = build_dashboard_summary_from_records(
        profile=_sample_profile(uid, preferred_currency=None),
        goals=[],
        recent_conversations=[],
        total_conversation_count=0,
    )
    assert empty_summary.overview.outgoings_status == "missing"
    assert empty_summary.overview.cash_flow_status == "incomplete"
    assert empty_summary.overview.total_monthly_outgoings is None
    assert empty_summary.overview.monthly_surplus_or_deficit is None
    assert empty_summary.overview.visualization.income_bar_percent is None
    assert empty_summary.overview.visualization.is_single_point_snapshot is True

    # Partial outgoings (essential known, other & debt unknown) must NOT pretend total/surplus is complete.
    partial_summary = build_dashboard_summary_from_records(
        profile=_sample_profile(
            uid,
            monthly_income="6000.00",
            monthly_essential_expenses="2500.00",
            has_profile_data=True,
        ),
        goals=[],
        recent_conversations=[],
        total_conversation_count=0,
    )
    assert partial_summary.overview.outgoings_status == "partial"
    assert partial_summary.overview.total_monthly_outgoings is None
    assert partial_summary.overview.known_monthly_outgoings_subtotal == "2500.00"
    assert partial_summary.overview.cash_flow_status == "incomplete"
    assert partial_summary.overview.monthly_surplus_or_deficit is None
    assert set(partial_summary.overview.missing_outgoing_fields) == {
        "monthly_other_expenses",
        "monthly_debt_payments",
    }


def test_dashboard_explicit_zero_negative_cashflow_and_non_double_counted_debt() -> None:
    uid = uuid.uuid4()

    # Zero income with explicit non-zero outgoings -> exact negative deficit.
    deficit_summary = build_dashboard_summary_from_records(
        profile=_sample_profile(
            uid,
            monthly_income="0.00",
            monthly_essential_expenses="1200.00",
            monthly_other_expenses="300.00",
            monthly_debt_payments="500.00",
            has_profile_data=True,
        ),
        goals=[],
        recent_conversations=[],
        total_conversation_count=0,
    )
    assert deficit_summary.overview.outgoings_status == "complete"
    assert deficit_summary.overview.total_monthly_outgoings == "2000.00"
    assert deficit_summary.overview.cash_flow_status == "deficit"
    assert deficit_summary.overview.monthly_surplus_or_deficit == "-2000.00"

    # Positive surplus: verifies debt payments are added ONCE alongside essential + other.
    surplus_summary = build_dashboard_summary_from_records(
        profile=_sample_profile(
            uid,
            monthly_income="8000.00",
            monthly_essential_expenses="3000.00",
            monthly_other_expenses="1000.00",
            monthly_debt_payments="1500.00",
            existing_liquid_savings="15000.00",
            has_profile_data=True,
        ),
        goals=[],
        recent_conversations=[],
        total_conversation_count=0,
    )
    assert surplus_summary.overview.total_monthly_outgoings == "5500.00"
    assert surplus_summary.overview.cash_flow_status == "surplus"
    assert surplus_summary.overview.monthly_surplus_or_deficit == "2500.00"
    assert surplus_summary.overview.visualization.income_bar_percent == 100.0
    assert surplus_summary.overview.visualization.debt_share_percent == pytest.approx(27.3, abs=0.1)


def test_dashboard_minor_units_large_exact_decimals_and_goal_edge_cases() -> None:
    uid = uuid.uuid4()

    # 3-decimal KWD with large exact amounts -> zero float rounding loss.
    kwd_summary = build_dashboard_summary_from_records(
        profile=_sample_profile(
            uid,
            preferred_currency="KWD",
            monthly_income="1000000000000.000",
            monthly_essential_expenses="250000000000.125",
            monthly_other_expenses="0.000",
            monthly_debt_payments="0.000",
            existing_liquid_savings="50000.000",
            has_profile_data=True,
        ),
        goals=[
            _sample_goal(
                uid,
                name="Unknown Progress Goal",
                currency="KWD",
                target_amount="1000.000",
                current_saved_amount=None,
            ),
            _sample_goal(
                uid,
                name="Exceeded JPY Goal",
                currency="JPY",
                target_amount="100000",
                current_saved_amount="125000",
                status="completed",
            ),
            _sample_goal(
                uid,
                name="Active Halfway Goal",
                currency="USD",
                target_amount="10000.00",
                current_saved_amount="2500.00",
                target_date=date(2028, 6, 15),
            ),
        ],
        recent_conversations=[],
        total_conversation_count=0,
    )
    assert kwd_summary.minor_unit_decimals == 3
    assert kwd_summary.overview.total_monthly_outgoings == "250000000000.125"
    assert kwd_summary.overview.monthly_surplus_or_deficit == "749999999999.875"

    # Unknown goal progress MUST stay unknown even though existing_liquid_savings is 50000.000!
    unknown_goal = kwd_summary.goals[0]
    assert unknown_goal.progress_status == "unknown"
    assert unknown_goal.progress_percent is None
    assert unknown_goal.remaining_amount is None
    assert unknown_goal.currency_matches_profile is True

    # Exceeded goal keeps accurate >100% progress while capping visualization bar at 100.0.
    exceeded_goal = kwd_summary.goals[1]
    assert exceeded_goal.progress_status == "exceeded"
    assert exceeded_goal.progress_percent == 125.0
    assert exceeded_goal.bar_fill_percent == 100.0
    assert exceeded_goal.surplus_above_target == "25000"
    assert exceeded_goal.remaining_amount == "0"
    assert exceeded_goal.currency_matches_profile is False

    # Multi-currency summary reports distinct ISO codes cleanly without cross-currency summing.
    assert kwd_summary.goals_summary.total_count == 3
    assert kwd_summary.goals_summary.active_count == 2
    assert kwd_summary.goals_summary.completed_count == 1
    assert kwd_summary.goals_summary.has_multiple_currencies is True
    assert kwd_summary.goals_summary.has_currency_mismatch_with_profile is True
    assert kwd_summary.goals_summary.currencies_present == ["JPY", "KWD", "USD"]


@pytest.mark.anyio
async def test_dashboard_requires_auth_and_single_flight_deduplicates_concurrent_requests() -> None:
    settings = ApplicationSettings()
    settings.auth_allow_insecure_http_cookies = True
    settings.database_url = ""
    settings.enable_intelligent_routing = False
    settings.enable_financial_tools = False
    settings.enable_knowledge_retrieval = False

    # Build a fake ConversationService implementing the exact interface needed offline.
    conv_id = uuid.uuid4()
    alice_id = uuid.uuid4()

    class _FakeConversationService:
        def __init__(self) -> None:
            from app.services.conversation_service import InFlightTurnCoordinator

            self._in_flight = InFlightTurnCoordinator()
            self.persist_calls = 0

        @property
        def in_flight_coordinator(self):
            return self._in_flight

        async def prepare_turn(self, **_kwargs):
            return [], None

        async def persist_completed_exchange(self, *, user_id, conversation_id, user_message, chat_response, client_request_id):
            self.persist_calls += 1
            return chat_response.model_copy(
                update={
                    "conversation_id": conversation_id,
                    "message_id": uuid.uuid4(),
                }
            )

    llm_entered = asyncio.Event()
    release_llm = asyncio.Event()
    llm_call_count = 0

    class _CountingSlowChatService(ChatService):
        async def generate_chat_response(
            self,
            user_message: str,
            conversation_history=(),
            personalization_plan=None,
        ) -> ChatResponse:
            nonlocal llm_call_count
            llm_call_count += 1
            llm_entered.set()
            await release_llm.wait()
            return ChatResponse(
                reply="Single-flight reply for concurrent duplicate request.",
                is_mock=True,
                disclaimer="Educational only.",
                timestamp=datetime.now(timezone.utc),
                provider="mock",
            )

    fake_conv = _FakeConversationService()
    chat_srv = _CountingSlowChatService(settings=settings)
    app = create_application(
        settings=settings,
        chat_service=chat_srv,
        auth_repository=InMemoryAuthRepository(),
        conversation_service=fake_conv,  # type: ignore[arg-type]
    )

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://localhost:8000",
    ) as client:
        # Unauthenticated dashboard fails closed with 401.
        unauth_res = await client.get("/dashboard")
        assert unauth_res.status_code == 401

        # Verify single-flight deduplication through `execute_authenticated_chat_turn`.
        from app.api.chat_execution import execute_authenticated_chat_turn

        req_id = "same-client-request-123"
        t1 = asyncio.create_task(
            execute_authenticated_chat_turn(
                user_id=alice_id,
                user_message="Explain compounding",
                fallback_client_history=[],
                conversation_id=conv_id,
                client_request_id=req_id,
                chat_service=chat_srv,
                profile_service=app.state.profile_service,
                conversation_service=fake_conv,  # type: ignore[arg-type]
                settings=settings,
            )
        )
        await llm_entered.wait()

        # Concurrent duplicate request from same user arrives while leader is in Phase 2 inference.
        t2 = asyncio.create_task(
            execute_authenticated_chat_turn(
                user_id=alice_id,
                user_message="Explain compounding",
                fallback_client_history=[],
                conversation_id=conv_id,
                client_request_id=req_id,
                chat_service=chat_srv,
                profile_service=app.state.profile_service,
                conversation_service=fake_conv,  # type: ignore[arg-type]
                settings=settings,
            )
        )
        # Cancel a third waiter to prove `asyncio.shield` prevents aborting the leader!
        t3_waiter = asyncio.create_task(
            execute_authenticated_chat_turn(
                user_id=alice_id,
                user_message="Explain compounding",
                fallback_client_history=[],
                conversation_id=conv_id,
                client_request_id=req_id,
                chat_service=chat_srv,
                profile_service=app.state.profile_service,
                conversation_service=fake_conv,  # type: ignore[arg-type]
                settings=settings,
            )
        )
        await asyncio.sleep(0.01)
        t3_waiter.cancel()
        with pytest.raises(asyncio.CancelledError):
            await t3_waiter

        release_llm.set()
        res1, res2 = await asyncio.gather(t1, t2)
        assert llm_call_count == 1
        assert fake_conv.persist_calls == 1
        assert res1.message_id is not None
        assert res1.message_id == res2.message_id
        assert res1.reply == res2.reply


@pytest.mark.skipif(
    not RAW_TEST_DATABASE_URL,
    reason="Requires an isolated PostgreSQL TEST_DATABASE_URL environment variable.",
)
@pytest.mark.anyio
async def test_phase63_real_postgres_dashboard_and_concurrent_request_deduplication() -> None:
    db_url = _validated_isolated_test_db_url()

    await asyncio.to_thread(
        alembic_command.downgrade, _alembic_config_for_url(db_url), "base"
    )
    await asyncio.to_thread(
        alembic_command.upgrade, _alembic_config_for_url(db_url), "head"
    )

    llm_calls = 0
    leader_inside_llm = asyncio.Event()
    release_llm = asyncio.Event()

    class _ControlledProviderChatService(ChatService):
        async def generate_chat_response(
            self,
            user_message: str,
            conversation_history=(),
            personalization_plan=None,
        ) -> ChatResponse:
            nonlocal llm_calls
            llm_calls += 1
            leader_inside_llm.set()
            await release_llm.wait()
            return ChatResponse(
                reply="PostgreSQL concurrent idempotent educational reply.",
                is_mock=True,
                disclaimer="Experimental educational reply.",
                timestamp=datetime.now(timezone.utc),
                provider="mock",
            )

    settings = ApplicationSettings()
    settings.environment_name = "test"
    settings.database_url = db_url
    settings.llm_provider = "mock"
    settings.enable_intelligent_routing = False
    settings.enable_financial_tools = False
    settings.enable_knowledge_retrieval = False
    settings.auth_allow_insecure_http_cookies = True
    settings.auth_login_rate_limit_max_attempts = 20

    app = create_application(
        settings=settings,
        chat_service=_ControlledProviderChatService(settings=settings),
    )

    try:
        async with (
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url="http://localhost:8000",
            ) as alice_client,
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url="http://localhost:8000",
            ) as bob_client,
        ):
            reg_alice = await alice_client.post(
                "/auth/register",
                headers={"Origin": "http://localhost:3000"},
                json={
                    "display_name": "Alice Dashboard",
                    "email": "alice.dash63@example.com",
                    "password": "alice secure passphrase",
                },
            )
            assert reg_alice.status_code == 201
            alice_csrf = reg_alice.json()["csrf_token"]

            reg_bob = await bob_client.post(
                "/auth/register",
                headers={"Origin": "http://localhost:3000"},
                json={
                    "display_name": "Bob Isolated",
                    "email": "bob.dash63@example.com",
                    "password": "bob secure passphrase",
                },
            )
            assert reg_bob.status_code == 201
            bob_csrf = reg_bob.json()["csrf_token"]

            # 1. Empty initial dashboard uses NULL (never fabricated 0s).
            dash_empty = await alice_client.get("/dashboard")
            assert dash_empty.status_code == 200
            dash_empty_json = dash_empty.json()
            assert dash_empty_json["overview"]["outgoings_status"] == "missing"
            assert dash_empty_json["overview"]["cash_flow_status"] == "incomplete"
            assert dash_empty_json["goals_summary"]["total_count"] == 0

            # 2. Save Alice's financial profile & goal -> dashboard reflects exact PostgreSQL state.
            put_prof = await alice_client.put(
                "/profile",
                headers={"Origin": "http://localhost:3000", "X-CSRF-Token": alice_csrf},
                json={
                    "preferred_currency": "USD",
                    "monthly_income": "7500.00",
                    "monthly_essential_expenses": "3000.00",
                    "monthly_other_expenses": "1000.00",
                    "monthly_debt_payments": "500.00",
                    "existing_liquid_savings": "12000.00",
                    "personalization_enabled": True,
                    "onboarding_status": "completed",
                },
            )
            assert put_prof.status_code == 200

            post_goal = await alice_client.post(
                "/goals",
                headers={"Origin": "http://localhost:3000", "X-CSRF-Token": alice_csrf},
                json={
                    "name": "Emergency Buffer",
                    "category": "emergency_fund",
                    "target_amount": "18000.00",
                    "currency": "USD",
                    "current_saved_amount": "4500.00",
                },
            )
            assert post_goal.status_code == 201

            dash_populated = await alice_client.get("/dashboard")
            assert dash_populated.status_code == 200
            d_json = dash_populated.json()
            assert d_json["currency"] == "USD"
            assert d_json["overview"]["total_monthly_outgoings"] == "4500.00"
            assert d_json["overview"]["monthly_surplus_or_deficit"] == "3000.00"
            assert d_json["overview"]["cash_flow_status"] == "surplus"
            assert len(d_json["goals"]) == 1
            assert d_json["goals"][0]["progress_percent"] == 25.0
            assert d_json["goals"][0]["remaining_amount"] == "13500.00"

            # 3. Create conversation & fire 2 simultaneous POSTs with identical client_request_id!
            conv_res = await alice_client.post(
                "/conversations",
                headers={"Origin": "http://localhost:3000", "X-CSRF-Token": alice_csrf},
                json={"title": "Concurrent Test"},
            )
            assert conv_res.status_code == 201
            conv_id = conv_res.json()["id"]

            dup_req_id = "pg-concurrent-dup-req-001"
            req_one = asyncio.create_task(
                alice_client.post(
                    f"/conversations/{conv_id}/messages",
                    headers={"Origin": "http://localhost:3000", "X-CSRF-Token": alice_csrf},
                    json={"message": "Concurrent message check", "client_request_id": dup_req_id},
                )
            )
            await leader_inside_llm.wait()

            # Second identical request arrives BEFORE leader finishes LLM phase.
            req_two = asyncio.create_task(
                alice_client.post(
                    f"/conversations/{conv_id}/messages",
                    headers={"Origin": "http://localhost:3000", "X-CSRF-Token": alice_csrf},
                    json={"message": "Concurrent message check", "client_request_id": dup_req_id},
                )
            )
            # Bob attempting Alice's conversation UUID concurrently MUST still receive 404 (isolated key includes user_id).
            bob_intrusion = await bob_client.post(
                f"/conversations/{conv_id}/messages",
                headers={"Origin": "http://localhost:3000", "X-CSRF-Token": bob_csrf},
                json={"message": "Intrusion", "client_request_id": dup_req_id},
            )
            assert bob_intrusion.status_code == 404

            release_llm.set()
            r1, r2 = await asyncio.gather(req_one, req_two)
            assert r1.status_code == 200
            assert r2.status_code == 200
            assert r1.json()["message_id"] == r2.json()["message_id"]
            assert llm_calls == 1

            # Verify strictly 1 user message + 1 assistant message persisted in PostgreSQL.
            async with app.state.database_manager.session_scope() as session:
                msg_count = int(
                    (
                        await session.execute(
                            select(func.count(Message.id)).where(
                                Message.conversation_id == uuid.UUID(conv_id)
                            )
                        )
                    ).scalar_one()
                )
                assert msg_count == 2

            # 4. Bob's dashboard remains completely isolated and empty.
            bob_dash = await bob_client.get("/dashboard")
            assert bob_dash.status_code == 200
            assert bob_dash.json()["goals_summary"]["total_count"] == 0
            assert bob_dash.json()["total_conversation_count"] == 0
            assert bob_dash.json()["overview"]["monthly_income"] is None
    finally:
        await app.state.database_manager.dispose()
