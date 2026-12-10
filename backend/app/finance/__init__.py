"""Standalone deterministic financial calculation engine for Finance Copilot (Phase 3.1).

Operates completely independently of the LLM, Groq API, FastAPI endpoints, and
frontend. All calculators use 50-digit Python Decimal arithmetic internally and
apply ROUND_HALF_UP to 2 decimal places at output boundaries.
"""

from app.finance.compound_interest import calculate_compound_interest
from app.finance.emergency_fund import calculate_emergency_fund
from app.finance.loan import calculate_loan_emi
from app.finance.models import (
    INTERNAL_DECIMAL_PRECISION,
    MAX_ANNUAL_RATE_PERCENT,
    MAX_DURATION_MONTHS,
    MAX_DURATION_YEARS,
    MAX_EMERGENCY_COVERAGE_MONTHS,
    MAX_MONETARY_AMOUNT,
    MONETARY_QUANTUM,
    MONETARY_ROUNDING_MODE,
    ROUNDING_CONVENTION_DESCRIPTION,
    CompoundInterestInput,
    CompoundInterestResult,
    CompoundingFrequency,
    ContributionTiming,
    EmergencyFundInput,
    EmergencyFundResult,
    LoanEMIInput,
    LoanEMIResult,
    RecurringInvestmentInput,
    RecurringInvestmentResult,
    SavingsGoalInput,
    SavingsGoalResult,
)
from app.finance.recurring_investment import calculate_recurring_investment
from app.finance.savings_goal import calculate_savings_goal

__all__ = [
    "CompoundInterestInput",
    "CompoundInterestResult",
    "CompoundingFrequency",
    "ContributionTiming",
    "EmergencyFundInput",
    "EmergencyFundResult",
    "INTERNAL_DECIMAL_PRECISION",
    "LoanEMIInput",
    "LoanEMIResult",
    "MAX_ANNUAL_RATE_PERCENT",
    "MAX_DURATION_MONTHS",
    "MAX_DURATION_YEARS",
    "MAX_EMERGENCY_COVERAGE_MONTHS",
    "MAX_MONETARY_AMOUNT",
    "MONETARY_QUANTUM",
    "MONETARY_ROUNDING_MODE",
    "ROUNDING_CONVENTION_DESCRIPTION",
    "RecurringInvestmentInput",
    "RecurringInvestmentResult",
    "SavingsGoalInput",
    "SavingsGoalResult",
    "calculate_compound_interest",
    "calculate_emergency_fund",
    "calculate_loan_emi",
    "calculate_recurring_investment",
    "calculate_savings_goal",
]
