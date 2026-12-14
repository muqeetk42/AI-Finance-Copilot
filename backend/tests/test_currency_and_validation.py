"""Offline regression tests for Phase 5.1B (Structured Currency Integrity — FC-001)
and Phase 5.1C (Financial Input Validation Boundary).

Runs 100% offline with zero live Groq calls, zero external currency APIs, and
deterministic mocked providers.
"""

from __future__ import annotations

from collections.abc import Sequence
from decimal import Decimal
import json
from typing import Any

import pytest

from app.core.config import ApplicationSettings
from app.finance.currency import (
    SUPPORTED_CURRENCIES,
    CurrencyContext,
    CurrencyProvenance,
    CurrencyResolutionStatus,
    check_explanation_currency_consistency,
    has_conflicting_monetary_currencies,
    make_resolved_currency_context,
    resolve_currency_for_calculation,
    resolve_currency_from_text,
)
from app.llm.base import (
    BaseLLMProvider,
    LLMGenerationResult,
    LLMMessage,
    LLMTokenUsage,
    LLMToolCall,
    LLMToolConversationMessage,
    ToolChoiceMode,
)
from app.schemas.chat import ChatRequest, ConversationHistoryMessage
from app.services.chat_service import ChatService
from app.services.query_router import FinancialQueryRouter
from app.services.route_models import QueryRoute
from app.services.tool_orchestrator import FinancialToolOrchestrator, OrchestrationStatus
from app.tools import ToolExecutionStatus, create_financial_tool_dispatcher


class _MockCurrencyDriftProvider(BaseLLMProvider):
    """Programmable offline mock provider inspecting Round-2 payloads and simulating drift."""

    def __init__(
        self,
        *,
        tool_call: LLMToolCall,
        round_2_reply: str,
    ) -> None:
        self._tool_call = tool_call
        self._round_2_reply = round_2_reply
        self.call_count: int = 0
        self.round_2_tool_messages: list[str] = []

    @property
    def provider_name(self) -> str:
        return "mock-phase51"

    @property
    def model_id(self) -> str:
        return "mock-phase51-v1"

    @property
    def is_mock(self) -> bool:
        return True

    async def generate_response(
        self,
        user_message: str,
        system_prompt: str,
        conversation_history: Sequence[LLMMessage] = (),
    ) -> LLMGenerationResult:
        self.call_count += 1
        return LLMGenerationResult(
            content="Mock direct response.",
            model_id=self.model_id,
            provider=self.provider_name,
            is_mock=True,
            finish_reason="stop",
            was_truncated=False,
            latency_seconds=0.002,
            token_usage=LLMTokenUsage(input_tokens=100, completion_tokens=20, total_tokens=120),
        )

    async def generate_with_tools(
        self,
        *,
        system_prompt: str,
        messages: Sequence[LLMToolConversationMessage],
        tools: Sequence[dict[str, Any]] = (),
        tool_choice: ToolChoiceMode | None = "auto",
    ) -> LLMGenerationResult:
        self.call_count += 1
        tool_msgs = [m.content for m in messages if m.role == "tool" and m.content]
        if not tool_msgs:
            return LLMGenerationResult(
                content="",
                model_id=self.model_id,
                provider=self.provider_name,
                is_mock=True,
                finish_reason="tool_calls",
                was_truncated=False,
                latency_seconds=0.003,
                token_usage=LLMTokenUsage(input_tokens=200, completion_tokens=30, total_tokens=230),
                tool_calls=(self._tool_call,),
            )
        self.round_2_tool_messages.extend(tool_msgs)
        return LLMGenerationResult(
            content=self._round_2_reply,
            model_id=self.model_id,
            provider=self.provider_name,
            is_mock=True,
            finish_reason="stop",
            was_truncated=False,
            latency_seconds=0.003,
            token_usage=LLMTokenUsage(input_tokens=240, completion_tokens=45, total_tokens=285),
        )


# ------------------------------------------------------------------------------
# 1. Milestone 5.1B: Currency Registry & Resolution Rules
# ------------------------------------------------------------------------------


