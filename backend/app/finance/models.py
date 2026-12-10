"""Shared Pydantic schemas, enums, bounds, and exact Decimal helpers for Finance Copilot.

Precision & Rounding Policy:
- All inputs reject Python binary `float` and `bool` values to prevent IEEE-754
  representation error from entering monetary or interest-rate calculations.
- All intermediate arithmetic runs inside a thread-safe `decimal.localcontext()`
  with 50 significant digits (`INTERNAL_DECIMAL_PRECISION = 50`).
- Monetary outputs are rounded only at the final output boundary to 2 decimal
  places (`0.01`) using `ROUND_HALF_UP` (standard commercial rounding).
- Currency-agnostic by design: no currency symbols or conversions are hardcoded.
"""

from decimal import Decimal, InvalidOperation, ROUND_HALF_UP, localcontext
from enum import Enum
from typing import Annotated, Any

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field

# ------------------------------------------------------------------------------
# Precision, Rounding, and Safety Bounds
# ------------------------------------------------------------------------------

INTERNAL_DECIMAL_PRECISION: int = 50
MONETARY_QUANTUM: Decimal = Decimal("0.01")
RATE_QUANTUM: Decimal = Decimal("0.0001")
MONETARY_ROUNDING_MODE: str = ROUND_HALF_UP

ROUNDING_CONVENTION_DESCRIPTION: str = (
    "Intermediate calculations use 50-digit Decimal precision without premature rounding; "
    "monetary outputs are rounded to 2 decimal places (0.01) using ROUND_HALF_UP."
)

# Explicit computational bounds preventing overflow and unreasonable values.
MAX_MONETARY_AMOUNT: Decimal = Decimal("1000000000000")  # 1 trillion currency units
MAX_ANNUAL_RATE_PERCENT: Decimal = Decimal("100")  # 0% to 100% nominal annual rate
MAX_DURATION_YEARS: Decimal = Decimal("100")  # Up to 100 years
MAX_DURATION_MONTHS: int = 1200  # Up to 1,200 months (100 years)
MAX_EMERGENCY_COVERAGE_MONTHS: Decimal = Decimal("120")  # Up to 10 years coverage


# ------------------------------------------------------------------------------
# Strict Input Parsing & Precision Helpers
# ------------------------------------------------------------------------------


def parse_exact_decimal(raw_value: Any) -> Decimal:
    """Validate and convert `Decimal`, `int`, or numeric `str` to a finite `Decimal`.

    Explicitly rejects binary `float` and `bool` values so IEEE-754 floating-point
    artifacts (such as `0.1 + 0.2 != 0.3`) can never contaminate financial math.
    """
    if isinstance(raw_value, bool):
        raise ValueError("Boolean values are not valid numeric financial inputs.")

    if isinstance(raw_value, float):
        raise ValueError(
            "Binary float inputs are disallowed for financial accuracy. "
            "Pass monetary and rate values as strings, integers, or Decimal objects."
        )

    if isinstance(raw_value, Decimal):
        parsed_decimal = raw_value
    elif isinstance(raw_value, int):
        parsed_decimal = Decimal(raw_value)
    elif isinstance(raw_value, str):
        cleaned_text = raw_value.strip()
        if not cleaned_text:
            raise ValueError("Numeric string input cannot be empty.")
        try:
            parsed_decimal = Decimal(cleaned_text)
        except InvalidOperation:
            raise ValueError(f"Invalid decimal numeric value: '{raw_value}'.") from None
    else:
        raise ValueError(
            f"Unsupported numeric input type '{type(raw_value).__name__}'. "
            "Use Decimal, int, or numeric str."
        )

    if not parsed_decimal.is_finite():
        raise ValueError("Non-finite values (NaN, Infinity, -Infinity) are not allowed.")

    return parsed_decimal


