"""Comprehensive offline unit tests for Finance Copilot's deterministic finance engine.

Verification Strategy:
- Every required reference case is cross-checked using an *independent* mathematical
  method (infinite-precision `fractions.Fraction` arithmetic and explicit period-by-period
  recurrence / amortization balance simulation) rather than trusting closed-form formulas
  or earlier benchmark notes alone.
- Runs 100% offline with zero LLM, Groq, FastAPI, or network dependencies.
"""

import ast
from decimal import Decimal
from fractions import Fraction
from pathlib import Path

from pydantic import ValidationError
import pytest

from app.finance import (
    CompoundInterestInput,
    CompoundingFrequency,
    ContributionTiming,
    EmergencyFundInput,
    LoanEMIInput,
    RecurringInvestmentInput,
    SavingsGoalInput,
    calculate_compound_interest,
    calculate_emergency_fund,
    calculate_loan_emi,
    calculate_recurring_investment,
    calculate_savings_goal,
)


def _fraction_to_rounded_money(exact_fraction: Fraction) -> Decimal:
    """Convert an exact rational Fraction to a 2-decimal Decimal using ROUND_HALF_UP."""
    scaled_cents = exact_fraction * 100
    # Exact rational half-up rounding to integer cents without binary floats.
    quotient, remainder = divmod(scaled_cents.numerator, scaled_cents.denominator)
    if remainder * 2 >= scaled_cents.denominator:
        quotient += 1
    return Decimal(quotient) / Decimal("100")


def _simulate_monthly_sip_exact(
    *,
    initial_investment: Fraction,
    monthly_contribution: Fraction,
    monthly_rate: Fraction,
    months: int,
    beginning_of_month: bool,
) -> Fraction:
    """Independent month-by-month exact rational recurrence for recurring investments."""
    balance = initial_investment
    for _ in range(months):
        if beginning_of_month:
            balance = (balance + monthly_contribution) * (1 + monthly_rate)
        else:
            balance = balance * (1 + monthly_rate) + monthly_contribution
    return balance


def _simulate_loan_remaining_balance_exact(
    *,
    principal: Fraction,
    monthly_rate: Fraction,
    monthly_payment: Fraction,
    months: int,
) -> Fraction:
    """Independent month-by-month exact rational amortization balance simulation."""
    balance = principal
    for _ in range(months):
        balance = balance * (1 + monthly_rate) - monthly_payment
    return balance


# ------------------------------------------------------------------------------
# A. Compound Interest Reference, Frequency, Zero-Rate & Rounding Tests
# ------------------------------------------------------------------------------


def test_compound_interest_reference_1000_at_5_percent_for_3_years() -> None:
    """Cross-check 1,000 at 5% annually for 3 years = 1,157.63 (exact midpoint 1157.625)."""
    # Independent exact rational math: 1000 * (105/100)^3 = 9261/8 = 1157.625.
    independent_fv = Fraction(1000) * (Fraction(105, 100) ** 3)
    assert independent_fv == Fraction(9261, 8)
    expected_fv = _fraction_to_rounded_money(independent_fv)
    assert expected_fv == Decimal("1157.63")

    result = calculate_compound_interest(
        CompoundInterestInput(
            principal="1000",
            nominal_annual_rate_percent="5",
            duration_years="3",
            compounding_frequency=CompoundingFrequency.ANNUALLY,
        )
    )

    assert result.future_value == expected_fv == Decimal("1157.63")
    assert result.initial_principal == Decimal("1000.00")
    assert result.total_interest_earned == Decimal("157.63")
    assert result.effective_annual_rate_percent == Decimal("5.0000")
    assert result.compounding_periods_per_year == 1


def test_compound_interest_reference_2400_at_5_percent_for_4_years() -> None:
    """Cross-check 2,400 at 5% annually for 4 years = 2,917.22 (exact midpoint 2917.215)."""
    # Independent exact rational math: 2400 * (21/20)^4 = 583443/200 = 2917.215.
    independent_fv = Fraction(2400) * (Fraction(21, 20) ** 4)
    assert independent_fv == Fraction(583443, 200)
    expected_fv = _fraction_to_rounded_money(independent_fv)
    assert expected_fv == Decimal("2917.22")

    result = calculate_compound_interest(
        CompoundInterestInput(
            principal=2400,
            nominal_annual_rate_percent=5,
            duration_years=4,
            compounding_frequency=CompoundingFrequency.ANNUALLY,
        )
    )

    assert result.future_value == expected_fv == Decimal("2917.22")
    assert result.initial_principal == Decimal("2400.00")
    assert result.total_interest_earned == Decimal("517.22")
    assert result.effective_annual_rate_percent == Decimal("5.0000")