def test_supported_currency_registry_minor_units() -> None:
    """Confirm all 11 required currencies exist with exact ISO 4217 minor-unit precision."""
    expected_minor_units = {
        "INR": 2,
        "USD": 2,
        "CAD": 2,
        "AUD": 2,
        "EUR": 2,
        "GBP": 2,
        "JPY": 0,
        "CNY": 2,
        "KRW": 0,
        "KWD": 3,
        "BHD": 3,
    }
    assert set(SUPPORTED_CURRENCIES.keys()) == set(expected_minor_units.keys())
    for code, expected_decimals in expected_minor_units.items():
        assert SUPPORTED_CURRENCIES[code].minor_unit_decimals == expected_decimals


@pytest.mark.parametrize(
    ("text", "expected_code", "expected_decimals"),
    [
        ("Calculate compound interest on ₹1.5 lakh at 7% for 5 years.", "INR", 2),
        ("Calculate EMI on a USD 15000 loan at 8% for 36 months.", "USD", 2),
        ("What is the EMI for US$15,000 at 8% over 3 years?", "USD", 2),
        ("Calculate EMI on CAD $10,000 at 7.5% for 48 months.", "CAD", 2),
        ("Invest AUD 5000 at 6% annually for 4 years.", "AUD", 2),
        ("Build an emergency fund of 200,000 Japanese yen per month for 6 months.", "JPY", 0),
        ("Save 5,000 Kuwaiti dinars in 24 months.", "KWD", 3),
        ("Calculate loan EMI for BHD 2500.500 at 5% for 24 months.", "BHD", 3),
        ("Invest 500,000 South Korean won monthly for 12 months.", "KRW", 0),
        ("Invest €10,000 at 5% compounded annually for 3 years.", "EUR", 2),
        ("Loan of £20,000 at 6% for 36 months.", "GBP", 2),
        ("Invest RMB 10,000 at 4% for 2 years.", "CNY", 2),
    ],
)
def test_currency_resolution_examples_and_compound_iso_symbols(
    text: str,
    expected_code: str,
    expected_decimals: int,
) -> None:
    """Verify explicit ISO/symbol/word resolution including `CAD $10,000` (never conflicting)."""
    ctx = resolve_currency_from_text(text)
    assert ctx.resolution_status == CurrencyResolutionStatus.RESOLVED
    assert ctx.code == expected_code
    assert ctx.minor_unit_decimals == expected_decimals
    assert ctx.is_conflicting is False

    conflict, _ = has_conflicting_monetary_currencies(text)
    assert conflict is False


def test_ambiguous_dollar_and_yen_symbols_never_assume_usd_or_jpy() -> None:
    """Bare `$`, `'dollars'`, and `'¥'` MUST stay ambiguous instead of silently mapping to USD/JPY."""
    for dollar_prompt in (
        "Invest $2,000 initially and $300 monthly at 7% for 36 months.",
        "I want to save 10,000 dollars in 24 months.",
    ):
        ctx = resolve_currency_from_text(dollar_prompt)
        assert ctx.resolution_status == CurrencyResolutionStatus.AMBIGUOUS_SYMBOL
        assert ctx.code is None
        assert ctx.display_label == "$"
        assert "AMBIGUOUS_DOLLAR" in ctx.detected_markers
        assert ctx.ambiguity_note is not None

    yen_ctx = resolve_currency_from_text("Calculate EMI on ¥500,000 at 4% for 24 months.")
    assert yen_ctx.resolution_status == CurrencyResolutionStatus.AMBIGUOUS_SYMBOL
    assert yen_ctx.code is None
    assert yen_ctx.display_label == "¥"
    assert "AMBIGUOUS_YEN" in yen_ctx.detected_markers
    assert yen_ctx.ambiguity_note is not None

    neutral_ctx = resolve_currency_from_text("Calculate EMI on 500000 at 9% for 60 months.")
    assert neutral_ctx.resolution_status == CurrencyResolutionStatus.UNSPECIFIED
    assert neutral_ctx.code is None
    assert neutral_ctx.display_label is None