def parse_strict_int(raw_value: Any) -> int:
    """Validate integer durations strictly, rejecting booleans and fractional floats."""
    if isinstance(raw_value, bool):
        raise ValueError("Boolean values are not valid integer durations.")

    if isinstance(raw_value, float):
        raise ValueError("Duration in months must be an exact integer, not a float.")

    if isinstance(raw_value, int):
        return raw_value

    if isinstance(raw_value, str):
        cleaned_text = raw_value.strip()
        if cleaned_text.startswith(("+", "-")):
            sign_stripped = cleaned_text[1:]
        else:
            sign_stripped = cleaned_text
        if sign_stripped.isdigit():
            return int(cleaned_text)
        raise ValueError(f"Invalid integer value: '{raw_value}'.")

    raise ValueError(
        f"Unsupported integer input type '{type(raw_value).__name__}'. Use int."
    )


def quantize_money(value: Decimal) -> Decimal:
    """Round a finite Decimal monetary value to 2 decimal places using ROUND_HALF_UP."""
    if not value.is_finite():
        raise ValueError("Cannot round a non-finite monetary value.")
    with localcontext() as decimal_context:
        decimal_context.prec = INTERNAL_DECIMAL_PRECISION
        rounded_value = value.quantize(MONETARY_QUANTUM, rounding=MONETARY_ROUNDING_MODE)
    # Normalize negative zero (-0.00) to canonical positive zero (0.00).
    return Decimal("0.00") if rounded_value == 0 else rounded_value


def quantize_rate_percent(value: Decimal) -> Decimal:
    """Round an interest rate percentage to 4 decimal places using ROUND_HALF_UP."""
    with localcontext() as decimal_context:
        decimal_context.prec = INTERNAL_DECIMAL_PRECISION
        rounded_rate = value.quantize(RATE_QUANTUM, rounding=MONETARY_ROUNDING_MODE)
    return Decimal("0.0000") if rounded_rate == 0 else rounded_rate


def compute_effective_annual_rate_percent(
    nominal_annual_rate_percent: Decimal,
    periods_per_year: int,
) -> Decimal:
    """Convert a nominal annual rate (%) compounded `m` times/year to Effective Annual Rate (%).

    Formula:
        EAR = ((1 + r_nom / m)^m - 1) * 100, where r_nom = nominal_annual_rate_percent / 100.
    """
    if nominal_annual_rate_percent == 0:
        return Decimal("0.0000")

    with localcontext() as decimal_context:
        decimal_context.prec = INTERNAL_DECIMAL_PRECISION
        nominal_decimal_rate = nominal_annual_rate_percent / Decimal("100")
        periodic_rate = nominal_decimal_rate / Decimal(periods_per_year)
        effective_rate = ((Decimal("1") + periodic_rate) ** periods_per_year) - Decimal("1")
        return quantize_rate_percent(effective_rate * Decimal("100"))


# Reusable annotated Pydantic types applying our strict parsers automatically.
ExactDecimal = Annotated[Decimal, BeforeValidator(parse_exact_decimal)]
StrictInteger = Annotated[int, BeforeValidator(parse_strict_int)]


# ------------------------------------------------------------------------------
# Domain Enums
# ------------------------------------------------------------------------------


class CompoundingFrequency(str, Enum):
    """Standard discrete compounding intervals supported by compound interest calculations."""

    ANNUALLY = "annually"
    SEMIANNUALLY = "semiannually"
    QUARTERLY = "quarterly"
    MONTHLY = "monthly"
    WEEKLY = "weekly"
    DAILY = "daily"

    @property
    def periods_per_year(self) -> int:
        """Number of discrete compounding periods in one 365-day year."""
        mapping: dict[CompoundingFrequency, int] = {
            CompoundingFrequency.ANNUALLY: 1,
            CompoundingFrequency.SEMIANNUALLY: 2,
            CompoundingFrequency.QUARTERLY: 4,
            CompoundingFrequency.MONTHLY: 12,
            CompoundingFrequency.WEEKLY: 52,
            CompoundingFrequency.DAILY: 365,
        }
        return mapping[self]