def test_compound_interest_zero_rate_and_all_compounding_frequencies() -> None:
    """Verify zero interest returns principal unchanged and EAR rises with frequency."""
    zero_result = calculate_compound_interest(
        CompoundInterestInput(
            principal="5000",
            nominal_annual_rate_percent="0",
            duration_years="10",
            compounding_frequency=CompoundingFrequency.MONTHLY,
        )
    )
    assert zero_result.future_value == Decimal("5000.00")
    assert zero_result.total_interest_earned == Decimal("0.00")
    assert zero_result.effective_annual_rate_percent == Decimal("0.0000")

    ordered_frequencies = [
        CompoundingFrequency.ANNUALLY,
        CompoundingFrequency.SEMIANNUALLY,
        CompoundingFrequency.QUARTERLY,
        CompoundingFrequency.MONTHLY,
        CompoundingFrequency.WEEKLY,
        CompoundingFrequency.DAILY,
    ]
    ears: list[Decimal] = []
    future_values: list[Decimal] = []
    for frequency in ordered_frequencies:
        res = calculate_compound_interest(
            CompoundInterestInput(
                principal="10000",
                nominal_annual_rate_percent="6",
                duration_years="5",
                compounding_frequency=frequency,
            )
        )
        ears.append(res.effective_annual_rate_percent)
        future_values.append(res.future_value)

    # Higher compounding frequency strictly increases effective annual rate and FV.
    assert ears == sorted(ears)
    assert len(set(ears)) == len(ordered_frequencies)
    assert future_values == sorted(future_values)
    # 6% nominal monthly -> EAR = (1.005^12 - 1)*100 = 6.1678%
    assert ears[3] == Decimal("6.1678")


def test_compound_interest_fractional_duration_years() -> None:
    """Verify fractional year durations work accurately (e.g., 2.5 years quarterly = 10 periods)."""
    independent_fv = Fraction(10000) * (Fraction(101, 100) ** 10)
    expected_fv = _fraction_to_rounded_money(independent_fv)

    result = calculate_compound_interest(
        CompoundInterestInput(
            principal="10000",
            nominal_annual_rate_percent="4",
            duration_years="2.5",
            compounding_frequency=CompoundingFrequency.QUARTERLY,
        )
    )
    assert result.future_value == expected_fv == Decimal("11046.22")


# ------------------------------------------------------------------------------
# B. Recurring Investment / SIP Tests (Cross-Checked Against Phase 2.2 & Iteration)
# ------------------------------------------------------------------------------


def test_recurring_investment_phase_2_2_benchmark_cross_checked_by_recurrence() -> None:
    """Cross-check 5,000 + 200/month end-of-month at 6% for 60 months against exact loop."""
    exact_loop_fv = _simulate_monthly_sip_exact(
        initial_investment=Fraction(5000),
        monthly_contribution=Fraction(200),
        monthly_rate=Fraction(6, 1200),
        months=60,
        beginning_of_month=False,
    )
    expected_fv = _fraction_to_rounded_money(exact_loop_fv)
    expected_contrib = Decimal("17000.00")
    expected_growth = _fraction_to_rounded_money(exact_loop_fv - Fraction(17000))

    # Independently confirms Phase 2.2 benchmark reference (20,698.26 / 17,000.00 / 3,698.26).
    assert expected_fv == Decimal("20698.26")
    assert expected_growth == Decimal("3698.26")

    result = calculate_recurring_investment(
        RecurringInvestmentInput(
            initial_investment="5000",
            monthly_contribution="200",
            nominal_annual_return_rate_percent="6",
            months=60,
            contribution_timing=ContributionTiming.END_OF_MONTH,
        )
    )

    assert result.future_value == expected_fv == Decimal("20698.26")
    assert result.total_contributed_capital == expected_contrib
    assert result.estimated_investment_growth == expected_growth == Decimal("3698.26")
    assert result.effective_annual_rate_percent == Decimal("6.1678")


def test_recurring_investment_beginning_of_month_and_zero_return() -> None:
    """Cross-check annuity-due (beginning_of_month) against exact recurrence & test 0% return."""
    exact_due_fv = _simulate_monthly_sip_exact(
        initial_investment=Fraction(5000),
        monthly_contribution=Fraction(200),
        monthly_rate=Fraction(6, 1200),
        months=60,
        beginning_of_month=True,
    )
    expected_due_fv = _fraction_to_rounded_money(exact_due_fv)
    expected_due_growth = _fraction_to_rounded_money(exact_due_fv - Fraction(17000))

    due_result = calculate_recurring_investment(
        RecurringInvestmentInput(
            initial_investment="5000",
            monthly_contribution="200",
            nominal_annual_return_rate_percent="6",
            months=60,
            contribution_timing=ContributionTiming.BEGINNING_OF_MONTH,
        )
    )
    assert due_result.future_value == expected_due_fv == Decimal("20768.03")
    assert due_result.estimated_investment_growth == expected_due_growth == Decimal("3768.03")
    assert due_result.future_value > Decimal("20698.26")  # Beginning-of-month earns more

    # Zero-return scenario: FV equals total contributions regardless of timing.
    for timing in (ContributionTiming.END_OF_MONTH, ContributionTiming.BEGINNING_OF_MONTH):
        zero_res = calculate_recurring_investment(
            RecurringInvestmentInput(
                initial_investment="1000",
                monthly_contribution="250",
                nominal_annual_return_rate_percent="0",
                months=24,
                contribution_timing=timing,
            )
        )
        assert zero_res.future_value == Decimal("7000.00")
        assert zero_res.total_contributed_capital == Decimal("7000.00")
        assert zero_res.estimated_investment_growth == Decimal("0.00")