def test_router_distinguishes_cad_dollar_conceptual_mentions_and_mixed_monetary_conflicts() -> None:
    """CAD $10,000 and conceptual multi-currency prose are allowed; mixed calculation amounts clarify."""
    router = FinancialQueryRouter()

    # 1. CAD $10,000 must route to FINANCIAL_TOOLS, NOT conflicting_currencies!
    cad_decision = router.route("Calculate EMI on CAD $10,000 at 8% for 36 months.")
    assert cad_decision.route == QueryRoute.FINANCIAL_TOOLS

    # 2. Conceptual multi-currency mention must NOT trigger conflicting_currencies!
    concept_decision = router.route(
        "Explain how inflation reduces purchasing power for USD and EUR savings over time."
    )
    assert concept_decision.route == QueryRoute.KNOWLEDGE_RETRIEVAL
    assert concept_decision.reason_code != "conflicting_currencies"

    # 3. Genuine mixed-currency calculation input MUST trigger conflicting_currencies!
    mixed_decision = router.route(
        "Calculate the future value if I invest $5,000 initially and ₹10,000 every month for 5 years at 8%."
    )
    assert mixed_decision.route == QueryRoute.CLARIFICATION_REQUIRED
    assert mixed_decision.reason_code == "conflicting_currencies"

    # 4. Currency NEVER implies sovereign tax jurisdiction!
    tax_in_symbol = router.route("What are the capital gains tax rules on ₹5 lakh profit?")
    assert tax_in_symbol.route == QueryRoute.CLARIFICATION_REQUIRED
    assert "jurisdiction" in tax_in_symbol.missing_information


# ------------------------------------------------------------------------------
# 2. Milestone 5.1B: Scoped Conversation Currency Inheritance
# ------------------------------------------------------------------------------


def test_scoped_currency_inheritance_allows_same_topic_and_blocks_unrelated_or_assistant_leakage() -> None:
    """Verify Section 8 positive follow-up example and unrelated-rent counterexample."""
    from app.services.query_router import extract_same_topic_calc_user_turns

    # Positive example: Turn 1 USD loan EMI -> Turn 2 rate change inherits USD!
    history_same_topic = [
        {"role": "user", "content": "Calculate EMI on a USD 15,000 loan at 8% for 36 months."},
        {"role": "assistant", "content": "Your monthly payment is USD 470.05."},
    ]
    same_turns, is_follow_up = extract_same_topic_calc_user_turns(
        "What if the interest rate changes to 10%?",
        history_same_topic,
    )
    assert is_follow_up is True
    assert len(same_turns) == 1
    inherited_ctx = resolve_currency_for_calculation(
        "What if the interest rate changes to 10%?",
        same_topic_prior_user_texts=same_turns,
        allow_follow_up_inheritance=is_follow_up,
    )
    assert inherited_ctx.resolution_status == CurrencyResolutionStatus.RESOLVED
    assert inherited_ctx.code == "USD"
    assert inherited_ctx.provenance == CurrencyProvenance.INHERITED_SAME_TOPIC_USER_TURN

    # Counterexample: Turn 1 unrelated rent in USD -> Turn 2 standalone EMI MUST NOT inherit USD!
    history_unrelated_rent = [
        {"role": "user", "content": "My rent is USD 2,000."},
        {"role": "assistant", "content": "Thanks for sharing your monthly rent."},
    ]
    unrelated_turns, is_rent_follow_up = extract_same_topic_calc_user_turns(
        "Calculate EMI on 500000 at 9% for five years.",
        history_unrelated_rent,
    )
    assert is_rent_follow_up is False
    assert unrelated_turns == []
    neutral_emi_ctx = resolve_currency_for_calculation(
        "Calculate EMI on 500000 at 9% for five years.",
        same_topic_prior_user_texts=unrelated_turns,
        allow_follow_up_inheritance=is_rent_follow_up,
    )
    assert neutral_emi_ctx.resolution_status == CurrencyResolutionStatus.UNSPECIFIED
    assert neutral_emi_ctx.code is None

    # Assistant-generated currency in history MUST NEVER be inherited!
    history_assistant_invented = [
        {"role": "user", "content": "Calculate EMI on 500000 at 9% for 60 months."},
        {"role": "assistant", "content": "Assuming INR, your payment is ₹10,379.18."},
    ]
    ast_turns, ast_follow_up = extract_same_topic_calc_user_turns(
        "What if the interest rate changes to 10%?",
        history_assistant_invented,
    )
    assert ast_follow_up is True
    ast_ctx = resolve_currency_for_calculation(
        "What if the interest rate changes to 10%?",
        same_topic_prior_user_texts=ast_turns,
        allow_follow_up_inheritance=ast_follow_up,
    )
    assert ast_ctx.resolution_status == CurrencyResolutionStatus.UNSPECIFIED
    assert ast_ctx.code is None


