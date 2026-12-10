"""Explicit registration of Finance Copilot's five deterministic financial calculators.

Reuses the Pydantic input/output schemas and calculation functions directly from
`backend/app/finance/` without duplicating formulas, bounds, or validation rules.
Descriptions carefully avoid implying that projected investment returns are guaranteed.
"""

from app.finance import (
    CompoundInterestInput,
    CompoundInterestResult,
    EmergencyFundInput,
    EmergencyFundResult,
    LoanEMIInput,
    LoanEMIResult,
    RecurringInvestmentInput,
    RecurringInvestmentResult,
    SavingsGoalInput,
    SavingsGoalResult,
    calculate_compound_interest,
    calculate_emergency_fund,
    calculate_loan_emi,
    calculate_recurring_investment,
    calculate_savings_goal,
)
from app.tools.dispatcher import ToolDispatcher
from app.tools.models import ToolDefinition
from app.tools.registry import ToolRegistry

# Explicit static list of all Phase 3.2 deterministic financial tool definitions.
FINANCIAL_TOOL_DEFINITIONS: tuple[ToolDefinition, ...] = (
    ToolDefinition(
        name="calculate_compound_interest",
        description=(
            "Use when calculating the illustrative future value and total interest earned on a single "
            "initial lump-sum deposit under discrete compounding (no recurring deposits). "
            "Requires: principal (currency-agnostic amount >= 0), nominal_annual_rate_percent "
            "(nominal annual percentage rate, e.g., '5' for 5%, NOT 0.05; supports '0'), "
            "duration_years (years > 0, up to 100), and compounding_frequency "
            "('annually', 'semiannually', 'quarterly', 'monthly', 'weekly', or 'daily'). "
            "Returns future_value, initial_principal, total_interest_earned, and effective_annual_rate_percent. "
            "Assumes a constant nominal rate, 365-day daily year, fractional exponential compounding for "
            "non-integer periods, and 2-decimal (0.01) ROUND_HALF_UP precision; excludes taxes, fees, "
            "and inflation. Results are illustrative and not guaranteed."
        ),
        input_model=CompoundInterestInput,
        output_model=CompoundInterestResult,
        handler=calculate_compound_interest,
    ),
    ToolDefinition(
        name="calculate_recurring_investment",
        description=(
            "Use when projecting the illustrative future value, total contributed capital, and estimated "
            "growth of an optional starting lump sum combined with equal monthly contributions (SIP). "
            "Requires: initial_investment (>= 0), monthly_contribution (>= 0), "
            "nominal_annual_return_rate_percent (nominal annual return in percent, e.g., '6' for 6%, "
            "compounded monthly; supports '0'), and months (whole integer months, 1 to 1200). "
            "Optional: contribution_timing ('end_of_month' default ordinary annuity, or 'beginning_of_month' "
            "annuity due). Assumes constant monthly compounding and steady deposits; excludes taxes, fund "
            "fees, inflation, and market volatility. Projected investment returns are illustrative only and "
            "are never guaranteed."
        ),
        input_model=RecurringInvestmentInput,
        output_model=RecurringInvestmentResult,
        handler=calculate_recurring_investment,
    ),
    ToolDefinition(
        name="calculate_loan_emi",
        description=(
            "Use when calculating the fixed monthly installment (EMI), theoretical unrounded total repayment, "
            "and theoretical total interest for a fixed-rate amortizing loan. "
            "Requires: principal (loan amount > 0), nominal_annual_rate_percent (nominal annual interest rate "
            "in percent, e.g., '8' for 8%, compounded monthly; supports '0' for zero-interest loans), and "
            "duration_months (whole integer monthly installments, 1 to 1200). "
            "Also returns illustrative rounded-payment totals (rounded monthly_payment x duration_months), "
            "which do not represent an actual lender amortization schedule. Assumes equal end-of-month "
            "payments and excludes origination fees, insurance, prepayment penalties, and taxes."
        ),
        input_model=LoanEMIInput,
        output_model=LoanEMIResult,
        handler=calculate_loan_emi,
    ),
    ToolDefinition(
        name="calculate_emergency_fund",
        description=(
            "Use when computing an emergency fund target reserve, remaining funding gap (or surplus), and "
            "estimated months needed to reach the goal. "
            "Requires: essential_monthly_expenses (> 0) and target_months (desired months of coverage > 0, "
            "up to 120). Optional: existing_savings (default '0') and monthly_savings_contribution "
            "(optional monthly amount >= 0; if omitted or '0' while unfunded, months required is null). "
            "Handles already-funded targets cleanly with 0 gap and 0 months. Conservatively assumes 0% "
            "interest earned during accumulation, constant monthly expenses, and 2-decimal precision."
        ),
        input_model=EmergencyFundInput,
        output_model=EmergencyFundResult,
        handler=calculate_emergency_fund,
    ),
    ToolDefinition(
        name="calculate_savings_goal",
        description=(
            "Use when solving for the required monthly savings contribution needed to reach a target amount "
            "within a given number of months. "
            "Requires: target_amount (> 0) and duration_months (whole integer months, 1 to 1200). "
            "Optional: existing_savings (default '0'), nominal_annual_return_rate_percent (nominal annual "
            "return in percent, default '0', compounded monthly), and contribution_timing ('end_of_month' "
            "default or 'beginning_of_month'). Returns both theoretical_monthly_contribution (half-up) and "
            "actionable required_monthly_contribution (rounded upward to 0.01 when needed so the goal does "
            "not fall short), with projected balances computed consistently from required_monthly_contribution. "
            "Handles already-achieved goals cleanly. Excludes taxes, fees, and inflation; projected growth is "
            "illustrative and not guaranteed."
        ),
        input_model=SavingsGoalInput,
        output_model=SavingsGoalResult,
        handler=calculate_savings_goal,
    ),
)


def create_financial_tool_registry() -> ToolRegistry:
    """Create and populate a fresh provider-independent ToolRegistry with all five calculators."""
    registry = ToolRegistry()
    for tool_definition in FINANCIAL_TOOL_DEFINITIONS:
        registry.register(tool_definition)
    return registry


def create_financial_tool_dispatcher(
    registry: ToolRegistry | None = None,
) -> ToolDispatcher:
    """Create a validated ToolDispatcher backed by the five financial calculators."""
    active_registry = registry if registry is not None else create_financial_tool_registry()
    return ToolDispatcher(registry=active_registry)