# ------------------------------------------------------------------------------
# C. Loan EMI Tests (Cross-Checked Against Phase 2.2 & Amortization Simulation)
# ------------------------------------------------------------------------------


def test_loan_emi_phase_2_2_benchmark_cross_checked_by_amortization_simulation() -> None:
    """Cross-check 15,000 at 8% for 36 months via exact rational balance amortization."""
    principal_frac = Fraction(15000)
    monthly_rate_frac = Fraction(8, 1200)  # Exact 1/150 per month
    n_months = 36
    growth_frac = (1 + monthly_rate_frac) ** n_months
    exact_payment_frac = principal_frac * monthly_rate_frac * growth_frac / (growth_frac - 1)

    # Independent proof: simulating 36 monthly amortization steps hits remaining balance == 0 EXACTLY.
    final_balance = _simulate_loan_remaining_balance_exact(
        principal=principal_frac,
        monthly_rate=monthly_rate_frac,
        monthly_payment=exact_payment_frac,
        months=n_months,
    )
    assert final_balance == Fraction(0)

    expected_emi = _fraction_to_rounded_money(exact_payment_frac)
    expected_theoretical_total = _fraction_to_rounded_money(exact_payment_frac * n_months)
    expected_theoretical_interest = _fraction_to_rounded_money(
        exact_payment_frac * n_months - principal_frac
    )

    result = calculate_loan_emi(
        LoanEMIInput(
            principal="15000",
            nominal_annual_rate_percent="8",
            duration_months=36,
        )
    )

    assert result.monthly_payment == expected_emi == Decimal("470.05")
    assert result.total_repayment == expected_theoretical_total == Decimal("16921.64")
    assert result.total_interest == expected_theoretical_interest == Decimal("1921.64")
    # Distinct rounded-installment schedule total: 470.05 * 36 = 16,921.80.
    assert result.rounded_installment_total_repayment == Decimal("16921.80")
    assert result.rounded_installment_total_interest == Decimal("1921.80")
    assert result.effective_annual_rate_percent == Decimal("8.3000")


def test_loan_emi_zero_interest_exact_and_non_divisible_rounding_boundary() -> None:
    """Verify zero-interest loans for exact division and non-divisible cent rounding."""
    exact_zero = calculate_loan_emi(
        LoanEMIInput(
            principal="12000",
            nominal_annual_rate_percent="0",
            duration_months=12,
        )
    )
    assert exact_zero.monthly_payment == Decimal("1000.00")
    assert exact_zero.total_repayment == Decimal("12000.00")
    assert exact_zero.total_interest == Decimal("0.00")
    assert exact_zero.rounded_installment_total_repayment == Decimal("12000.00")
    assert exact_zero.rounded_installment_total_interest == Decimal("0.00")

    # Non-divisible 0% loan: 1,000 / 3 = 333.333... -> rounded payment 333.33,
    # equal rounded sum 999.99 vs theoretical 1,000.00, interest remains 0.00.
    non_divisible_zero = calculate_loan_emi(
        LoanEMIInput(
            principal="1000",
            nominal_annual_rate_percent="0",
            duration_months=3,
        )
    )
    assert non_divisible_zero.monthly_payment == Decimal("333.33")
    assert non_divisible_zero.total_repayment == Decimal("1000.00")
    assert non_divisible_zero.total_interest == Decimal("0.00")
    assert non_divisible_zero.rounded_installment_total_repayment == Decimal("999.99")
    assert non_divisible_zero.rounded_installment_total_interest == Decimal("0.00")


# ------------------------------------------------------------------------------
# D. Emergency Fund Tests (Phase 2.4 Reference, Already-Funded & Zero Contribution)
# ------------------------------------------------------------------------------


def test_emergency_fund_reference_targets_and_timeline() -> None:
    """Verify 2,500 x 6 = 15,000 and revised 3,000 x 6 = 18,000 plus funding timeline."""
    base_result = calculate_emergency_fund(
        EmergencyFundInput(
            essential_monthly_expenses="2500",
            target_months="6",
        )
    )
    assert base_result.target_emergency_fund == Decimal("15000.00")
    assert base_result.remaining_funding_gap == Decimal("15000.00")
    assert base_result.is_target_met is False
    assert base_result.estimated_months_required is None
    assert base_result.full_months_required is None

    revised_result = calculate_emergency_fund(
        EmergencyFundInput(
            essential_monthly_expenses="3000",
            target_months="6",
        )
    )
    assert revised_result.target_emergency_fund == Decimal("18000.00")
    assert revised_result.remaining_funding_gap == Decimal("18000.00")

    # Cross-check Phase 2.2 PF-02 case: 2,800 x 6 = 16,800; existing 4,200; gap 12,600; 700/mo -> 18 mo.
    funded_progress = calculate_emergency_fund(
        EmergencyFundInput(
            essential_monthly_expenses="2800",
            target_months="6",
            existing_savings="4200",
            monthly_savings_contribution="700",
        )
    )
    assert funded_progress.target_emergency_fund == Decimal("16800.00")
    assert funded_progress.remaining_funding_gap == Decimal("12600.00")
    assert funded_progress.estimated_months_required == Decimal("18.00")
    assert funded_progress.full_months_required == 18