# ------------------------------------------------------------------------------
# 3. Milestone 5.1B: End-to-End Propagation & Currency Drift Safeguard
# ------------------------------------------------------------------------------


@pytest.mark.anyio
async def test_currency_drift_safeguard_catches_usd_to_inr_and_inr_to_usd_with_zero_extra_calls() -> None:
    """Verify USD->INR and INR->USD prose drift discards misleading prose and serves deterministic summary."""
    # 1. USD -> INR drift (mirrors Phase 4.6 E2E-H09)
    usd_provider = _MockCurrencyDriftProvider(
        tool_call=LLMToolCall(
            tool_call_id="call_sip_usd",
            tool_name="calculate_recurring_investment",
            raw_arguments_json=json.dumps(
                {
                    "initial_investment": "2000",
                    "monthly_contribution": "300",
                    "nominal_annual_return_rate_percent": "7",
                    "months": 36,
                    "contribution_timing": "end_of_month",
                }
            ),
        ),
        round_2_reply="Result: Future value after 36 months is ₹ 14,444.88.",
    )
    orchestrator = FinancialToolOrchestrator(llm_provider=usd_provider)
    usd_res = await orchestrator.run(
        "Invest USD 2,000 initially and USD 300 monthly at 7% for three years."
    )
    assert usd_res.status == OrchestrationStatus.PARTIAL_EXPLANATION_FAILED
    assert usd_res.assistant_explanation is None
    assert usd_res.deterministic_summary is not None
    assert "USD 14,444.88" in usd_res.deterministic_summary
    assert "₹" not in usd_res.deterministic_summary
    assert usd_res.error is not None
    assert usd_res.error.code == "currency_mismatch_fallback"
    assert usd_res.inference_request_count == 2  # Zero extra LLM calls!
    assert usd_provider.call_count == 2
    assert usd_res.successful_calculations[0].execution.currency is not None
    assert usd_res.successful_calculations[0].execution.currency.code == "USD"
    # Confirm Round-2 tool payload carried backend currency metadata!
    r2_payload = json.loads(usd_provider.round_2_tool_messages[0])
    assert r2_payload["currency"]["code"] == "USD"
    assert r2_payload["currency"]["minor_unit_decimals"] == 2

    # 2. INR -> USD drift through full ChatService pipeline
    inr_provider = _MockCurrencyDriftProvider(
        tool_call=LLMToolCall(
            tool_call_id="call_emi_inr",
            tool_name="calculate_loan_emi",
            raw_arguments_json=json.dumps(
                {
                    "principal": "500000",
                    "nominal_annual_rate_percent": "9.5",
                    "duration_months": 48,
                }
            ),
        ),
        round_2_reply="Your monthly EMI is $12,561.57 and total interest is $102,955.28.",
    )
    settings = ApplicationSettings()
    settings.enable_financial_tools = True
    settings.enable_intelligent_routing = False
    chat_service = ChatService(settings=settings, llm_provider=inr_provider)
    chat_resp = await chat_service.generate_chat_response(
        user_message="Calculate EMI on ₹5 lakh loan at 9.5% for 48 months."
    )
    assert chat_resp.explanation_status == "deterministic_fallback"
    assert chat_resp.explanation_source == "deterministic_formatter"
    assert "INR 12,561.57" in chat_resp.reply
    assert "$" not in chat_resp.reply
    assert chat_resp.calculations[0].currency is not None
    assert chat_resp.calculations[0].currency.code == "INR"
    assert chat_resp.inference_request_count == 2


