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

from decimal import Decimal, InvalidOperation, Overflow, localcontext

from app.finance.models import (
    DEFAULT_MONETARY_DECIMALS,
    INTERNAL_DECIMAL_PRECISION,
    ContributionTiming,
    FinancialNumericalBoundsError,
    RecurringInvestmentInput,
    RecurringInvestmentResult,
    compute_effective_annual_rate_percent,
    format_decimal_fixed,
    get_rounding_convention_description,
    quantize_money,
    validate_monetary_input_precision,
)

MONTHS_PER_YEAR: int = 12


def calculate_recurring_investment(
    params: RecurringInvestmentInput,
    *,
    minor_unit_decimals: int = DEFAULT_MONETARY_DECIMALS,
    currency_code: str | None = None,
) -> RecurringInvestmentResult:
    """Compute future value, contributed capital, and estimated growth for monthly SIPs."""
    validate_monetary_input_precision(
        params.initial_investment,
        field_name="initial_investment",
        minor_unit_decimals=minor_unit_decimals,
        currency_code=currency_code,
    )
    validate_monetary_input_precision(
        params.monthly_contribution,
        field_name="monthly_contribution",
        minor_unit_decimals=minor_unit_decimals,
        currency_code=currency_code,
    )

    try:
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
    except (InvalidOperation, Overflow):
        raise FinancialNumericalBoundsError(
            "Recurring investment calculation exceeded safe internal Decimal bounds."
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
        f"Uses monthly compounding at nominal annual rate "
        f"{format_decimal_fixed(params.nominal_annual_return_rate_percent)}% "
        f"(monthly rate = nominal / 12; effective annual rate: "
        f"{format_decimal_fixed(effective_annual_rate_percent)}%).",
        f"Monthly contributions occur at the {timing_label}.",
        "Assumes a constant return rate; real investment returns fluctuate and are not guaranteed.",
        "Excludes taxes, expense ratios, transaction fees, and inflation.",
    ]

    return RecurringInvestmentResult(
        future_value=quantize_money(future_value_exact, minor_unit_decimals=minor_unit_decimals),
        total_contributed_capital=quantize_money(
            total_contributed_exact, minor_unit_decimals=minor_unit_decimals
        ),
        estimated_investment_growth=quantize_money(
            estimated_growth_exact, minor_unit_decimals=minor_unit_decimals
        ),
        initial_investment=quantize_money(
            params.initial_investment, minor_unit_decimals=minor_unit_decimals
        ),
        monthly_contribution=quantize_money(
            params.monthly_contribution, minor_unit_decimals=minor_unit_decimals
        ),
        months=params.months,
        contribution_timing=params.contribution_timing,
        nominal_annual_return_rate_percent=params.nominal_annual_return_rate_percent,
        effective_annual_rate_percent=effective_annual_rate_percent,
        assumptions=assumptions,
        rounding_convention=get_rounding_convention_description(minor_unit_decimals),
    )
