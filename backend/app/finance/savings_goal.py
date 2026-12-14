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
        theoretical_monthly_contribution = 0.00
        required_monthly_contribution    = 0.00
        projected_new_contributions      = 0.00
        projected_total_contributions    = P0
        projected_ending_balance         = FV_existing
        estimated_investment_growth      = FV_existing - P0

    Step 3 — Otherwise, let Remaining_FV = T - FV_existing > 0:
        If r_m == 0:
            PMT_exact = Remaining_FV / n
            A = n
        Else:
            G = (1 + r_m)^n
            A = ((G - 1) / r_m)                        if end_of_month
            A = ((G - 1) / r_m) * (1 + r_m)            if beginning_of_month
            PMT_exact = Remaining_FV / A

        - `theoretical_monthly_contribution` = ROUND_HALF_UP(PMT_exact, 0.01)
        - `required_monthly_contribution`    = actionable minimum 2-decimal deposit
          (rounded upward via ROUND_CEILING when rounding down would leave
          FV_existing + PMT * A < T, guaranteeing the goal never falls short).
        - All projected balances, total contributions, and growth figures are
          computed directly from `required_monthly_contribution` so displayed
          outputs remain 100% mutually consistent.

Assumptions & Limitations:
    - Uses monthly compounding at nominal_annual_return_rate / 12 (0% by default).
    - Uniform 2-decimal monetary precision (0.01) is assumed across currencies.
    - Excludes taxes, fees, inflation, and investment return volatility; projected
      investment growth is illustrative and never guaranteed.