def test_currency_safeguard_allows_non_numeric_educational_mentions_and_blocks_invented_neutral() -> None:
    """Do not falsely reject non-numeric educational references, while blocking invented currency on neutral math."""
    usd_ctx = make_resolved_currency_context("USD")
    edu_check = check_explanation_currency_consistency(
        currency_context=usd_ctx,
        explanation_text=(
            "Your monthly payment is USD 470.05. Note that Finance Copilot does not perform "
            "foreign exchange conversions between USD, EUR, or INR."
        ),
    )
    assert edu_check.is_consistent is True

    neutral_ctx = resolve_currency_from_text("Calculate EMI on 15000 at 8% for 36 months.")
    invented_check = check_explanation_currency_consistency(
        currency_context=neutral_ctx,
        explanation_text="Your monthly payment is $470.05.",
    )
    assert invented_check.is_consistent is False


def test_dispatcher_applies_zero_and_three_decimal_currency_rounding() -> None:
    """Verify JPY (0dp) and KWD (3dp) round deterministically and propagate currency metadata."""
    dispatcher = create_financial_tool_dispatcher()

    jpy_ctx = make_resolved_currency_context("JPY")
    jpy_res = dispatcher.dispatch(
        "calculate_loan_emi",
        {"principal": "100000", "nominal_annual_rate_percent": "6", "duration_months": 36},
        currency_context=jpy_ctx,
    )
    assert jpy_res.status == ToolExecutionStatus.SUCCESS
    assert jpy_res.currency is not None and jpy_res.currency.code == "JPY"
    assert jpy_res.result is not None
    assert "." not in jpy_res.result["monthly_payment"]  # 0-decimal JPY!

    kwd_ctx = make_resolved_currency_context("KWD")
    kwd_res = dispatcher.dispatch(
        "calculate_compound_interest",
        {
            "principal": "100.125",
            "nominal_annual_rate_percent": "4",
            "duration_years": "2",
            "compounding_frequency": "annually",
        },
        currency_context=kwd_ctx,
    )
    assert kwd_res.status == ToolExecutionStatus.SUCCESS
    assert kwd_res.currency is not None and kwd_res.currency.code == "KWD"
    assert kwd_res.result is not None
    assert kwd_res.result["future_value"].endswith("." + kwd_res.result["future_value"].split(".")[1])
    assert len(kwd_res.result["future_value"].split(".")[1]) == 3  # 3-decimal KWD!


# ------------------------------------------------------------------------------
# 4. Milestone 5.1C: Financial Input Validation Boundary Tests
# ------------------------------------------------------------------------------


def test_input_validation_lakh_crore_indian_commas_years_to_months_and_rates() -> None:
    """Verify exact lakh/crore, Indian/Western commas, word-number durations, and rates pass."""
    from app.finance.input_validation import (
        InputVerificationStatus,
        extract_explicit_durations,
        extract_explicit_monetary_values,
        validate_extracted_tool_arguments,
    )

    assert Decimal("12000000") in extract_explicit_monetary_values("Calculate EMI on ₹1.2 crore at 8.5% for five years.")
    assert Decimal("150000") in extract_explicit_monetary_values("Invest ₹1.5 lakh for 3 years.")
    assert Decimal("1250000") in extract_explicit_monetary_values("Loan of ₹12,50,000 at 9% for 48 months.")
    years, months = extract_explicit_durations("Calculate EMI on ₹1.2 crore at 8.5% for five years.")
    assert Decimal("5") in years and Decimal("60") in months

    report_ok = validate_extracted_tool_arguments(
        tool_name="calculate_loan_emi",
        raw_arguments={"principal": "12000000", "nominal_annual_rate_percent": "8.5", "duration_months": 60},
        validated_arguments={"principal": "12000000", "nominal_annual_rate_percent": "8.5", "duration_months": 60},
        current_user_message="Calculate EMI on ₹1.2 crore at 8.5% annual interest for five years.",
    )
    assert report_ok.is_valid_to_execute is True
    assert set(report_ok.verified_explicit_fields) == {
        "principal",
        "nominal_annual_rate_percent",
        "duration_months",
    }
    assert all(r.status == InputVerificationStatus.VERIFIED_EXPLICIT for r in report_ok.field_records)