def test_emergency_fund_already_funded_and_zero_monthly_contribution() -> None:
    """Verify already-funded targets return 0 gap/0 months and 0/month avoids division by zero."""
    overfunded = calculate_emergency_fund(
        EmergencyFundInput(
            essential_monthly_expenses="2500",
            target_months="6",
            existing_savings="17500",
            monthly_savings_contribution="0",
        )
    )
    assert overfunded.target_emergency_fund == Decimal("15000.00")
    assert overfunded.remaining_funding_gap == Decimal("0.00")
    assert overfunded.surplus_amount == Decimal("2500.00")
    assert overfunded.is_target_met is True
    assert overfunded.estimated_months_required == Decimal("0.00")
    assert overfunded.full_months_required == 0

    zero_contribution = calculate_emergency_fund(
        EmergencyFundInput(
            essential_monthly_expenses="2500",
            target_months="6",
            existing_savings="5000",
            monthly_savings_contribution="0",
        )
    )
    assert zero_contribution.remaining_funding_gap == Decimal("10000.00")
    assert zero_contribution.is_target_met is False
    assert zero_contribution.estimated_months_required is None
    assert zero_contribution.full_months_required is None


# ------------------------------------------------------------------------------
# E. Savings Goal Tests (Zero Return, Positive Return Inverse Check, Already Met)
# ------------------------------------------------------------------------------


def test_savings_goal_reference_12000_in_12_months_zero_interest() -> None:
    """Verify 12,000 target in 12 months with 0 existing and 0% return = 1,000/month."""
    result = calculate_savings_goal(
        SavingsGoalInput(
            target_amount="12000",
            existing_savings="0",
            duration_months=12,
            nominal_annual_return_rate_percent="0",
        )
    )
    assert result.required_monthly_contribution == Decimal("1000.00")
    assert result.projected_new_contributions == Decimal("12000.00")
    assert result.projected_total_contributions == Decimal("12000.00")
    assert result.estimated_investment_growth == Decimal("0.00")
    assert result.projected_ending_balance == Decimal("12000.00")
    assert result.is_already_achieved is False


def test_savings_goal_positive_return_inverse_consistency_both_timings() -> None:
    """Bidirectional proof: feeding actionable PMT back into recurring_investment matches projected balance to the cent."""
    for timing in (ContributionTiming.END_OF_MONTH, ContributionTiming.BEGINNING_OF_MONTH):
        goal_result = calculate_savings_goal(
            SavingsGoalInput(
                target_amount="25000",
                existing_savings="5000",
                duration_months=48,
                nominal_annual_return_rate_percent="6",
                contribution_timing=timing,
            )
        )
        assert goal_result.is_already_achieved is False
        # Actionable deposit rounded upward ensures the goal never falls short.
        assert goal_result.projected_ending_balance >= Decimal("25000.00")
        assert goal_result.required_monthly_contribution >= goal_result.theoretical_monthly_contribution
        assert goal_result.estimated_investment_growth > Decimal("0.00")

        # Forward-verify using the independent SIP calculator: exact cent-for-cent match!
        forward_check = calculate_recurring_investment(
            RecurringInvestmentInput(
                initial_investment="5000",
                monthly_contribution=goal_result.required_monthly_contribution,
                nominal_annual_return_rate_percent="6",
                months=48,
                contribution_timing=timing,
            )
        )
        assert forward_check.future_value == goal_result.projected_ending_balance
        assert forward_check.total_contributed_capital == goal_result.projected_total_contributions
        assert forward_check.estimated_investment_growth == goal_result.estimated_investment_growth

    # Verify beginning-of-month requires strictly smaller monthly deposit than end-of-month.
    end_res = calculate_savings_goal(
        SavingsGoalInput(
            target_amount="25000",
            existing_savings="5000",
            duration_months=48,
            nominal_annual_return_rate_percent="6",
            contribution_timing=ContributionTiming.END_OF_MONTH,
        )
    )
    begin_res = calculate_savings_goal(
        SavingsGoalInput(
            target_amount="25000",
            existing_savings="5000",
            duration_months=48,
            nominal_annual_return_rate_percent="6",
            contribution_timing=ContributionTiming.BEGINNING_OF_MONTH,
        )
    )
    assert begin_res.required_monthly_contribution < end_res.required_monthly_contribution


