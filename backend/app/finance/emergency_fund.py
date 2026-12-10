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

from decimal import Decimal, ROUND_CEILING, localcontext

from app.finance.models import (
    INTERNAL_DECIMAL_PRECISION,
    EmergencyFundInput,
    EmergencyFundResult,
    quantize_money,
)


def calculate_emergency_fund(params: EmergencyFundInput) -> EmergencyFundResult:
    """Compute target emergency reserve, remaining funding gap, and months to reach target."""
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
                estimated_months_required = quantize_money(exact_months)
                full_months_required = int(
                    exact_months.to_integral_value(rounding=ROUND_CEILING)
                )
                timeline_note = (
                    "Estimated months assume a steady monthly contribution with 0% interest earned."
                )

    assumptions = [
        "Emergency fund target equals essential_monthly_expenses multiplied by target_months.",
        timeline_note,
        "Assumes constant monthly essential expenses with no interim withdrawals or interest accrual.",
    ]

    return EmergencyFundResult(
        target_emergency_fund=quantize_money(target_exact),
        existing_savings=quantize_money(params.existing_savings),
        remaining_funding_gap=quantize_money(remaining_gap_exact),
        surplus_amount=quantize_money(surplus_exact),
        is_target_met=is_target_met,
        estimated_months_required=estimated_months_required,
        full_months_required=full_months_required,
        essential_monthly_expenses=quantize_money(params.essential_monthly_expenses),
        target_months=params.target_months,
        monthly_savings_contribution=(
            quantize_money(params.monthly_savings_contribution)
            if params.monthly_savings_contribution is not None
            else None
        ),
        assumptions=assumptions,
    )