class ContributionTiming(str, Enum):
    """Specifies whether recurring monthly deposits happen at month-end or month-start."""

    END_OF_MONTH = "end_of_month"  # Ordinary annuity (deposit after period's interest)
    BEGINNING_OF_MONTH = "beginning_of_month"  # Annuity due (deposit earns current month's interest)


# ------------------------------------------------------------------------------
# Base Configuration for Finance Models
# ------------------------------------------------------------------------------


class FinanceBaseModel(BaseModel):
    """Immutable base schema rejecting unrecognized fields (`extra='forbid'`)."""

    model_config = ConfigDict(extra="forbid", frozen=True)


# ------------------------------------------------------------------------------
# A. Compound Interest Schemas
# ------------------------------------------------------------------------------


class CompoundInterestInput(FinanceBaseModel):
    """Validated parameters for discrete compound interest calculation."""

    principal: ExactDecimal = Field(
        ...,
        ge=Decimal("0"),
        le=MAX_MONETARY_AMOUNT,
        description="Initial principal amount (>= 0, <= 1,000,000,000,000; currency-agnostic).",
    )
    nominal_annual_rate_percent: ExactDecimal = Field(
        ...,
        ge=Decimal("0"),
        le=MAX_ANNUAL_RATE_PERCENT,
        description="Nominal annual interest rate expressed as a percentage (e.g., 5 for 5%).",
    )
    duration_years: ExactDecimal = Field(
        ...,
        gt=Decimal("0"),
        le=MAX_DURATION_YEARS,
        description="Investment duration in years (> 0, <= 100).",
    )
    compounding_frequency: CompoundingFrequency = Field(
        ...,
        description="Compounding frequency ('annually', 'semiannually', 'quarterly', 'monthly', 'weekly', 'daily').",
    )


class CompoundInterestResult(FinanceBaseModel):
    """Deterministic output of the compound interest calculator."""

    future_value: Decimal
    initial_principal: Decimal
    total_interest_earned: Decimal
    nominal_annual_rate_percent: Decimal
    effective_annual_rate_percent: Decimal
    duration_years: Decimal
    compounding_frequency: CompoundingFrequency
    compounding_periods_per_year: int
    assumptions: list[str]
    rounding_convention: str = ROUNDING_CONVENTION_DESCRIPTION


# ------------------------------------------------------------------------------
# B. Recurring Investment / SIP Schemas
# ------------------------------------------------------------------------------


class RecurringInvestmentInput(FinanceBaseModel):
    """Validated parameters for monthly recurring investment (SIP) projection."""

    initial_investment: ExactDecimal = Field(
        ...,
        ge=Decimal("0"),
        le=MAX_MONETARY_AMOUNT,
        description="Initial lump-sum amount invested at month 0 (>= 0).",
    )
    monthly_contribution: ExactDecimal = Field(
        ...,
        ge=Decimal("0"),
        le=MAX_MONETARY_AMOUNT,
        description="Fixed contribution added each month (>= 0).",
    )
    nominal_annual_return_rate_percent: ExactDecimal = Field(
        ...,
        ge=Decimal("0"),
        le=MAX_ANNUAL_RATE_PERCENT,
        description="Nominal annual expected return rate in percent (e.g., 6 for 6%), compounded monthly.",
    )
    months: StrictInteger = Field(
        ...,
        ge=1,
        le=MAX_DURATION_MONTHS,
        description="Total investment horizon in whole months (1 to 1,200).",
    )
    contribution_timing: ContributionTiming = Field(
        default=ContributionTiming.END_OF_MONTH,
        description="Whether each monthly deposit occurs at 'end_of_month' or 'beginning_of_month'.",
    )


