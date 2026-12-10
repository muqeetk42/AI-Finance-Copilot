"""Deterministic savings goal calculator (required monthly contribution).

Mathematical Formula:
    Let T   = target_amount,
        P0  = existing_savings,
        n   = duration_months,
        r_m = (nominal_annual_return_rate_percent / 100) / 12.

    Step 1 — Projected future value of existing savings alone:
        If r_m == 0:
            FV_existing = P0
        Else:
            FV_existing = P0 * (1 + r_m)^n

    Step 2 — Check if goal is already achieved (FV_existing >= T):
        required_monthly_contribution = 0.00
        projected_new_contributions = 0.00
        projected_total_contributions = P0
        projected_ending_balance = FV_existing
        estimated_investment_growth = FV_existing - P0

    Step 3 — Otherwise, let Remaining_FV = T - FV_existing > 0:
        If r_m == 0:
            PMT_exact = Remaining_FV / n
        Else:
            G = (1 + r_m)^n
            A = ((G - 1) / r_m)                        if end_of_month
            A = ((G - 1) / r_m) * (1 + r_m)            if beginning_of_month
            PMT_exact = Remaining_FV / A

        projected_new_contributions = PMT_exact * n
        projected_total_contributions = P0 + projected_new_contributions
        projected_ending_balance = T
        estimated_investment_growth = T - projected_total_contributions

Assumptions & Limitations:
    - Uses monthly compounding at nominal_annual_return_rate / 12 (0% by default).
    - `projected_total_contributions` includes existing savings plus new monthly deposits.
    - Contribution totals and growth are computed from exact unrounded `PMT_exact` before
      final 2-decimal rounding; paying the cent-rounded `required_monthly_contribution`
      may shift the actual ending balance by a few cents.
    - Excludes taxes, account fees, inflation, and return volatility.
"""

from decimal import Decimal, localcontext

from app.finance.models import (
    INTERNAL_DECIMAL_PRECISION,
    ContributionTiming,
    SavingsGoalInput,
    SavingsGoalResult,
    compute_effective_annual_rate_percent,
    quantize_money,
)

MONTHS_PER_YEAR: int = 12


def calculate_savings_goal(params: SavingsGoalInput) -> SavingsGoalResult:
    """Compute required monthly savings, total contributions, growth, and ending balance."""
    with localcontext() as decimal_context:
        decimal_context.prec = INTERNAL_DECIMAL_PRECISION

        months_decimal = Decimal(params.duration_months)
        nominal_decimal_rate = params.nominal_annual_return_rate_percent / Decimal("100")
        monthly_rate = nominal_decimal_rate / Decimal(MONTHS_PER_YEAR)

        if monthly_rate == 0:
            growth_factor = Decimal("1")
            existing_fv_exact = params.existing_savings
        else:
            growth_factor = (Decimal("1") + monthly_rate) ** params.duration_months
            existing_fv_exact = params.existing_savings * growth_factor

        remaining_future_gap = params.target_amount - existing_fv_exact

        if remaining_future_gap <= 0:
            # Goal is already met either immediately or via projected compounding of existing savings.
            is_already_achieved = True
            required_monthly_exact = Decimal("0")
            projected_new_contributions_exact = Decimal("0")
            projected_total_contributions_exact = params.existing_savings
            projected_ending_balance_exact = existing_fv_exact
            estimated_growth_exact = existing_fv_exact - params.existing_savings
        else:
            is_already_achieved = False
            if monthly_rate == 0:
                required_monthly_exact = remaining_future_gap / months_decimal
                projected_new_contributions_exact = remaining_future_gap
                projected_total_contributions_exact = (
                    params.existing_savings + projected_new_contributions_exact
                )
                projected_ending_balance_exact = params.target_amount
                estimated_growth_exact = Decimal("0")
            else:
                ordinary_annuity_factor = (growth_factor - Decimal("1")) / monthly_rate
                if params.contribution_timing == ContributionTiming.BEGINNING_OF_MONTH:
                    annuity_factor = ordinary_annuity_factor * (Decimal("1") + monthly_rate)
                else:
                    annuity_factor = ordinary_annuity_factor

                required_monthly_exact = remaining_future_gap / annuity_factor
                projected_new_contributions_exact = (
                    required_monthly_exact * months_decimal
                )
                projected_total_contributions_exact = (
                    params.existing_savings + projected_new_contributions_exact
                )
                projected_ending_balance_exact = (
                    existing_fv_exact + (required_monthly_exact * annuity_factor)
                )
                estimated_growth_exact = (
                    projected_ending_balance_exact - projected_total_contributions_exact
                )

    effective_annual_rate_percent = compute_effective_annual_rate_percent(
        nominal_annual_rate_percent=params.nominal_annual_return_rate_percent,
        periods_per_year=MONTHS_PER_YEAR,
    )

    timing_label = (
        "beginning of each month (annuity due)"
        if params.contribution_timing == ContributionTiming.BEGINNING_OF_MONTH
        else "end of each month (ordinary annuity)"
    )

    assumptions = [
        f"Uses monthly compounding at nominal annual return rate {params.nominal_annual_return_rate_percent}% "
        f"(effective annual rate: {effective_annual_rate_percent}%).",
        f"Monthly contributions occur at the {timing_label}.",
        "`projected_total_contributions` equals `existing_savings` plus `projected_new_contributions`.",
        "Projections use unrounded monthly contribution precision before final 2-decimal rounding; "
        "actual ending balances using cent-rounded deposits may vary by a few cents.",
        "Excludes taxes, fees, inflation, and investment return volatility.",
    ]

    return SavingsGoalResult(
        required_monthly_contribution=quantize_money(required_monthly_exact),
        projected_total_contributions=quantize_money(projected_total_contributions_exact),
        projected_new_contributions=quantize_money(projected_new_contributions_exact),
        estimated_investment_growth=quantize_money(estimated_growth_exact),
        projected_ending_balance=quantize_money(projected_ending_balance_exact),
        is_already_achieved=is_already_achieved,
        target_amount=quantize_money(params.target_amount),
        existing_savings=quantize_money(params.existing_savings),
        duration_months=params.duration_months,
        nominal_annual_return_rate_percent=params.nominal_annual_return_rate_percent,
        effective_annual_rate_percent=effective_annual_rate_percent,
        contribution_timing=params.contribution_timing,
        assumptions=assumptions,
    )
