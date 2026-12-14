"""Deterministic emergency fund target and funding-gap calculator.

Mathematical Formula:
    Target = essential_monthly_expenses * target_months
    Raw Gap = Target - existing_savings

    If Raw Gap <= 0 (already funded):
        remaining_funding_gap = 0.00
        surplus_amount = abs(Raw Gap)
        estimated_months_required = 0.00
        full_months_required = 0
    Else (funding needed):
        remaining_funding_gap = Raw Gap
        surplus_amount = 0.00
        If monthly_savings_contribution is None or monthly_savings_contribution == 0:
            estimated_months_required = None  (not calculable without positive monthly savings)
            full_months_required = None
        Else:
            estimated_months_required = Raw Gap / monthly_savings_contribution
            full_months_required = ceil(Raw Gap / monthly_savings_contribution)

Assumptions & Limitations:
    - Assumes 0% interest earned during accumulation (conservative liquidity baseline).
    - Assumes constant essential monthly expenses and steady monthly savings contributions.
    - Excludes taxes, inflation, and unexpected interim withdrawals.
"""

from decimal import Decimal, InvalidOperation, Overflow, ROUND_CEILING, localcontext

from app.finance.models import (
    DEFAULT_MONETARY_DECIMALS,
    INTERNAL_DECIMAL_PRECISION,
    MAX_ESTIMATED_MONTHS_OUTPUT,
    EmergencyFundInput,
    EmergencyFundResult,
    FinancialNumericalBoundsError,
    format_decimal_fixed,
    get_rounding_convention_description,
    quantize_money,
    quantize_months_output,
    validate_monetary_input_precision,
)


def calculate_emergency_fund(
    params: EmergencyFundInput,
    *,
    minor_unit_decimals: int = DEFAULT_MONETARY_DECIMALS,
    currency_code: str | None = None,
) -> EmergencyFundResult:
    """Compute target emergency reserve, remaining funding gap, and months to reach target."""
    validate_monetary_input_precision(
        params.essential_monthly_expenses,
        field_name="essential_monthly_expenses",
        minor_unit_decimals=minor_unit_decimals,
        currency_code=currency_code,
    )
    validate_monetary_input_precision(
        params.existing_savings,
        field_name="existing_savings",
        minor_unit_decimals=minor_unit_decimals,
        currency_code=currency_code,
    )
    validate_monetary_input_precision(
        params.monthly_savings_contribution,
        field_name="monthly_savings_contribution",
        minor_unit_decimals=minor_unit_decimals,
        currency_code=currency_code,
    )

    try:
        with localcontext() as decimal_context:
            decimal_context.prec = INTERNAL_DECIMAL_PRECISION

            target_exact = params.essential_monthly_expenses * params.target_months
            raw_gap = target_exact - params.existing_savings

            if raw_gap <= 0:
                # Target is already fully funded (or exceeded with a surplus).
                is_target_met = True
                remaining_gap_exact = Decimal("0")
                surplus_exact = abs(raw_gap)
                estimated_months_required: Decimal | None = Decimal("0.00")
                full_months_required: int | None = 0
                timeline_note = (
                    "Existing emergency savings already meet or exceed the target reserve."
                )
            else:
                is_target_met = False
                remaining_gap_exact = raw_gap
                surplus_exact = Decimal("0")

                if (
                    params.monthly_savings_contribution is None
                    or params.monthly_savings_contribution == 0
                ):
                    # Explicitly avoid division by zero when contribution is omitted or zero.
                    estimated_months_required = None
                    full_months_required = None
                    timeline_note = (
                        "Months required to reach the target cannot be calculated without "
                        "a positive monthly savings contribution."
                    )
                else:
                    exact_months = remaining_gap_exact / params.monthly_savings_contribution
                    if exact_months > MAX_ESTIMATED_MONTHS_OUTPUT:
                        raise FinancialNumericalBoundsError(
                            f"Calculated emergency-fund timeline exceeds the maximum supported bound of "
                            f"{format_decimal_fixed(MAX_ESTIMATED_MONTHS_OUTPUT)} months (10,000 years) "
                            "because the monthly savings contribution is extremely small relative to the funding gap."
                        )
                    estimated_months_required = quantize_months_output(exact_months)
                    full_months_required = int(
                        exact_months.to_integral_value(rounding=ROUND_CEILING)
                    )
                    timeline_note = (
                        "Estimated months assume a steady monthly contribution with 0% interest earned."
                    )
    except FinancialNumericalBoundsError:
        raise
    except (InvalidOperation, Overflow):
        raise FinancialNumericalBoundsError(
            "Emergency fund calculation exceeded safe internal Decimal bounds."
        ) from None

    assumptions = [
        "Emergency fund target equals essential_monthly_expenses multiplied by target_months.",
        timeline_note,
        "Assumes constant monthly essential expenses with no interim withdrawals or interest accrual.",
    ]

    return EmergencyFundResult(
        target_emergency_fund=quantize_money(
            target_exact, minor_unit_decimals=minor_unit_decimals
        ),
        existing_savings=quantize_money(
            params.existing_savings, minor_unit_decimals=minor_unit_decimals
        ),
        remaining_funding_gap=quantize_money(
            remaining_gap_exact, minor_unit_decimals=minor_unit_decimals
        ),
        surplus_amount=quantize_money(
            surplus_exact, minor_unit_decimals=minor_unit_decimals
        ),
        is_target_met=is_target_met,
        estimated_months_required=estimated_months_required,
        full_months_required=full_months_required,
        essential_monthly_expenses=quantize_money(
            params.essential_monthly_expenses, minor_unit_decimals=minor_unit_decimals
        ),
        target_months=params.target_months,
        monthly_savings_contribution=(
            quantize_money(
                params.monthly_savings_contribution, minor_unit_decimals=minor_unit_decimals
            )
            if params.monthly_savings_contribution is not None
            else None
        ),
        assumptions=assumptions,
        rounding_convention=get_rounding_convention_description(minor_unit_decimals),
    )