class RecurringInvestmentResult(FinanceBaseModel):
    """Deterministic output of the recurring investment / SIP calculator."""

    future_value: Decimal
    total_contributed_capital: Decimal
    estimated_investment_growth: Decimal
    initial_investment: Decimal
    monthly_contribution: Decimal
    months: int
    contribution_timing: ContributionTiming
    nominal_annual_return_rate_percent: Decimal
    effective_annual_rate_percent: Decimal
    assumptions: list[str]
    rounding_convention: str = ROUNDING_CONVENTION_DESCRIPTION


# ------------------------------------------------------------------------------
# C. Loan EMI Schemas
# ------------------------------------------------------------------------------


class LoanEMIInput(FinanceBaseModel):
    """Validated parameters for fixed-rate amortizing loan EMI calculation."""

    principal: ExactDecimal = Field(
        ...,
        gt=Decimal("0"),
        le=MAX_MONETARY_AMOUNT,
        description="Loan principal borrowed (> 0, <= 1,000,000,000,000).",
    )
    nominal_annual_rate_percent: ExactDecimal = Field(
        ...,
        ge=Decimal("0"),
        le=MAX_ANNUAL_RATE_PERCENT,
        description="Nominal annual interest rate in percent (e.g., 8 for 8%), compounded monthly.",
    )
    duration_months: StrictInteger = Field(
        ...,
        ge=1,
        le=MAX_DURATION_MONTHS,
        description="Total repayment term in whole monthly installments (1 to 1,200).",
    )


class LoanEMIResult(FinanceBaseModel):
    """Deterministic output of the loan EMI calculator.

    Distinguishes theoretical unrounded repayment totals (`total_repayment`,
    `total_interest`) from illustrative rounded-payment totals
    (`rounded_installment_total_repayment`, `rounded_installment_total_interest`,
    computed simply as rounded `monthly_payment * duration_months` and NOT an
    actual lender amortization schedule).
    """

    monthly_payment: Decimal = Field(
        ...,
        description="Fixed monthly installment rounded to 2 decimal places (ROUND_HALF_UP).",
    )
    total_repayment: Decimal = Field(
        ...,
        description="Theoretical unrounded total repayment (exact monthly payment * duration_months), rounded at output.",
    )
    total_interest: Decimal = Field(
        ...,
        description="Theoretical unrounded total interest (total_repayment - loan_principal), rounded at output.",
    )
    rounded_installment_total_repayment: Decimal = Field(
        ...,
        description="Illustrative rounded-payment total (rounded monthly_payment * duration_months); not an actual lender amortization schedule.",
    )
    rounded_installment_total_interest: Decimal = Field(
        ...,
        description="Illustrative rounded-payment interest (illustrative rounded total - principal, 0.00 for 0% loans); not an actual lender amortization schedule.",
    )
    loan_principal: Decimal
    duration_months: int
    nominal_annual_rate_percent: Decimal
    effective_annual_rate_percent: Decimal
    assumptions: list[str]
    rounding_convention: str = ROUNDING_CONVENTION_DESCRIPTION


# ------------------------------------------------------------------------------
# D. Emergency Fund Schemas
# ------------------------------------------------------------------------------


class EmergencyFundInput(FinanceBaseModel):
    """Validated parameters for emergency fund target and funding timeline."""

    essential_monthly_expenses: ExactDecimal = Field(
        ...,
        gt=Decimal("0"),
        le=MAX_MONETARY_AMOUNT,
        description="Essential monthly living expenses (> 0).",
    )
    target_months: ExactDecimal = Field(
        ...,
        gt=Decimal("0"),
        le=MAX_EMERGENCY_COVERAGE_MONTHS,
        description="Desired coverage duration in months (> 0, <= 120).",
    )
    existing_savings: ExactDecimal = Field(
        default=Decimal("0"),
        ge=Decimal("0"),
        le=MAX_MONETARY_AMOUNT,
        description="Existing dedicated emergency savings (>= 0).",
    )
    monthly_savings_contribution: ExactDecimal | None = Field(
        default=None,
        ge=Decimal("0"),
        le=MAX_MONETARY_AMOUNT,
        description="Optional fixed monthly amount saved toward the emergency fund (>= 0).",
    )