def test_input_validation_blocks_wrong_principal_rate_duration_and_swapped_roles() -> None:
    """Contradictory LLM-extracted arguments MUST block calculator execution cleanly."""
    dispatcher = create_financial_tool_dispatcher()

    # 1. Wrong crore conversion (12 lakh instead of 1.2 crore)
    wrong_crore = dispatcher.dispatch(
        "calculate_loan_emi",
        {"principal": "1200000", "nominal_annual_rate_percent": "8.5", "duration_months": 60},
        user_message="Calculate EMI on ₹1.2 crore at 8.5% for five years.",
    )
    assert wrong_crore.status == ToolExecutionStatus.ERROR
    assert wrong_crore.error is not None
    assert wrong_crore.error.code == "input_contradiction"
    assert wrong_crore.result is None

    # 2. Decimal-vs-percent rate bug (0.085 instead of 8.5)
    wrong_rate = dispatcher.dispatch(
        "calculate_loan_emi",
        {"principal": "12000000", "nominal_annual_rate_percent": "0.085", "duration_months": 60},
        user_message="Calculate EMI on ₹1.2 crore at 8.5% for five years.",
    )
    assert wrong_rate.status == ToolExecutionStatus.ERROR
    assert wrong_rate.error is not None and wrong_rate.error.code == "input_contradiction"

    # 3. Unconverted years -> months (5 instead of 60 for "five years")
    wrong_duration = dispatcher.dispatch(
        "calculate_loan_emi",
        {"principal": "12000000", "nominal_annual_rate_percent": "8.5", "duration_months": 5},
        user_message="Calculate EMI on ₹1.2 crore at 8.5% for five years.",
    )
    assert wrong_duration.status == ToolExecutionStatus.ERROR
    assert wrong_duration.error is not None and wrong_duration.error.code == "input_contradiction"

    # 4. Swapped initial_investment (5000) and monthly_contribution (200)
    swapped_sip = dispatcher.dispatch(
        "calculate_recurring_investment",
        {
            "initial_investment": "200",
            "monthly_contribution": "5000",
            "nominal_annual_return_rate_percent": "6",
            "months": 60,
        },
        user_message="Start with an initial investment of 5000 and monthly contribution of 200 at 6% for five years.",
    )
    assert swapped_sip.status == ToolExecutionStatus.ERROR
    assert swapped_sip.error is not None and swapped_sip.error.code == "input_contradiction"

    # 5. Swapped existing_savings (5000) and target_amount (25000)
    swapped_goal = dispatcher.dispatch(
        "calculate_savings_goal",
        {
            "target_amount": "5000",
            "existing_savings": "25000",
            "duration_months": 48,
            "nominal_annual_return_rate_percent": "6",
        },
        user_message="Reach a target of 25,000 in 48 months with existing savings of 5,000 at 6%.",
    )
    assert swapped_goal.status == ToolExecutionStatus.ERROR
    assert swapped_goal.error is not None and swapped_goal.error.code == "input_contradiction"

    # 6. Contradicted explicit contribution timing
    wrong_timing = dispatcher.dispatch(
        "calculate_recurring_investment",
        {
            "initial_investment": "5000",
            "monthly_contribution": "200",
            "nominal_annual_return_rate_percent": "6",
            "months": 60,
            "contribution_timing": "end_of_month",
        },
        user_message="Start with an initial investment of 5,000 and contribute 200 at the beginning of each month at 6% for 60 months.",
    )
    assert wrong_timing.status == ToolExecutionStatus.ERROR
    assert wrong_timing.error is not None and wrong_timing.error.code == "input_contradiction"

    # 7. Ambiguous numeric alternatives in user prompt
    ambiguous = dispatcher.dispatch(
        "calculate_loan_emi",
        {"principal": "15000", "nominal_annual_rate_percent": "8", "duration_months": 36},
        user_message="Calculate EMI on USD 15,000 at 8% or 12% for 36 months.",
    )
    assert ambiguous.status == ToolExecutionStatus.ERROR
    assert ambiguous.error is not None and ambiguous.error.code == "ambiguous_input_values"