def test_savings_goal_actionable_upward_rounding_prevents_shortfall() -> None:
    """Verify upward rounding distinguishes theoretical vs actionable deposits and prevents shortfalls."""
    # Case 1 (0% return): 10,000 / 12 = 833.3333... -> theoretical 833.33 (falls short: 9,999.96),
    # actionable 833.34 -> projected balance 10,000.08 >= 10,000.00.
    zero_rate_goal = calculate_savings_goal(
        SavingsGoalInput(
            target_amount="10000",
            existing_savings="0",
            duration_months=12,
            nominal_annual_return_rate_percent="0",
        )
    )
    assert zero_rate_goal.theoretical_monthly_contribution == Decimal("833.33")
    assert zero_rate_goal.required_monthly_contribution == Decimal("833.34")
    assert zero_rate_goal.projected_new_contributions == Decimal("10000.08")
    assert zero_rate_goal.projected_ending_balance == Decimal("10000.08")
    assert zero_rate_goal.projected_ending_balance >= Decimal("10000.00")

    # Case 2 (6% return): 25,000 with 5,000 existing over 48 months -> theoretical 344.70
    # (would end at 24,999.97, short by 0.03); actionable 344.71 -> ends at 25,000.51.
    positive_rate_goal = calculate_savings_goal(
        SavingsGoalInput(
            target_amount="25000",
            existing_savings="5000",
            duration_months=48,
            nominal_annual_return_rate_percent="6",
            contribution_timing=ContributionTiming.END_OF_MONTH,
        )
    )
    assert positive_rate_goal.theoretical_monthly_contribution == Decimal("344.70")
    assert positive_rate_goal.required_monthly_contribution == Decimal("344.71")
    assert positive_rate_goal.projected_ending_balance == Decimal("25000.51")
    assert positive_rate_goal.projected_ending_balance >= Decimal("25000.00")


def test_compound_interest_fractional_non_integer_compounding_period() -> None:
    """Verify fractional compounding period (m*t = 1.5) uses exact exponential formula (1+r)^1.5."""
    # 1000 * (1.04)^1.5 = 1000 * 1.0605960588... = 1060.60
    result = calculate_compound_interest(
        CompoundInterestInput(
            principal="1000",
            nominal_annual_rate_percent="4",
            duration_years="1.5",
            compounding_frequency=CompoundingFrequency.ANNUALLY,
        )
    )
    assert result.future_value == Decimal("1060.60")
    assert result.total_interest_earned == Decimal("60.60")
    assert any("fractional compounding periods" in note for note in result.assumptions)


def test_savings_goal_already_achieved_directly_and_via_compounding() -> None:
    """Verify goals met immediately or via existing-savings growth require 0/month."""
    already_met_now = calculate_savings_goal(
        SavingsGoalInput(
            target_amount="10000",
            existing_savings="12000",
            duration_months=12,
            nominal_annual_return_rate_percent="0",
        )
    )
    assert already_met_now.is_already_achieved is True
    assert already_met_now.required_monthly_contribution == Decimal("0.00")
    assert already_met_now.projected_ending_balance == Decimal("12000.00")

    # 10,000 compounding at 12% monthly for 12 months grows to ~11,268.25 > 11,000 target.
    met_via_growth = calculate_savings_goal(
        SavingsGoalInput(
            target_amount="11000",
            existing_savings="10000",
            duration_months=12,
            nominal_annual_return_rate_percent="12",
        )
    )
    assert met_via_growth.is_already_achieved is True
    assert met_via_growth.required_monthly_contribution == Decimal("0.00")
    assert met_via_growth.projected_total_contributions == Decimal("10000.00")
    assert met_via_growth.projected_ending_balance == Decimal("11268.25")
    assert met_via_growth.estimated_investment_growth == Decimal("1268.25")


# ------------------------------------------------------------------------------
# F. Strict Validation, Bounds, Rounding, Currency-Agnosticism & Isolation Tests
# ------------------------------------------------------------------------------


def test_binary_floats_booleans_and_non_finite_values_are_rejected() -> None:
    """Verify binary floats, bools, NaN, and Infinity are rejected instead of coerced."""
    for bad_value in (0.1, 1000.5, True, False, Decimal("NaN"), Decimal("Infinity"), Decimal("-Infinity"), "NaN", "inf", ""):
        with pytest.raises(ValidationError):
            CompoundInterestInput(
                principal=bad_value,  # type: ignore[arg-type]
                nominal_annual_rate_percent="5",
                duration_years="3",
                compounding_frequency=CompoundingFrequency.ANNUALLY,
            )

    with pytest.raises(ValidationError):
        LoanEMIInput(
            principal="15000",
            nominal_annual_rate_percent=8.0,  # type: ignore[arg-type]
            duration_months=36,
        )

    with pytest.raises(ValidationError):
        LoanEMIInput(
            principal="15000",
            nominal_annual_rate_percent="8",
            duration_months=36.5,  # type: ignore[arg-type]
        )


