"""Deterministic fixed-rate amortizing loan EMI calculator.

Mathematical Formula:
    Let P   = loan principal,
        r_m = (nominal_annual_rate_percent / 100) / 12,
        n   = duration_months.

    If r_m == 0 (zero-interest loan):
        M_exact = P / n
        Theoretical Total Repayment = P
        Theoretical Total Interest  = 0
    Else:
        G = (1 + r_m)^n
        M_exact = P * (r_m * G) / (G - 1)
        Theoretical Total Repayment = M_exact * n
        Theoretical Total Interest  = (M_exact * n) - P

Rounding Transparency:
    - `monthly_payment` is `M_exact` rounded to 2 decimal places (`ROUND_HALF_UP`).
    - `total_repayment` and `total_interest` report theoretical unrounded totals
      (`M_exact * n` and `M_exact * n - P`) rounded only at the final output boundary.
    - `rounded_installment_total_repayment` and `rounded_installment_total_interest`
      report the sum of `n` equal cent-rounded installments (`monthly_payment * n`).
      In practice, lenders typically adjust the final payment by a few cents to
      clear residual cent-rounding differences.

Assumptions & Limitations:
    - Fixed nominal annual interest rate compounded monthly with end-of-month payments.
    - Excludes origination fees, insurance, prepayment penalties, and taxes.
"""

from decimal import Decimal, InvalidOperation, Overflow, localcontext

from app.finance.models import (
    DEFAULT_MONETARY_DECIMALS,
    INTERNAL_DECIMAL_PRECISION,
    FinancialNumericalBoundsError,
    LoanEMIInput,
    LoanEMIResult,
    compute_effective_annual_rate_percent,
    format_decimal_fixed,
    get_rounding_convention_description,
    monetary_quantum_for_decimals,
    quantize_money,
    validate_monetary_input_precision,
)

MONTHS_PER_YEAR: int = 12


def calculate_loan_emi(
    params: LoanEMIInput,
    *,
    minor_unit_decimals: int = DEFAULT_MONETARY_DECIMALS,
    currency_code: str | None = None,
) -> LoanEMIResult:
    """Compute monthly loan payment (EMI), theoretical totals, and rounded schedule totals."""
    validate_monetary_input_precision(
        params.principal,
        field_name="principal",
        minor_unit_decimals=minor_unit_decimals,
        currency_code=currency_code,
    )
    quantum = monetary_quantum_for_decimals(minor_unit_decimals)

    try:
        with localcontext() as decimal_context:
            decimal_context.prec = INTERNAL_DECIMAL_PRECISION

            months_decimal = Decimal(params.duration_months)
            nominal_decimal_rate = params.nominal_annual_rate_percent / Decimal("100")
            monthly_rate = nominal_decimal_rate / Decimal(MONTHS_PER_YEAR)

            if monthly_rate == 0:
                # Zero-interest loan divides principal equally across all installments.
                exact_monthly_payment = params.principal / months_decimal
                theoretical_total_repayment_exact = params.principal
                theoretical_total_interest_exact = Decimal("0")
            else:
                growth_factor = (Decimal("1") + monthly_rate) ** params.duration_months
                denominator = growth_factor - Decimal("1")
                if denominator == 0:
                    # Near-zero rate guard: fallback cleanly to linear limit if denominator vanishes.
                    exact_monthly_payment = params.principal / months_decimal
                    theoretical_total_repayment_exact = params.principal
                    theoretical_total_interest_exact = Decimal("0")
                else:
                    exact_monthly_payment = (
                        params.principal
                        * (monthly_rate * growth_factor)
                        / denominator
                    )
                    theoretical_total_repayment_exact = exact_monthly_payment * months_decimal
                    theoretical_total_interest_exact = (
                        theoretical_total_repayment_exact - params.principal
                    )

            # Round the monthly installment once, then compute the equal-installment schedule sum.
            rounded_monthly_payment = quantize_money(
                exact_monthly_payment, minor_unit_decimals=minor_unit_decimals
            )
            rounded_schedule_repayment = quantize_money(
                rounded_monthly_payment * months_decimal,
                minor_unit_decimals=minor_unit_decimals,
            )

            if monthly_rate == 0:
                # A zero-interest loan carries zero interest even if equal minor-unit rounding
                # causes `rounded_monthly_payment * n` to differ from principal slightly.
                rounded_schedule_interest = quantize_money(
                    Decimal("0"), minor_unit_decimals=minor_unit_decimals
                )
            else:
                rounded_schedule_interest = quantize_money(
                    max(Decimal("0"), rounded_schedule_repayment - params.principal),
                    minor_unit_decimals=minor_unit_decimals,
                )
    except (InvalidOperation, Overflow):
        raise FinancialNumericalBoundsError(
            "Loan EMI calculation exceeded safe internal Decimal bounds."
        ) from None

    effective_annual_rate_percent = compute_effective_annual_rate_percent(
        nominal_annual_rate_percent=params.nominal_annual_rate_percent,
        periods_per_year=MONTHS_PER_YEAR,
    )

    assumptions = [
        f"Fixed nominal annual interest rate of "
        f"{format_decimal_fixed(params.nominal_annual_rate_percent)}% compounded "
        f"monthly (effective annual rate: {format_decimal_fixed(effective_annual_rate_percent)}%) "
        "with equal end-of-month payments.",
        "`total_repayment` and `total_interest` reflect theoretical unrounded payment totals; "
        "`rounded_installment_total_repayment` and `rounded_installment_total_interest` are "
        f"illustrative rounded-payment totals (rounded `monthly_payment` x {params.duration_months}) "
        "and do NOT represent an actual lender amortization schedule (lenders typically adjust the final payment slightly).",
        f"Monetary outputs use {minor_unit_decimals}-decimal precision ({format_decimal_fixed(quantum)}); "
        "excludes origination fees, lender insurance, prepayment penalties, and taxes.",
    ]

    return LoanEMIResult(
        monthly_payment=rounded_monthly_payment,
        total_repayment=quantize_money(
            theoretical_total_repayment_exact, minor_unit_decimals=minor_unit_decimals
        ),
        total_interest=quantize_money(
            theoretical_total_interest_exact, minor_unit_decimals=minor_unit_decimals
        ),
        rounded_installment_total_repayment=rounded_schedule_repayment,
        rounded_installment_total_interest=rounded_schedule_interest,
        loan_principal=quantize_money(params.principal, minor_unit_decimals=minor_unit_decimals),
        duration_months=params.duration_months,
        nominal_annual_rate_percent=params.nominal_annual_rate_percent,
        effective_annual_rate_percent=effective_annual_rate_percent,
        assumptions=assumptions,
        rounding_convention=get_rounding_convention_description(minor_unit_decimals),
    )