def test_input_validation_distinguishes_disclosed_defaults_and_enforces_follow_up_overrides() -> None:
    """Confirm optional defaults are classified honestly and follow-up rate changes override Turn 1."""
    dispatcher = create_financial_tool_dispatcher()

    # Optional defaults (existing_savings=0, return=0, timing=end_of_month) cleanly disclosed
    goal_res = dispatcher.dispatch(
        "calculate_savings_goal",
        {"target_amount": "12000", "duration_months": 12},
        user_message="I want to save 12,000 in 12 months.",
    )
    assert goal_res.status == ToolExecutionStatus.SUCCESS
    assert goal_res.input_validation is not None
    assert "target_amount" in goal_res.input_validation.verified_explicit_fields
    assert "duration_months" in goal_res.input_validation.verified_explicit_fields
    assert "existing_savings" in goal_res.input_validation.disclosed_default_fields
    assert "nominal_annual_return_rate_percent" in goal_res.input_validation.disclosed_default_fields
    assert "contribution_timing" in goal_res.input_validation.disclosed_default_fields

    # Multi-turn follow-up: Turn 2 changes rate to 10% -> 10 passes, stale 8 is blocked!
    prior_turns = ["Calculate EMI on a USD 15,000 loan at 8% for 36 months."]
    ok_follow = dispatcher.dispatch(
        "calculate_loan_emi",
        {"principal": "15000", "nominal_annual_rate_percent": "10", "duration_months": 36},
        user_message="What if the interest rate changes to 10%?",
        same_topic_prior_user_texts=prior_turns,
    )
    assert ok_follow.status == ToolExecutionStatus.SUCCESS

    stale_follow = dispatcher.dispatch(
        "calculate_loan_emi",
        {"principal": "15000", "nominal_annual_rate_percent": "8", "duration_months": 36},
        user_message="What if the interest rate changes to 10%?",
        same_topic_prior_user_texts=prior_turns,
    )
    assert stale_follow.status == ToolExecutionStatus.ERROR
    assert stale_follow.error is not None and stale_follow.error.code == "input_contradiction"


@pytest.mark.anyio
async def test_orchestrator_halts_before_round_2_when_llm_extracts_contradictory_arguments() -> None:
    """Orchestrator must NEVER execute misleading math or call Round 2 on contradictory arguments."""
    bad_extraction_provider = _MockCurrencyDriftProvider(
        tool_call=LLMToolCall(
            tool_call_id="call_bad_extract",
            tool_name="calculate_recurring_investment",
            raw_arguments_json=json.dumps(
                {
                    "initial_investment": "200",
                    "monthly_contribution": "5000",
                    "nominal_annual_return_rate_percent": "6",
                    "months": 60,
                }
            ),
        ),
        round_2_reply="Should never be called!",
    )
    orchestrator = FinancialToolOrchestrator(llm_provider=bad_extraction_provider)
    result = await orchestrator.run(
        "Start with an initial investment of USD 5,000 and monthly contribution of USD 200 at 6% for five years."
    )
    assert result.status == OrchestrationStatus.FAILED
    assert result.successful_calculations == []
    assert result.error is not None
    assert result.error.code == "input_contradiction"
    assert bad_extraction_provider.call_count == 1  # Halted after Round 1; zero Round-2 calls!