"""

from decimal import Decimal, InvalidOperation, Overflow, ROUND_CEILING, ROUND_FLOOR, localcontext

from app.finance.models import (
    DEFAULT_MONETARY_DECIMALS,
    INTERNAL_DECIMAL_PRECISION,
    ContributionTiming,
    FinancialNumericalBoundsError,
    SavingsGoalInput,
    SavingsGoalResult,
    compute_effective_annual_rate_percent,
    format_decimal_fixed,
    get_rounding_convention_description,
    monetary_quantum_for_decimals,
    quantize_money,
    validate_monetary_input_precision,
)

MONTHS_PER_YEAR: int = 12


def calculate_savings_goal(
    params: SavingsGoalInput,
    *,
    minor_unit_decimals: int = DEFAULT_MONETARY_DECIMALS,
    currency_code: str | None = None,
) -> SavingsGoalResult:
    """Compute actionable & theoretical monthly savings and consistent projected totals."""
    validate_monetary_input_precision(
        params.target_amount,
        field_name="target_amount",
        minor_unit_decimals=minor_unit_decimals,
        currency_code=currency_code,
    )
    validate_monetary_input_precision(
        params.existing_savings,
        field_name="existing_savings",
        minor_unit_decimals=minor_unit_decimals,
        currency_code=currency_code,
    )

    quantum = monetary_quantum_for_decimals(minor_unit_decimals)
    zero_money = quantize_money(Decimal("0"), minor_unit_decimals=minor_unit_decimals)

    try:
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
                # Goal is already met immediately or through projected compounding of existing savings.
                is_already_achieved = True
                theoretical_monthly = zero_money
                actionable_monthly = zero_money
                projected_new_contributions_exact = Decimal("0")
                projected_total_contributions_exact = params.existing_savings
                projected_ending_balance_exact = existing_fv_exact
                estimated_growth_exact = existing_fv_exact - params.existing_savings
            else:
                is_already_achieved = False

                if monthly_rate == 0:
                    annuity_factor = months_decimal
                else:
                    ordinary_annuity_factor = (growth_factor - Decimal("1")) / monthly_rate
                    if params.contribution_timing == ContributionTiming.BEGINNING_OF_MONTH:
                        annuity_factor = ordinary_annuity_factor * (Decimal("1") + monthly_rate)
                    else:
                        annuity_factor = ordinary_annuity_factor

                # Solve exact unrounded periodic contribution.
                required_monthly_exact = remaining_future_gap / annuity_factor
                theoretical_monthly = quantize_money(
                    required_monthly_exact, minor_unit_decimals=minor_unit_decimals
                )

                # Determine the actionable minimum minor-unit deposit so the user never falls short:
                # Check floor first (preserving exact solutions like 1000.00 despite 64th-digit dust);
                # otherwise round upward to the next minor unit.
                pmt_floor = required_monthly_exact.quantize(quantum, rounding=ROUND_FLOOR)
                pmt_ceil = required_monthly_exact.quantize(quantum, rounding=ROUND_CEILING)

                ending_balance_at_floor = existing_fv_exact + (pmt_floor * annuity_factor)
                if (
                    quantize_money(
                        ending_balance_at_floor, minor_unit_decimals=minor_unit_decimals
                    )
                    >= quantize_money(
                        params.target_amount, minor_unit_decimals=minor_unit_decimals
                    )
                    and ending_balance_at_floor >= params.target_amount
                ):
                    actionable_monthly = zero_money if pmt_floor == 0 else pmt_floor
                else:
                    actionable_monthly = zero_money if pmt_ceil == 0 else pmt_ceil

                # Compute all projected balances directly from `actionable_monthly` so the
                # displayed contribution, total deposits, growth, and ending balance stay consistent.
                projected_new_contributions_exact = actionable_monthly * months_decimal
                projected_total_contributions_exact = (
                    params.existing_savings + projected_new_contributions_exact
                )
                projected_ending_balance_exact = existing_fv_exact + (
                    actionable_monthly * annuity_factor
                )
                estimated_growth_exact = (
                    projected_ending_balance_exact - projected_total_contributions_exact
                )
    except FinancialNumericalBoundsError:
        raise
    except (InvalidOperation, Overflow):
        raise FinancialNumericalBoundsError(
            "Savings goal calculation exceeded safe internal Decimal bounds."
        ) from None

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
        f"Uses monthly compounding at nominal annual return rate "
        f"{format_decimal_fixed(params.nominal_annual_return_rate_percent)}% "
        f"(effective annual rate: {format_decimal_fixed(effective_annual_rate_percent)}%).",
        f"Monthly contributions occur at the {timing_label}.",
        f"`required_monthly_contribution` is the actionable minimum deposit rounded upward to "
        f"{format_decimal_fixed(quantum)} when needed so the target is not missed; "
        "`theoretical_monthly_contribution` shows the half-up rounded exact figure.",
        "Projected ending balance, total contributions, and estimated growth are calculated directly from "
        "`required_monthly_contribution` for full internal consistency.",
        f"Monetary outputs use {minor_unit_decimals}-decimal precision ({format_decimal_fixed(quantum)}); "
        "excludes taxes, fees, inflation, and return volatility (returns are illustrative and not guaranteed).",
    ]

    return SavingsGoalResult(
        required_monthly_contribution=actionable_monthly,
        theoretical_monthly_contribution=theoretical_monthly,
        projected_total_contributions=quantize_money(
            projected_total_contributions_exact, minor_unit_decimals=minor_unit_decimals
        ),
        projected_new_contributions=quantize_money(
            projected_new_contributions_exact, minor_unit_decimals=minor_unit_decimals
        ),
        estimated_investment_growth=quantize_money(
            estimated_growth_exact, minor_unit_decimals=minor_unit_decimals
        ),
        projected_ending_balance=quantize_money(
            projected_ending_balance_exact, minor_unit_decimals=minor_unit_decimals
        ),
        is_already_achieved=is_already_achieved,
        target_amount=quantize_money(
            params.target_amount, minor_unit_decimals=minor_unit_decimals
        ),
        existing_savings=quantize_money(
            params.existing_savings, minor_unit_decimals=minor_unit_decimals
        ),
        duration_months=params.duration_months,
        nominal_annual_return_rate_percent=params.nominal_annual_return_rate_percent,
        effective_annual_rate_percent=effective_annual_rate_percent,
        contribution_timing=params.contribution_timing,
        assumptions=assumptions,
        rounding_convention=get_rounding_convention_description(minor_unit_decimals),
    )
