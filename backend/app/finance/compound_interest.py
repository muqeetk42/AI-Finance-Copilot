"""Deterministic compound interest calculator using 50-digit Decimal arithmetic.

Mathematical Formula:
    Let P = initial principal,
        r = nominal_annual_rate_percent / 100,
        m = compounding_periods_per_year (1, 2, 4, 12, 52, or 365),
        t = duration_years.

    If r == 0:
        FV = P
        Interest = 0
    Else:
        FV = P * (1 + r / m)^(m * t)
        Interest = FV - P

    Effective Annual Rate (EAR):
        EAR = ((1 + r / m)^m - 1) * 100

Assumptions & Limitations:
    - Constant nominal annual interest rate throughout the investment period.
    - No additional deposits, withdrawals, taxes, fees, or inflation adjustments.
    - Daily compounding assumes a fixed 365-day year (no leap-year adjustments).
"""

from decimal import Decimal, InvalidOperation, Overflow, localcontext

from app.finance.models import (
    DEFAULT_MONETARY_DECIMALS,
    INTERNAL_DECIMAL_PRECISION,
    CompoundInterestInput,
    CompoundInterestResult,
    FinancialNumericalBoundsError,
    compute_effective_annual_rate_percent,
    format_decimal_fixed,
    get_rounding_convention_description,
    monetary_quantum_for_decimals,
    quantize_money,
    validate_monetary_input_precision,
)


def calculate_compound_interest(
    params: CompoundInterestInput,
    *,
    minor_unit_decimals: int = DEFAULT_MONETARY_DECIMALS,
    currency_code: str | None = None,
) -> CompoundInterestResult:
    """Compute discrete compound interest future value and total interest earned."""
    validate_monetary_input_precision(
        params.principal,
        field_name="principal",
        minor_unit_decimals=minor_unit_decimals,
        currency_code=currency_code,
    )
    periods_per_year = params.compounding_frequency.periods_per_year
    quantum = monetary_quantum_for_decimals(minor_unit_decimals)

    try:
        with localcontext() as decimal_context:
            decimal_context.prec = INTERNAL_DECIMAL_PRECISION

            nominal_decimal_rate = params.nominal_annual_rate_percent / Decimal("100")

            if nominal_decimal_rate == 0 or params.principal == 0:
                # Zero-interest or zero-principal path avoids unnecessary exponentiation.
                future_value_exact = params.principal
                total_interest_exact = Decimal("0")
            else:
                periodic_rate = nominal_decimal_rate / Decimal(periods_per_year)
                total_periods = Decimal(periods_per_year) * params.duration_years
                growth_base = Decimal("1") + periodic_rate

                # Use exact integer exponentiation when `m * t` is an exact whole number,
                # and high-precision Decimal exponentiation for fractional period counts.
                if total_periods == total_periods.to_integral_value():
                    growth_factor = growth_base ** int(total_periods)
                else:
                    growth_factor = growth_base ** total_periods

                future_value_exact = params.principal * growth_factor
                total_interest_exact = future_value_exact - params.principal
    except (InvalidOperation, Overflow):
        raise FinancialNumericalBoundsError(
            "Compound interest calculation exceeded safe internal Decimal bounds."
        ) from None

    effective_annual_rate_percent = compute_effective_annual_rate_percent(
        nominal_annual_rate_percent=params.nominal_annual_rate_percent,
        periods_per_year=periods_per_year,
    )

    assumptions = [
        f"Nominal annual rate of {format_decimal_fixed(params.nominal_annual_rate_percent)}% compounded "
        f"{params.compounding_frequency.value} ({periods_per_year} period(s)/year; "
        f"effective annual rate: {format_decimal_fixed(effective_annual_rate_percent)}%).",
        "When duration_years produces fractional compounding periods (m * t is non-integer), "
        "fractional exponential compounding (1 + r/m)^(m*t) is used rather than linear simple-interest stub interpolation.",
        f"Monetary outputs use {minor_unit_decimals}-decimal precision ({format_decimal_fixed(quantum)}); "
        "no additional contributions, withdrawals, account fees, taxes, or inflation are modeled.",
        "Daily compounding uses a 365-day year convention without leap-year adjustments.",
    ]

    return CompoundInterestResult(
        future_value=quantize_money(future_value_exact, minor_unit_decimals=minor_unit_decimals),
        initial_principal=quantize_money(params.principal, minor_unit_decimals=minor_unit_decimals),
        total_interest_earned=quantize_money(
            total_interest_exact, minor_unit_decimals=minor_unit_decimals
        ),
        nominal_annual_rate_percent=params.nominal_annual_rate_percent,
        effective_annual_rate_percent=effective_annual_rate_percent,
        duration_years=params.duration_years,
        compounding_frequency=params.compounding_frequency,
        compounding_periods_per_year=periods_per_year,
        assumptions=assumptions,
        rounding_convention=get_rounding_convention_description(minor_unit_decimals),
    )
