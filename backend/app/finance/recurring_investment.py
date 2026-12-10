"""Deterministic recurring investment / SIP calculator (monthly compounding).

Mathematical Formula:
    Let P0  = initial_investment,
        PMT = monthly_contribution,
        r_m = (nominal_annual_return_rate_percent / 100) / 12,
        n   = months.

    Total Contributed Capital:
        C = P0 + PMT * n

    If r_m == 0:
        FV = C
        Growth = 0
    Else:
        G = (1 + r_m)^n
        FV_lump = P0 * G
        If contribution_timing == "end_of_month" (ordinary annuity):
            FV_contrib = PMT * ((G - 1) / r_m)
        If contribution_timing == "beginning_of_month" (annuity due):
            FV_contrib = PMT * ((G - 1) / r_m) * (1 + r_m)
        FV = FV_lump + FV_contrib
        Growth = FV - C

Assumptions & Limitations:
    - Uses monthly compounding with periodic rate r_m = nominal_annual_rate / 12.
    - Assumes constant monthly contributions and constant return rate with zero volatility.
    - Excludes taxes, fund expense ratios, brokerage commissions, and inflation.
"""

from decimal import Decimal, localcontext

from app.finance.models import (
    INTERNAL_DECIMAL_PRECISION,
    ContributionTiming,
    RecurringInvestmentInput,
    RecurringInvestmentResult,
    compute_effective_annual_rate_percent,
    quantize_money,
)

MONTHS_PER_YEAR: int = 12


def calculate_recurring_investment(
    params: RecurringInvestmentInput,
) -> RecurringInvestmentResult:
    """Compute future value, contributed capital, and estimated growth for monthly SIPs."""
    with localcontext() as decimal_context:
        decimal_context.prec = INTERNAL_DECIMAL_PRECISION

        months_decimal = Decimal(params.months)
        total_contributed_exact = params.initial_investment + (
            params.monthly_contribution * months_decimal
        )

        nominal_decimal_rate = params.nominal_annual_return_rate_percent / Decimal("100")
        monthly_rate = nominal_decimal_rate / Decimal(MONTHS_PER_YEAR)

        if monthly_rate == 0:
            # Zero-return case: ending balance equals total contributed capital exactly.
            future_value_exact = total_contributed_exact
            estimated_growth_exact = Decimal("0")
        else:
            growth_factor = (Decimal("1") + monthly_rate) ** params.months
            lump_sum_fv_exact = params.initial_investment * growth_factor

            # Ordinary annuity factor: sum_{k=0}^{n-1} (1 + r_m)^k = ((1 + r_m)^n - 1) / r_m.
            ordinary_annuity_factor = (growth_factor - Decimal("1")) / monthly_rate

            if params.contribution_timing == ContributionTiming.BEGINNING_OF_MONTH:
                # Annuity due: every contribution compounds for one additional month.
                contributions_fv_exact = (
                    params.monthly_contribution
                    * ordinary_annuity_factor
                    * (Decimal("1") + monthly_rate)
                )
            else:
                contributions_fv_exact = (
                    params.monthly_contribution * ordinary_annuity_factor
                )

            future_value_exact = lump_sum_fv_exact + contributions_fv_exact
            estimated_growth_exact = future_value_exact - total_contributed_exact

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
        f"Uses monthly compounding at nominal annual rate {params.nominal_annual_return_rate_percent}% "
        f"(monthly rate = nominal / 12; effective annual rate: {effective_annual_rate_percent}%).",
        f"Monthly contributions occur at the {timing_label}.",
        "Assumes a constant return rate; real investment returns fluctuate and are not guaranteed.",
        "Excludes taxes, expense ratios, transaction fees, and inflation.",
    ]

    return RecurringInvestmentResult(
        future_value=quantize_money(future_value_exact),
        total_contributed_capital=quantize_money(total_contributed_exact),
        estimated_investment_growth=quantize_money(estimated_growth_exact),
        initial_investment=quantize_money(params.initial_investment),
        monthly_contribution=quantize_money(params.monthly_contribution),
        months=params.months,
        contribution_timing=params.contribution_timing,
        nominal_annual_return_rate_percent=params.nominal_annual_return_rate_percent,
        effective_annual_rate_percent=effective_annual_rate_percent,
        assumptions=assumptions,
    )
