"""Explicit registration of Finance Copilot's five deterministic financial calculators.

Reuses the Pydantic input/output schemas and calculation functions directly from
`backend/app/finance/` without duplicating formulas, bounds, or validation rules.
Provider-facing descriptions and field labels are compacted in Phase 3.4A to
minimize free-tier input tokens while preserving units, percentage scale,
defaults, assumptions, and non-guaranteed return disclaimers.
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

# Explicit static list of all five deterministic financial tool definitions.
# Compact descriptions avoid redundant boilerplate while keeping every domain
# constraint, unit, default, and illustrative (not guaranteed) disclaimer clear.
FINANCIAL_TOOL_DEFINITIONS: tuple[ToolDefinition, ...] = (
    ToolDefinition(
        name="calculate_compound_interest",
        description=(
            "Lump-sum discrete compound interest (no recurring deposits). "
            "Nominal annual % rate, duration in years, 365-day daily basis; "
            "constant rate, excludes taxes/fees/inflation; illustrative, not guaranteed."
        ),
        input_model=CompoundInterestInput,
        output_model=CompoundInterestResult,
        handler=calculate_compound_interest,
        field_descriptions={
            "principal": "Initial lump sum (>=0, <=1e12)",
            "nominal_annual_rate_percent": "Nominal annual % rate (e.g. '5'=5%, 0-100)",
            "duration_years": "Years (>0, <=100)",
            "compounding_frequency": "Compounding interval",
        },
    ),
    ToolDefinition(
        name="calculate_recurring_investment",
        description=(
            "Lump sum + equal monthly contributions (SIP), compounded monthly. "
            "Nominal annual % return, whole months, default 'end_of_month'. "
            "Excludes taxes/fees/inflation; illustrative, not guaranteed."
        ),
        input_model=RecurringInvestmentInput,
        output_model=RecurringInvestmentResult,
        handler=calculate_recurring_investment,
        field_descriptions={
            "initial_investment": "Starting lump sum (>=0)",
            "monthly_contribution": "Monthly deposit (>=0)",
            "nominal_annual_return_rate_percent": "Nominal annual % return (e.g. '6'=6%, 0-100)",
            "months": "Whole months (1-1200)",
            "contribution_timing": "Deposit timing",
        },
    ),
    ToolDefinition(
        name="calculate_loan_emi",
        description=(
            "Fixed-rate amortizing loan EMI, theoretical unrounded totals, and "
            "illustrative rounded-payment totals (not a lender schedule). "
            "Nominal annual % rate (monthly compounding, supports '0'), whole months; excludes fees/taxes."
        ),
        input_model=LoanEMIInput,
        output_model=LoanEMIResult,
        handler=calculate_loan_emi,
        field_descriptions={
            "principal": "Loan principal (>0, <=1e12)",
            "nominal_annual_rate_percent": "Nominal annual % rate (e.g. '8'=8%, 0-100)",
            "duration_months": "Repayment term in whole months (1-1200)",
        },
    ),
    ToolDefinition(
        name="calculate_emergency_fund",
        description=(
            "Emergency fund target reserve, funding gap/surplus, and months to goal. "
            "Assumes 0% return and constant essential monthly expenses."
        ),
        input_model=EmergencyFundInput,
        output_model=EmergencyFundResult,
        handler=calculate_emergency_fund,
        field_descriptions={
            "essential_monthly_expenses": "Essential monthly expenses (>0)",
            "target_months": "Coverage months (>0, <=120)",
            "existing_savings": "Current emergency savings (>=0)",
            "monthly_savings_contribution": "Monthly addition (>=0)",
        },
    ),
    ToolDefinition(
        name="calculate_savings_goal",
        description=(
            "Actionable monthly deposit (rounded up to 0.01 to avoid shortfall) and theoretical "
            "deposit for a future target over whole months (monthly compounding). "
            "Excludes taxes/fees; projected growth not guaranteed."
        ),
        input_model=SavingsGoalInput,
        output_model=SavingsGoalResult,
        handler=calculate_savings_goal,
        field_descriptions={
            "target_amount": "Target future amount (>0)",
            "existing_savings": "Starting savings (>=0)",
            "duration_months": "Whole months to goal (1-1200)",
            "nominal_annual_return_rate_percent": "Nominal annual % return (0-100)",
            "contribution_timing": "Deposit timing",
        },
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
