"""Offline unit and privacy/precision verification tests for Phase 6.2."""

from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock
import uuid

import pytest

from app.core.config import ApplicationSettings
from app.db.models import Message
from app.llm.groq_provider import GroqLLMProvider
from app.main import create_application
from app.schemas.profile import (
    FinancialGoalCreateRequest,
    FinancialProfileUpdateRequest,
    format_persisted_money,
)
from app.services.chat_service import ChatService
from app.services.conversation_service import extract_authoritative_completed_history
from app.services.personalization import (
    PersonalizationGoalSnapshot,
    PersonalizationProfileSnapshot,
    build_personalization_plan,
)
from tests.auth_test_helpers import InMemoryAuthRepository, create_authenticated_sync_client


def _make_tool_call_completion(*, tool_call_id: str, name: str, arguments: dict) -> SimpleNamespace:
    return SimpleNamespace(
        model="openai/gpt-oss-120b",
        choices=[
            SimpleNamespace(
                finish_reason="tool_calls",
                message=SimpleNamespace(
                    content=None,
                    reasoning="INTERNAL_REASONING",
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
        usage=SimpleNamespace(prompt_tokens=150, completion_tokens=30, total_tokens=180),
    )


def _make_text_completion(content: str) -> SimpleNamespace:
    return SimpleNamespace(
        model="openai/gpt-oss-120b",
        choices=[
            SimpleNamespace(
                finish_reason="stop",
                message=SimpleNamespace(
                    content=content,
                    reasoning="INTERNAL_REASONING",
                    tool_calls=[],
                ),
            )
        ],
        usage=SimpleNamespace(prompt_tokens=180, completion_tokens=45, total_tokens=225),
    )


def test_profile_and_goal_schema_precision_unknown_vs_zero_and_security() -> None:
    # Unknown blank inputs remain None, whereas explicit zero stays Decimal('0').
    profile = FinancialProfileUpdateRequest(
        preferred_currency="USD",
        monthly_income="",
        monthly_debt_payments="0",
        monthly_essential_expenses="2500.50",
        personalization_enabled=True,
    )
    assert profile.monthly_income is None
    assert profile.monthly_debt_payments == Decimal("0")
    assert profile.monthly_essential_expenses == Decimal("2500.50")
    assert format_persisted_money(Decimal("0.000"), currency_code="USD") == "0.00"
    assert format_persisted_money(Decimal("2500.500"), currency_code="USD") == "2500.50"

    # Binary floats rejected, JPY fractional decimals rejected, KWD 3dp accepted.
    with pytest.raises(ValueError, match="Binary float"):
        FinancialProfileUpdateRequest(monthly_income=1234.56)  # type: ignore[arg-type]

    with pytest.raises(ValueError, match="0 decimal places"):
        FinancialProfileUpdateRequest(
            preferred_currency="JPY",
            monthly_essential_expenses="10000.5",
        )

    kwd_goal = FinancialGoalCreateRequest(
        name="Kuwait Emergency Savings",
        category="emergency_fund",
        currency="KWD",
        target_amount="1500.255",
        current_saved_amount=None,
    )
    assert kwd_goal.target_amount == Decimal("1500.255")
    assert kwd_goal.current_saved_amount is None

    # Sensitive IDs / cards / extra spoofed user_id rejected.
    with pytest.raises(Exception):
        FinancialProfileUpdateRequest(user_id=str(uuid.uuid4()))  # type: ignore[call-arg]

    with pytest.raises(ValueError, match="bank account"):
        FinancialGoalCreateRequest(
            name="Pay card 4111-1111-1111-1111",
            category="debt_payoff",
            currency="USD",
            target_amount="1000",
        )


def test_personalization_minimal_context_precedence_and_unknown_vs_zero() -> None:
    base_snapshot = PersonalizationProfileSnapshot(
        preferred_currency="USD",
        country_or_jurisdiction=None,
        monthly_income=Decimal("7000.00"),
        monthly_essential_expenses=Decimal("2500.00"),
        monthly_other_expenses=Decimal("800.00"),
        monthly_debt_payments=None,  # UNKNOWN! Must never be coerced to zero.
        existing_liquid_savings=Decimal("4000.00"),
        risk_preference="moderate",
        personalization_enabled=True,
        goals=(
            PersonalizationGoalSnapshot(
                id=str(uuid.uuid4()),
                name="Education Fund",
                category="education",
                target_amount=Decimal("24000.00"),
                currency="USD",
                current_saved_amount=Decimal("6000.00"),
                target_date=None,
                status="active",
            ),
        ),
    )

    # 1. Emergency fund request pulls ONLY currency, essential expenses, liquid savings (NOT income/goals).
    ef_plan = build_personalization_plan(
        user_message="Calculate my 6-month emergency fund target.",
        profile_snapshot=base_snapshot,
    )
    assert ef_plan.used is True
    assert set(ef_plan.fields_used) == {
        "preferred_currency",
        "monthly_essential_expenses",
        "existing_liquid_savings",
    }
    assert "7000" not in (ef_plan.llm_context_block or "")
    assert "Education Fund" not in (ef_plan.llm_context_block or "")

    # 2. Pure conceptual question ("What is an emergency fund?") does NOT trigger profile numeric override.
    conceptual_plan = build_personalization_plan(
        user_message="What is an emergency fund and why is liquidity important?",
        profile_snapshot=base_snapshot,
    )
    assert conceptual_plan.used is False
    assert conceptual_plan.supplemental_slot_text is None

    # 3. Monthly savings request with unknown debt triggers clarification (NEVER treats NULL as 0).
    unknown_debt_plan = build_personalization_plan(
        user_message="How much can I save each month based on my profile?",
        profile_snapshot=base_snapshot,
    )
    assert unknown_debt_plan.conflict_or_missing_clarification is not None
    assert "monthly debt payments" in unknown_debt_plan.conflict_or_missing_clarification.lower()
    assert "monthly_debt_payments" in unknown_debt_plan.missing_fields

    # 4. Explicit zero debt computes exact deterministic cashflow without double-counting debt.
    known_zero_debt = PersonalizationProfileSnapshot(
        preferred_currency="USD",
        country_or_jurisdiction=None,
        monthly_income=Decimal("7000.00"),
        monthly_essential_expenses=Decimal("2500.00"),
        monthly_other_expenses=Decimal("800.00"),
        monthly_debt_payments=Decimal("0.00"),
        existing_liquid_savings=Decimal("4000.00"),
        risk_preference="moderate",
        personalization_enabled=True,
    )
    cashflow_plan = build_personalization_plan(
        user_message="How much can I save each month?",
        profile_snapshot=known_zero_debt,
    )
    assert cashflow_plan.deterministic_cashflow_reply is not None
    assert "USD 3700.00" in cashflow_plan.deterministic_cashflow_reply
    assert "Monthly debt payments (separate category, not double-counted): USD 0.00" in (
        cashflow_plan.deterministic_cashflow_reply
    )

    # 5. Disabled personalization exposes NOTHING.
    disabled_snapshot = PersonalizationProfileSnapshot(
        preferred_currency="USD",
        country_or_jurisdiction="United States",
        monthly_income=Decimal("7000.00"),
        monthly_essential_expenses=Decimal("2500.00"),
        monthly_other_expenses=Decimal("800.00"),
        monthly_debt_payments=Decimal("0.00"),
        existing_liquid_savings=Decimal("4000.00"),
        risk_preference="moderate",
        personalization_enabled=False,
        goals=base_snapshot.goals,
    )
    disabled_plan = build_personalization_plan(
        user_message="Calculate my 6-month emergency fund target.",
        profile_snapshot=disabled_snapshot,
    )
    assert disabled_plan.used is False
    assert disabled_plan.supplemental_slot_text is None
    assert disabled_plan.llm_context_block is None

    # 6. Currency mismatch (prompt in INR vs saved USD) triggers clarification (never combines currencies).
    conflict_plan = build_personalization_plan(
        user_message="Calculate my 6-month emergency fund in INR",
        profile_snapshot=base_snapshot,
    )
    assert conflict_plan.conflict_or_missing_clarification is not None
    assert "INR" in conflict_plan.conflict_or_missing_clarification
    assert "USD" in conflict_plan.conflict_or_missing_clarification

    # 7. USD preferred currency NEVER implies US tax jurisdiction when country_or_jurisdiction is NULL.
    tax_plan = build_personalization_plan(
        user_message="What are capital gains tax rules in my jurisdiction?",
        profile_snapshot=base_snapshot,
    )
    assert tax_plan.explicit_jurisdiction_hint is None


def test_authoritative_history_excludes_failed_truncated_and_unpaired_messages() -> None:
    conv_id = uuid.uuid4()
    msgs = [
        Message(id=uuid.uuid4(), conversation_id=conv_id, sequence_number=1, role="user", content="Q1", status="completed"),
        Message(id=uuid.uuid4(), conversation_id=conv_id, sequence_number=2, role="assistant", content="A1", status="completed", metadata_json={"was_truncated": False}),
        Message(id=uuid.uuid4(), conversation_id=conv_id, sequence_number=3, role="user", content="Q2 truncated", status="completed"),
        Message(id=uuid.uuid4(), conversation_id=conv_id, sequence_number=4, role="assistant", content="Partial", status="truncated", metadata_json={"was_truncated": True}),
        Message(id=uuid.uuid4(), conversation_id=conv_id, sequence_number=5, role="user", content="Q3 failed", status="completed"),
        Message(id=uuid.uuid4(), conversation_id=conv_id, sequence_number=6, role="assistant", content="Err", status="failed", metadata_json={}),
        Message(id=uuid.uuid4(), conversation_id=conv_id, sequence_number=7, role="user", content="Orphan Q4", status="completed"),
    ]
    extracted = extract_authoritative_completed_history(msgs)
    assert len(extracted) == 2
    assert [m.content for m in extracted] == ["Q1", "A1"]


@pytest.mark.anyio
async def test_personalized_calculator_execution_respects_overrides_and_excludes_pii() -> None:
    captured_calls: list[dict] = []

    async def fake_create(**kwargs):
        captured_calls.append(kwargs)
        if len(captured_calls) == 1:
            # First turn uses saved profile: 2500 expenses, 4000 existing savings
            return _make_tool_call_completion(
                tool_call_id="call_saved",
                name="calculate_emergency_fund",
                arguments={
                    "essential_monthly_expenses": "2500.00",
                    "target_months": 6,
                    "existing_savings": "4000.00",
                },
            )
        if len(captured_calls) == 2:
            return _make_text_completion(
                "Using your saved USD 2,500.00 monthly essential expenses and USD 4,000.00 "
                "liquid savings, a 6-month target is USD 15,000.00 with a USD 11,000.00 remaining gap."
            )
        if len(captured_calls) == 3:
            # Second turn overrides expenses to USD 3,000 while keeping saved 4000 savings
            return _make_tool_call_completion(
                tool_call_id="call_override",
                name="calculate_emergency_fund",
                arguments={
                    "essential_monthly_expenses": "3000.00",
                    "target_months": 6,
                    "existing_savings": "4000.00",
                },
            )
        return _make_text_completion(
            "Using your updated USD 3,000.00 monthly essential expenses and USD 4,000.00 "
            "existing savings, the 6-month emergency fund target is USD 18,000.00 (remaining gap USD 14,000.00)."
        )

    mock_create = AsyncMock(side_effect=fake_create)
    provider = GroqLLMProvider(
        api_key="gsk_test_fake_key_not_real",
        model_id="openai/gpt-oss-120b",
        async_client=SimpleNamespace(
            chat=SimpleNamespace(completions=SimpleNamespace(create=mock_create)),
            close=AsyncMock(),
        ),
    )
    settings = ApplicationSettings()
    settings.llm_provider = "groq"
    settings.groq_api_key = "gsk_test_fake_key_not_real"
    settings.enable_intelligent_routing = True
    settings.enable_financial_tools = True
    settings.enable_knowledge_retrieval = True

    chat_service = ChatService(settings=settings, llm_provider=provider)
    snapshot = PersonalizationProfileSnapshot(
        preferred_currency="USD",
        country_or_jurisdiction=None,
        monthly_income=Decimal("8500.00"),
        monthly_essential_expenses=Decimal("2500.00"),
        monthly_other_expenses=None,
        monthly_debt_payments=None,
        existing_liquid_savings=Decimal("4000.00"),
        risk_preference=None,
        personalization_enabled=True,
    )

    plan_1 = build_personalization_plan(
        user_message="Calculate my 6-month emergency fund.",
        profile_snapshot=snapshot,
    )
    resp_1 = await chat_service.generate_chat_response(
        "Calculate my 6-month emergency fund.",
        personalization_plan=plan_1,
    )
    assert resp_1.personalization_used is True
    assert resp_1.calculations[0].status == "success"
    assert resp_1.calculations[0].result is not None
    assert resp_1.calculations[0].result["target_emergency_fund"] == "15000.00"
    assert resp_1.calculations[0].result["remaining_funding_gap"] == "11000.00"

    # Override test: current turn states USD 3,000 expenses while profile had 2500.
    plan_2 = build_personalization_plan(
        user_message="Calculate a 6-month emergency fund if essential monthly expenses are USD 3,000.",
        profile_snapshot=snapshot,
    )
    resp_2 = await chat_service.generate_chat_response(
        "Calculate a 6-month emergency fund if essential monthly expenses are USD 3,000.",
        personalization_plan=plan_2,
    )
    assert resp_2.calculations[0].result is not None
    assert resp_2.calculations[0].result["target_emergency_fund"] == "18000.00"
    assert resp_2.calculations[0].result["remaining_funding_gap"] == "14000.00"

    # Confirm zero PII/income leaked in provider payloads for emergency fund prompts.
    serialized_payload = json.dumps(captured_calls)
    assert "8500" not in serialized_payload
    assert "@" not in serialized_payload
    await chat_service.close()