class EmergencyFundResult(FinanceBaseModel):
    """Deterministic output of the emergency fund calculator."""

    target_emergency_fund: Decimal
    existing_savings: Decimal
    remaining_funding_gap: Decimal
    surplus_amount: Decimal
    is_target_met: bool
    estimated_months_required: Decimal | None
    full_months_required: int | None
    essential_monthly_expenses: Decimal
    target_months: Decimal
    monthly_savings_contribution: Decimal | None
    assumptions: list[str]
    rounding_convention: str = ROUNDING_CONVENTION_DESCRIPTION


# ------------------------------------------------------------------------------
# E. Savings Goal Schemas
# ------------------------------------------------------------------------------


class SavingsGoalInput(FinanceBaseModel):
    """Validated parameters for required monthly savings toward a target amount."""

    target_amount: ExactDecimal = Field(
        ...,
        gt=Decimal("0"),
        le=MAX_MONETARY_AMOUNT,
        description="Desired future savings target amount (> 0).",
    )
    existing_savings: ExactDecimal = Field(
        default=Decimal("0"),
        ge=Decimal("0"),
        le=MAX_MONETARY_AMOUNT,
        description="Current starting savings allocated to this goal (>= 0).",
    )
    duration_months: StrictInteger = Field(
        ...,
        ge=1,
        le=MAX_DURATION_MONTHS,
        description="Number of whole months available to reach the goal (1 to 1,200).",
    )
    nominal_annual_return_rate_percent: ExactDecimal = Field(
        default=Decimal("0"),
        ge=Decimal("0"),
        le=MAX_ANNUAL_RATE_PERCENT,
        description="Optional nominal annual return rate in percent (default 0%), compounded monthly.",
    )
    contribution_timing: ContributionTiming = Field(
        default=ContributionTiming.END_OF_MONTH,
        description="Monthly contribution timing ('end_of_month' or 'beginning_of_month').",
    )


class SavingsGoalResult(FinanceBaseModel):
    """Deterministic output of the savings goal calculator.

    Distinguishes the theoretical half-up rounded contribution
    (`theoretical_monthly_contribution`) from the actionable minimum contribution
    rounded upward (`required_monthly_contribution`) so following the displayed
    monthly deposit never causes the projected balance to fall short of `target_amount`.
    All projected totals are computed consistently from `required_monthly_contribution`.
    """

    required_monthly_contribution: Decimal = Field(
        ...,
        description="Actionable minimum monthly contribution (rounded upward to 0.01 when needed so the target is not missed).",
    )
    theoretical_monthly_contribution: Decimal = Field(
        ...,
        description="Theoretical unrounded monthly contribution rounded to 2 decimal places via ROUND_HALF_UP.",
    )
    projected_total_contributions: Decimal = Field(
        ...,
        description="Existing savings plus projected_new_contributions based on required_monthly_contribution.",
    )
    projected_new_contributions: Decimal = Field(
        ...,
        description="Total new monthly deposits (required_monthly_contribution * duration_months).",
    )
    estimated_investment_growth: Decimal = Field(
        ...,
        description="Projected ending balance minus projected_total_contributions (not guaranteed).",
    )
    projected_ending_balance: Decimal = Field(
        ...,
        description="Projected ending balance achieved by contributing required_monthly_contribution each month.",
    )
    is_already_achieved: bool
    target_amount: Decimal
    existing_savings: Decimal
    duration_months: int
    nominal_annual_return_rate_percent: Decimal
    effective_annual_rate_percent: Decimal
    contribution_timing: ContributionTiming
    assumptions: list[str]
    rounding_convention: str = ROUNDING_CONVENTION_DESCRIPTION