def test_negative_zero_unsupported_missing_extra_and_overflow_inputs_rejected() -> None:
    """Verify all invalid ranges, enums, missing required fields, extras, and overflows raise ValidationError."""
    # Negative principal & negative rate
    with pytest.raises(ValidationError):
        CompoundInterestInput(
            principal="-100",
            nominal_annual_rate_percent="5",
            duration_years="3",
            compounding_frequency=CompoundingFrequency.ANNUALLY,
        )
    with pytest.raises(ValidationError):
        CompoundInterestInput(
            principal="1000",
            nominal_annual_rate_percent="-1",
            duration_years="3",
            compounding_frequency=CompoundingFrequency.ANNUALLY,
        )

    # Zero duration & unsupported compounding frequency
    with pytest.raises(ValidationError):
        CompoundInterestInput(
            principal="1000",
            nominal_annual_rate_percent="5",
            duration_years="0",
            compounding_frequency=CompoundingFrequency.ANNUALLY,
        )
    with pytest.raises(ValidationError):
        CompoundInterestInput(
            principal="1000",
            nominal_annual_rate_percent="5",
            duration_years="3",
            compounding_frequency="hourly",  # type: ignore[arg-type]
        )

    # Invalid contribution timing & missing required fields & unknown extra fields
    with pytest.raises(ValidationError):
        RecurringInvestmentInput(
            initial_investment="1000",
            monthly_contribution="100",
            nominal_annual_return_rate_percent="5",
            months=12,
            contribution_timing="mid_month",  # type: ignore[arg-type]
        )
    with pytest.raises(ValidationError):
        LoanEMIInput(principal="15000", duration_months=36)  # type: ignore[call-arg]
    with pytest.raises(ValidationError):
        LoanEMIInput(
            principal="15000",
            nominal_annual_rate_percent="8",
            duration_months=36,
            currency="USD",  # type: ignore[call-arg]
        )

    # Zero loan principal, zero emergency expenses, zero savings target, and overflow bounds
    with pytest.raises(ValidationError):
        LoanEMIInput(principal="0", nominal_annual_rate_percent="5", duration_months=12)
    with pytest.raises(ValidationError):
        EmergencyFundInput(essential_monthly_expenses="0", target_months="6")
    with pytest.raises(ValidationError):
        SavingsGoalInput(target_amount="0", duration_months=12)
    with pytest.raises(ValidationError):
        CompoundInterestInput(
            principal="1000000000001",  # Exceeds 1 trillion cap
            nominal_annual_rate_percent="5",
            duration_years="3",
            compounding_frequency=CompoundingFrequency.ANNUALLY,
        )
    with pytest.raises(ValidationError):
        CompoundInterestInput(
            principal="1000",
            nominal_annual_rate_percent="101",  # Exceeds 100% cap
            duration_years="3",
            compounding_frequency=CompoundingFrequency.ANNUALLY,
        )
    with pytest.raises(ValidationError):
        LoanEMIInput(
            principal="1000",
            nominal_annual_rate_percent="5",
            duration_months=1201,  # Exceeds 1,200-month cap
        )


def test_outputs_are_currency_agnostic_and_module_is_llm_independent() -> None:
    """Confirm no hardcoded currency symbols appear and finance package has zero LLM/API imports."""
    results = [
        calculate_compound_interest(
            CompoundInterestInput(
                principal="1000",
                nominal_annual_rate_percent="5",
                duration_years="3",
                compounding_frequency=CompoundingFrequency.ANNUALLY,
            )
        ),
        calculate_recurring_investment(
            RecurringInvestmentInput(
                initial_investment="5000",
                monthly_contribution="200",
                nominal_annual_return_rate_percent="6",
                months=60,
            )
        ),
        calculate_loan_emi(
            LoanEMIInput(principal="15000", nominal_annual_rate_percent="8", duration_months=36)
        ),
        calculate_emergency_fund(
            EmergencyFundInput(essential_monthly_expenses="2500", target_months="6")
        ),
        calculate_savings_goal(
            SavingsGoalInput(target_amount="12000", duration_months=12)
        ),
    ]

    forbidden_currency_markers = ("$", "USD", "EUR", "GBP", "INR", "€", "£", "₹")
    for result in results:
        serialized = result.model_dump_json()
        for symbol in forbidden_currency_markers:
            assert symbol not in serialized

    # Verify strict architectural isolation of `backend/app/finance/` via AST import inspection.
    finance_dir = Path(__file__).resolve().parents[1] / "app" / "finance"
    forbidden_import_prefixes = ("groq", "fastapi", "httpx", "app.llm", "app.api", "app.services")
    for py_file in finance_dir.glob("*.py"):
        parsed_tree = ast.parse(py_file.read_text(encoding="utf-8"))
        for node in ast.walk(parsed_tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert not alias.name.startswith(forbidden_import_prefixes)
            elif isinstance(node, ast.ImportFrom) and node.module:
                assert not node.module.startswith(forbidden_import_prefixes)


def test_rounding_boundary_enforces_round_half_up_not_bankers_rounding() -> None:
    """Confirm exact `.xx5` midpoints round UP regardless of whether the prior digit is even or odd."""
    # Even prior digit (`2`): 1000 * 1.05^3 = 1157.625 -> 1157.63 under ROUND_HALF_UP (1157.62 under HALF_EVEN).
    even_midpoint = calculate_compound_interest(
        CompoundInterestInput(
            principal="1000",
            nominal_annual_rate_percent="5",
            duration_years="3",
            compounding_frequency=CompoundingFrequency.ANNUALLY,
        )
    )
    assert even_midpoint.future_value == Decimal("1157.63")

    # Odd prior digit (`1`): 2400 * 1.05^4 = 2917.215 -> 2917.22 under ROUND_HALF_UP.
    odd_midpoint = calculate_compound_interest(
        CompoundInterestInput(
            principal="2400",
            nominal_annual_rate_percent="5",
            duration_years="4",
            compounding_frequency=CompoundingFrequency.ANNUALLY,
        )
    )
    assert odd_midpoint.future_value == Decimal("2917.22")

    # Fractional emergency fund months ceiling check: 10,000 / 700 = 14.2857... -> 14.29 est, 15 full months.
    non_exact_months = calculate_emergency_fund(
        EmergencyFundInput(
            essential_monthly_expenses="2500",
            target_months="4",
            existing_savings="0",
            monthly_savings_contribution="700",
        )
    )
    assert non_exact_months.estimated_months_required == Decimal("14.29")
    assert non_exact_months.full_months_required == 15


# ------------------------------------------------------------------------------
# G. Phase 5.1A: Decimal Safety (FC-002) & Monetary Precision/Serialization (FC-015)
# ------------------------------------------------------------------------------


def test_fc002_all_four_reported_decimal_overflows_raise_controlled_domain_errors() -> None:
    """Verify none of the four reported extreme-input scenarios crash with raw decimal.InvalidOperation."""
    from app.finance import FinancialNumericalBoundsError
    from app.tools import ToolExecutionStatus, create_financial_tool_dispatcher

    dispatcher = create_financial_tool_dispatcher()

    # 1. Max compound interest principal, 100% rate, 100 years, daily compounding (~2.69e55 > 1e24)
    with pytest.raises(FinancialNumericalBoundsError):
        calculate_compound_interest(
            CompoundInterestInput(
                principal="1000000000000",
                nominal_annual_rate_percent="100",
                duration_years="100",
                compounding_frequency=CompoundingFrequency.DAILY,
            )
        )
    ci_disp = dispatcher.dispatch(
        "calculate_compound_interest",
        {
            "principal": "1000000000000",
            "nominal_annual_rate_percent": "100",
            "duration_years": "100",
            "compounding_frequency": "daily",
        },
    )
    assert ci_disp.status == ToolExecutionStatus.ERROR
    assert ci_disp.error is not None
    assert ci_disp.error.code == "numerical_bounds_exceeded"

    # 2. Max recurring investment principal, monthly contribution, 100% rate, 1200 months (~5.1e53 > 1e24)
    with pytest.raises(FinancialNumericalBoundsError):
        calculate_recurring_investment(
            RecurringInvestmentInput(
                initial_investment="1000000000000",
                monthly_contribution="1000000000000",
                nominal_annual_return_rate_percent="100",
                months=1200,
            )
        )

    # 3a. Emergency fund with extreme tiny contribution (1e-40) -> rejected cleanly at validation
    with pytest.raises(ValidationError):
        EmergencyFundInput(
            essential_monthly_expenses="1000000000000",
            target_months="120",
            existing_savings="0",
            monthly_savings_contribution="1e-40",
        )

    # 3b. Emergency fund with valid 0.01 contribution on max target (1.2e16 months > 120,000 bound)
    with pytest.raises(FinancialNumericalBoundsError):
        calculate_emergency_fund(
            EmergencyFundInput(
                essential_monthly_expenses="1000000000000",
                target_months="120",
                existing_savings="0",
                monthly_savings_contribution="0.01",
            )
        )

    # 4a. Savings goal with max existing savings, 100% rate, 1200 months (~5.1e53 > 1e24)
    with pytest.raises(FinancialNumericalBoundsError):
        calculate_savings_goal(
            SavingsGoalInput(
                target_amount="1000000000000",
                existing_savings="1000000000000",
                duration_months=1200,
                nominal_annual_return_rate_percent="100",
            )
        )

    # 4b. Savings goal with 0 existing, max target, 100% rate, 1200 months (actionable 0.01 * annuity > 1e24)
    with pytest.raises(FinancialNumericalBoundsError):
        calculate_savings_goal(
            SavingsGoalInput(
                target_amount="1000000000000",
                existing_savings="0",
                duration_months=1200,
                nominal_annual_return_rate_percent="100",
            )
        )


def test_fc002_maximum_accepted_bounds_and_near_zero_rates_succeed_accurately() -> None:
    """Verify valid extreme bounds and near-zero rates return exact bounded fixed-point results."""
    # Loan EMI at maximum principal (1T), 100% rate, 1200 months stays well under 1e24 (~1e14 total)
    max_loan = calculate_loan_emi(
        LoanEMIInput(
            principal="1000000000000",
            nominal_annual_rate_percent="100",
            duration_months=1200,
        )
    )
    assert max_loan.monthly_payment == Decimal("83333333333.33")
    assert max_loan.total_repayment > Decimal("99999999999999.00")

    # Max principal compound interest at 10% daily for 100 years (~2.2e16 << 1e24) succeeds cleanly
    max_ci = calculate_compound_interest(
        CompoundInterestInput(
            principal="1000000000000",
            nominal_annual_rate_percent="10",
            duration_years="100",
            compounding_frequency=CompoundingFrequency.DAILY,
        )
    )
    assert max_ci.future_value > Decimal("20000000000000000.00")

    # Max SIP at 0% return (1T + 1200 * 1T = 1.201e15) succeeds cleanly
    max_sip_zero = calculate_recurring_investment(
        RecurringInvestmentInput(
            initial_investment="1000000000000",
            monthly_contribution="1000000000000",
            nominal_annual_return_rate_percent="0",
            months=1200,
        )
    )
    assert max_sip_zero.future_value == Decimal("1201000000000000.00")

    # Tiny valid contribution (0.01/mo) within 120,000-month bound succeeds cleanly
    tiny_ef = calculate_emergency_fund(
        EmergencyFundInput(
            essential_monthly_expenses="100",
            target_months="6",
            existing_savings="0",
            monthly_savings_contribution="0.01",
        )
    )
    assert tiny_ef.estimated_months_required == Decimal("60000.00")
    assert tiny_ef.full_months_required == 60000

    # Near-zero annual rates (0.0001% and 0.000001%) compute cleanly without cancellation or ZeroDivisionError
    near_zero_loan = calculate_loan_emi(
        LoanEMIInput(principal="12000", nominal_annual_rate_percent="0.0001", duration_months=12)
    )
    assert near_zero_loan.monthly_payment == Decimal("1000.00")
    assert near_zero_loan.total_interest >= Decimal("0.00")

    near_zero_sip = calculate_recurring_investment(
        RecurringInvestmentInput(
            initial_investment="1000",
            monthly_contribution="100",
            nominal_annual_return_rate_percent="0.000001",
            months=12,
        )
    )
    assert near_zero_sip.future_value == Decimal("2200.00")


def test_fc015_sub_minor_unit_precision_rejected_and_fixed_point_serialization_eliminates_sci_notation() -> None:
    """Verify sub-minor-unit paradoxes are blocked and 1E+3 never leaks as scientific notation."""
    from app.finance import FinancialPrecisionError, format_decimal_fixed
    from app.tools import ToolExecutionStatus, create_financial_tool_dispatcher
    from app.tools.formatter import format_exact_decimal_string, format_tool_execution_result

    # 1. Reported EF paradox (100.004 at default 2dp) is explicitly rejected instead of silently displaying 100.00 -> 600.02
    with pytest.raises(FinancialPrecisionError, match="2 decimal places"):
        calculate_emergency_fund(
            EmergencyFundInput(
                essential_monthly_expenses="100.004",
                target_months="6",
                existing_savings="0",
            )
        )

    # 2. Reported SG paradox (1000.004 vs 1000 at default 2dp) is explicitly rejected
    with pytest.raises(FinancialPrecisionError, match="2 decimal places"):
        calculate_savings_goal(
            SavingsGoalInput(
                target_amount="1000.004",
                existing_savings="1000",
                duration_months=12,
            )
        )

    # 3. Trailing zeros representing exact 2dp values (100.000) are valid and normalized cleanly
    exact_trailing = calculate_emergency_fund(
        EmergencyFundInput(essential_monthly_expenses="100.000", target_months="6")
    )
    assert exact_trailing.essential_monthly_expenses == Decimal("100.00")
    assert exact_trailing.target_emergency_fund == Decimal("600.00")

    # 4. Multi-precision currency minor units: 0dp (JPY/KRW) and 3dp (KWD/BHD)
    with pytest.raises(FinancialPrecisionError, match="0 decimal places"):
        calculate_loan_emi(
            LoanEMIInput(principal="100000.5", nominal_annual_rate_percent="5", duration_months=12),
            minor_unit_decimals=0,
            currency_code="JPY",
        )
    jpy_goal = calculate_savings_goal(
        SavingsGoalInput(target_amount="10000", existing_savings="0", duration_months=12),
        minor_unit_decimals=0,
        currency_code="JPY",
    )
    assert format_decimal_fixed(jpy_goal.required_monthly_contribution) == "834"
    assert format_decimal_fixed(jpy_goal.projected_ending_balance) == "10008"

    kwd_ci = calculate_compound_interest(
        CompoundInterestInput(
            principal="10.125",
            nominal_annual_rate_percent="5",
            duration_years="1",
            compounding_frequency=CompoundingFrequency.ANNUALLY,
        ),
        minor_unit_decimals=3,
        currency_code="KWD",
    )
    assert format_decimal_fixed(kwd_ci.initial_principal) == "10.125"
    assert format_decimal_fixed(kwd_ci.future_value) == "10.631"

    # 5. Extreme exponent / >3dp monetary precision rejected at model boundary
    for bad_money in ("1e-40", "1e500", "10.1234"):
        with pytest.raises(ValidationError):
            CompoundInterestInput(
                principal=bad_money,
                nominal_annual_rate_percent="5",
                duration_years="1",
                compounding_frequency=CompoundingFrequency.ANNUALLY,
            )

    # 6. Scientific notation (`1E+3`) is normalized to fixed-point (`1000` / `1000.00`) everywhere
    dispatcher = create_financial_tool_dispatcher()
    sci_res = dispatcher.dispatch(
        "calculate_compound_interest",
        {
            "principal": "1E+3",
            "nominal_annual_rate_percent": "5",
            "duration_years": "1E+0",
            "compounding_frequency": "annually",
        },
    )
    assert sci_res.status == ToolExecutionStatus.SUCCESS
    assert sci_res.validated_inputs is not None
    assert sci_res.validated_inputs["principal"] == "1000"
    assert sci_res.validated_inputs["duration_years"] == "1"
    assert "E+" not in str(sci_res.model_dump())
    assert format_exact_decimal_string("1E+3") == "1,000"
    formatted_summary = format_tool_execution_result(sci_res)
    assert "1E+3" not in formatted_summary
    assert "1,000.00" in formatted_summary
