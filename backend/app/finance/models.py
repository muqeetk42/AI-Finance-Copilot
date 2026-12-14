"""Shared Pydantic schemas, enums, bounds, and exact Decimal helpers for Finance Copilot.

Precision, Numerical Safety & Rounding Policy (Phase 5.1A — FC-002 & FC-015):
- All inputs reject Python binary `float` and `bool` values to prevent IEEE-754
  representation error from entering monetary, rate, or duration calculations.
- All intermediate arithmetic runs inside a thread-safe `decimal.localcontext()`
  with 64 significant digits (`INTERNAL_DECIMAL_PRECISION = 64`).
- Monetary inputs, interest-rate percentages, and durations have separate explicit
  precision and exponent limits to prevent scientific-notation expansion (`1E+3`),
  sub-minor-unit display paradoxes (`100.004` displaying as `100.00`), and extreme
  micro-input division overflow (`1e-40`).
- Monetary outputs are bounded at `MAX_OUTPUT_MONETARY_AMOUNT = 10^24` (1 septillion
  currency units) and emergency-fund timelines at `MAX_ESTIMATED_MONTHS_OUTPUT = 120,000`
  months (10,000 years); exceeding these bounds raises `FinancialNumericalBoundsError`
  rather than an unhandled `decimal.InvalidOperation`.
- Monetary outputs are rounded only at the final output boundary to the active
  currency's minor-unit precision (default `2` decimals / `0.01`; supports `0` for
  JPY/KRW, `2` for USD/INR/EUR/GBP/CAD/AUD/CNY, `3` for KWD/BHD) using `ROUND_HALF_UP`.
- Currency-agnostic by default: no currency symbols or conversions are hardcoded.
"""

from decimal import Decimal, InvalidOperation, Overflow, ROUND_HALF_UP, localcontext
from enum import Enum
from typing import Annotated, Any

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field

# ------------------------------------------------------------------------------
# Precision, Rounding, and Safety Bounds (Phase 5.1A)
# ------------------------------------------------------------------------------

INTERNAL_DECIMAL_PRECISION: int = 64
DEFAULT_MONETARY_DECIMALS: int = 2
SUPPORTED_MONETARY_DECIMALS: frozenset[int] = frozenset({0, 2, 3})
MAX_SUPPORTED_MONETARY_DECIMALS: int = 3
MONETARY_QUANTUM: Decimal = Decimal("0.01")
RATE_QUANTUM: Decimal = Decimal("0.0001")
MONTHS_OUTPUT_QUANTUM: Decimal = Decimal("0.01")
MONETARY_ROUNDING_MODE: str = ROUND_HALF_UP

ROUNDING_CONVENTION_DESCRIPTION: str = (
    "Intermediate calculations use 64-digit Decimal precision without premature rounding; "
    "monetary outputs are rounded to 2 decimal places (0.01) using ROUND_HALF_UP."
)

# Explicit computational bounds preventing overflow and unreasonable values.
MAX_MONETARY_AMOUNT: Decimal = Decimal("1000000000000")  # 1 trillion currency units
MAX_OUTPUT_MONETARY_AMOUNT: Decimal = Decimal("1000000000000000000000000")  # 1e24 (1 septillion)
MAX_ANNUAL_RATE_PERCENT: Decimal = Decimal("100")  # 0% to 100% nominal annual rate
MAX_DURATION_YEARS: Decimal = Decimal("100")  # Up to 100 years
MAX_DURATION_MONTHS: int = 1200  # Up to 1,200 months (100 years)
MAX_EMERGENCY_COVERAGE_MONTHS: Decimal = Decimal("120")  # Up to 10 years coverage
MAX_ESTIMATED_MONTHS_OUTPUT: Decimal = Decimal("120000")  # Up to 10,000 years timeline

# Separate input precision and exponent rules per financial quantity type.
MAX_RAW_NUMERIC_STRING_LENGTH: int = 64
MAX_RATE_DECIMAL_PLACES: int = 8
MAX_DURATION_DECIMAL_PLACES: int = 6
MIN_ALLOWED_MONETARY_EXPONENT: int = -12
MAX_ALLOWED_MONETARY_EXPONENT: int = 18
MIN_ALLOWED_RATE_EXPONENT: int = -8
MAX_ALLOWED_RATE_EXPONENT: int = 4
MIN_ALLOWED_DURATION_EXPONENT: int = -6
MAX_ALLOWED_DURATION_EXPONENT: int = 4


# ------------------------------------------------------------------------------
# Controlled Domain Exceptions (Phase 5.1A — Never Leak Raw InvalidOperation)
# ------------------------------------------------------------------------------


class FinancialCalculationError(ValueError):
    """Base controlled domain error for financial numerical safety and precision violations."""

    error_code: str = "financial_calculation_error"


class FinancialPrecisionError(FinancialCalculationError):
    """Raised when a monetary input exceeds the active currency's supported minor-unit precision."""

    error_code: str = "unsupported_monetary_precision"


class FinancialNumericalBoundsError(FinancialCalculationError):
    """Raised when a calculation's intermediate or final magnitude exceeds safe numerical bounds."""

    error_code: str = "numerical_bounds_exceeded"


# ------------------------------------------------------------------------------
# Strict Input Parsing, Fixed-Point Normalization & Precision Helpers
# ------------------------------------------------------------------------------


def monetary_quantum_for_decimals(minor_unit_decimals: int = DEFAULT_MONETARY_DECIMALS) -> Decimal:
    """Return the exact Decimal quantum (`1`, `0.01`, or `0.001`) for supported minor units."""
    if minor_unit_decimals not in SUPPORTED_MONETARY_DECIMALS:
        raise ValueError(
            f"Unsupported minor_unit_decimals={minor_unit_decimals}. "
            f"Supported values: {sorted(SUPPORTED_MONETARY_DECIMALS)}."
        )
    if minor_unit_decimals == 0:
        return Decimal("1")
    return Decimal("1").scaleb(-minor_unit_decimals)


def get_rounding_convention_description(
    minor_unit_decimals: int = DEFAULT_MONETARY_DECIMALS,
) -> str:
    """Return the documented rounding convention string for a given minor-unit precision."""
    if minor_unit_decimals == DEFAULT_MONETARY_DECIMALS:
        return ROUNDING_CONVENTION_DESCRIPTION
    quantum = monetary_quantum_for_decimals(minor_unit_decimals)
    unit_word = "decimal place" if minor_unit_decimals == 1 else "decimal places"
    return (
        f"Intermediate calculations use {INTERNAL_DECIMAL_PRECISION}-digit Decimal precision "
        f"without premature rounding; monetary outputs are rounded to {minor_unit_decimals} "
        f"{unit_word} ({format_decimal_fixed(quantum)}) using ROUND_HALF_UP."
    )


def format_decimal_fixed(value: Decimal) -> str:
    """Serialize any finite Decimal as a bounded fixed-point string (never scientific notation)."""
    if not value.is_finite():
        raise ValueError("Cannot format a non-finite Decimal value.")
    normalized = Decimal("0") if value == 0 else value
    # Preserve explicit fractional zeros for fixed-point Decimals (e.g. `0.00`, `5.0000`),
    # while expanding positive-exponent scientific Decimals (`1E+3` -> `1000`, `0E-2` -> `0.00`).
    if normalized == 0:
        exp = value.as_tuple().exponent
        if isinstance(exp, int) and exp < 0:
            return format(Decimal("0").scaleb(exp), "f")
        return "0"
    return format(normalized, "f")


def normalize_fixed_decimal(value: Decimal) -> Decimal:
    """Convert a finite Decimal into a non-scientific fixed-point Decimal preserving exact value."""
    if not value.is_finite():
        raise ValueError("Non-finite values (NaN, Infinity, -Infinity) are not allowed.")
    if value == 0:
        exp = value.as_tuple().exponent
        if isinstance(exp, int) and exp < 0 and exp >= -MAX_RATE_DECIMAL_PLACES:
            return Decimal("0").scaleb(exp)
        return Decimal("0")
    # Convert positive-exponent scientific values (`1E+3`) or unnormalized tails cleanly to fixed-point.
    fixed_str = format(value, "f")
    return Decimal(fixed_str)


def _count_effective_fractional_places(value: Decimal) -> int:
    """Count significant (non-trailing-zero) digits after the decimal point."""
    if value == 0:
        return 0
    normalized = value.normalize()
    exp = normalized.as_tuple().exponent
    if isinstance(exp, int) and exp < 0:
        return -exp
    return 0


def parse_exact_decimal(raw_value: Any) -> Decimal:
    """Validate and convert `Decimal`, `int`, or numeric `str` to a finite fixed-point `Decimal`.

    Explicitly rejects binary `float`, `bool`, non-finite values, and oversized strings
    so IEEE-754 artifacts and unbounded scientific exponents can never enter financial math.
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
        if abs(raw_value) > 10**30:
            raise ValueError("Integer input magnitude exceeds supported numerical limits.")
        parsed_decimal = Decimal(raw_value)
    elif isinstance(raw_value, str):
        cleaned_text = raw_value.strip()
        if not cleaned_text:
            raise ValueError("Numeric string input cannot be empty.")
        if len(cleaned_text) > MAX_RAW_NUMERIC_STRING_LENGTH:
            raise ValueError(
                f"Numeric input exceeds maximum allowed length of {MAX_RAW_NUMERIC_STRING_LENGTH} characters."
            )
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

    if parsed_decimal != 0:
        adjusted_exp = parsed_decimal.adjusted()
        if adjusted_exp < MIN_ALLOWED_MONETARY_EXPONENT or adjusted_exp > MAX_ALLOWED_MONETARY_EXPONENT:
            raise ValueError(
                f"Numeric input '{raw_value}' has an unsupported exponent (10^{adjusted_exp}); "
                "use a standard fixed-point financial value."
            )

    return normalize_fixed_decimal(parsed_decimal)


def parse_exact_money_decimal(raw_value: Any) -> Decimal:
    """Parse a monetary Decimal with strict exponent and max-currency-minor-unit bounds (<= 3dp)."""
    parsed = parse_exact_decimal(raw_value)
    frac_places = _count_effective_fractional_places(parsed)
    if frac_places > MAX_SUPPORTED_MONETARY_DECIMALS:
        raise FinancialPrecisionError(
            f"Monetary input '{format_decimal_fixed(parsed)}' has {frac_places} decimal places, "
            f"exceeding the maximum supported currency minor-unit precision of "
            f"{MAX_SUPPORTED_MONETARY_DECIMALS} decimal places."
        )
    return parsed


def parse_exact_rate_decimal(raw_value: Any) -> Decimal:
    """Parse an annual percentage rate Decimal (allows up to 8 fractional decimal places)."""
    parsed = parse_exact_decimal(raw_value)
    if parsed != 0:
        adjusted_exp = parsed.adjusted()
        if adjusted_exp < MIN_ALLOWED_RATE_EXPONENT or adjusted_exp > MAX_ALLOWED_RATE_EXPONENT:
            raise ValueError(
                f"Interest rate '{format_decimal_fixed(parsed)}' has an unsupported exponent."
            )
    frac_places = _count_effective_fractional_places(parsed)
    if frac_places > MAX_RATE_DECIMAL_PLACES:
        raise ValueError(
            f"Interest rate '{format_decimal_fixed(parsed)}' exceeds the maximum supported "
            f"precision of {MAX_RATE_DECIMAL_PLACES} decimal places."
        )
    return parsed


def parse_exact_duration_decimal(raw_value: Any) -> Decimal:
    """Parse a fractional duration Decimal such as years or coverage months (up to 6 decimal places)."""
    parsed = parse_exact_decimal(raw_value)
    if parsed != 0:
        adjusted_exp = parsed.adjusted()
        if adjusted_exp < MIN_ALLOWED_DURATION_EXPONENT or adjusted_exp > MAX_ALLOWED_DURATION_EXPONENT:
            raise ValueError(
                f"Duration '{format_decimal_fixed(parsed)}' has an unsupported exponent."
            )
    frac_places = _count_effective_fractional_places(parsed)
    if frac_places > MAX_DURATION_DECIMAL_PLACES:
        raise ValueError(
            f"Duration '{format_decimal_fixed(parsed)}' exceeds the maximum supported "
            f"precision of {MAX_DURATION_DECIMAL_PLACES} decimal places."
        )
    return parsed


def validate_monetary_input_precision(
    value: Decimal | None,
    *,
    field_name: str,
    minor_unit_decimals: int = DEFAULT_MONETARY_DECIMALS,
    currency_code: str | None = None,
) -> None:
    """Verify a monetary input does not carry non-zero digits beyond `minor_unit_decimals`.

    Eliminates sub-minor-unit display paradoxes (such as `100.004` rendering as `100.00`
    while `100.004 * 6 = 600.02`) without silently modifying user-supplied inputs.
    """
    if value is None:
        return
    quantum = monetary_quantum_for_decimals(minor_unit_decimals)
    if value % quantum != 0:
        currency_suffix = f" for {currency_code}" if currency_code else ""
        unit_word = "decimal place" if minor_unit_decimals == 1 else "decimal places"
        raise FinancialPrecisionError(
            f"Monetary input '{field_name}' ({format_decimal_fixed(value)}) exceeds the supported "
            f"precision of {minor_unit_decimals} {unit_word}{currency_suffix} "
            f"(minor unit {format_decimal_fixed(quantum)}). Please provide an amount rounded to "
            f"at most {minor_unit_decimals} {unit_word}."
        )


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


def quantize_money(
    value: Decimal,
    *,
    minor_unit_decimals: int = DEFAULT_MONETARY_DECIMALS,
) -> Decimal:
    """Safely bound and round a finite Decimal monetary value using ROUND_HALF_UP.

    Enforces `MAX_OUTPUT_MONETARY_AMOUNT` (`10^24`) BEFORE calling `Decimal.quantize()`
    so extreme compounding inputs produce a controlled `FinancialNumericalBoundsError`
    instead of an unhandled `decimal.InvalidOperation`.
    """
    if not value.is_finite():
        raise FinancialNumericalBoundsError("Cannot round a non-finite monetary value.")

    if abs(value) > MAX_OUTPUT_MONETARY_AMOUNT:
        raise FinancialNumericalBoundsError(
            "Calculated monetary output exceeds the maximum supported magnitude "
            "(1,000,000,000,000,000,000,000,000). Use a smaller principal, lower rate, or shorter horizon."
        )

    quantum = monetary_quantum_for_decimals(minor_unit_decimals)
    try:
        with localcontext() as decimal_context:
            decimal_context.prec = INTERNAL_DECIMAL_PRECISION
            rounded_value = value.quantize(quantum, rounding=MONETARY_ROUNDING_MODE)
    except (InvalidOperation, Overflow):
        raise FinancialNumericalBoundsError(
            "Calculated monetary output exceeded internal Decimal quantization limits."
        ) from None

    # Normalize negative zero (-0.00 / -0) to canonical positive zero with matching scale.
    if rounded_value == 0:
        return Decimal("0").quantize(quantum)
    return rounded_value


def quantize_months_output(value: Decimal) -> Decimal:
    """Safely bound and round a computed timeline in months to 2 decimal places."""
    if not value.is_finite():
        raise FinancialNumericalBoundsError("Cannot round a non-finite duration value.")
    if value < 0 or value > MAX_ESTIMATED_MONTHS_OUTPUT:
        raise FinancialNumericalBoundsError(
            f"Calculated timeline exceeds the maximum supported bound of "
            f"{format_decimal_fixed(MAX_ESTIMATED_MONTHS_OUTPUT)} months (10,000 years)."
        )
    try:
        with localcontext() as decimal_context:
            decimal_context.prec = INTERNAL_DECIMAL_PRECISION
            rounded_months = value.quantize(
                MONTHS_OUTPUT_QUANTUM, rounding=MONETARY_ROUNDING_MODE
            )
    except (InvalidOperation, Overflow):
        raise FinancialNumericalBoundsError(
            "Calculated timeline exceeded internal Decimal quantization limits."
        ) from None
    return Decimal("0.00") if rounded_months == 0 else rounded_months


def quantize_rate_percent(value: Decimal) -> Decimal:
    """Round an interest rate percentage to 4 decimal places using ROUND_HALF_UP."""
    if not value.is_finite():
        raise FinancialNumericalBoundsError("Cannot round a non-finite interest rate.")
    try:
        with localcontext() as decimal_context:
            decimal_context.prec = INTERNAL_DECIMAL_PRECISION
            rounded_rate = value.quantize(RATE_QUANTUM, rounding=MONETARY_ROUNDING_MODE)
    except (InvalidOperation, Overflow):
        raise FinancialNumericalBoundsError(
            "Calculated interest rate exceeded internal Decimal quantization limits."
        ) from None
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

    try:
        with localcontext() as decimal_context:
            decimal_context.prec = INTERNAL_DECIMAL_PRECISION
            nominal_decimal_rate = nominal_annual_rate_percent / Decimal("100")
            periodic_rate = nominal_decimal_rate / Decimal(periods_per_year)
            effective_rate = ((Decimal("1") + periodic_rate) ** periods_per_year) - Decimal("1")
            return quantize_rate_percent(effective_rate * Decimal("100"))
    except (InvalidOperation, Overflow):
        raise FinancialNumericalBoundsError(
            "Effective annual rate calculation exceeded internal Decimal limits."
        ) from None


# Reusable annotated Pydantic types applying quantity-specific strict parsers automatically.
ExactDecimal = Annotated[Decimal, BeforeValidator(parse_exact_decimal)]
ExactMoneyDecimal = Annotated[Decimal, BeforeValidator(parse_exact_money_decimal)]
ExactRateDecimal = Annotated[Decimal, BeforeValidator(parse_exact_rate_decimal)]
ExactDurationDecimal = Annotated[Decimal, BeforeValidator(parse_exact_duration_decimal)]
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

    principal: ExactMoneyDecimal = Field(
        ...,
        ge=Decimal("0"),
        le=MAX_MONETARY_AMOUNT,
        description="Initial principal amount (>= 0, <= 1,000,000,000,000; currency-agnostic).",
    )
    nominal_annual_rate_percent: ExactRateDecimal = Field(
        ...,
        ge=Decimal("0"),
        le=MAX_ANNUAL_RATE_PERCENT,
        description="Nominal annual interest rate expressed as a percentage (e.g., 5 for 5%).",
    )
    duration_years: ExactDurationDecimal = Field(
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

    initial_investment: ExactMoneyDecimal = Field(
        ...,
        ge=Decimal("0"),
        le=MAX_MONETARY_AMOUNT,
        description="Initial lump-sum amount invested at month 0 (>= 0).",
    )
    monthly_contribution: ExactMoneyDecimal = Field(
        ...,
        ge=Decimal("0"),
        le=MAX_MONETARY_AMOUNT,
        description="Fixed contribution added each month (>= 0).",
    )
    nominal_annual_return_rate_percent: ExactRateDecimal = Field(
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

    principal: ExactMoneyDecimal = Field(
        ...,
        gt=Decimal("0"),
        le=MAX_MONETARY_AMOUNT,
        description="Loan principal borrowed (> 0, <= 1,000,000,000,000).",
    )
    nominal_annual_rate_percent: ExactRateDecimal = Field(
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
        description="Fixed monthly installment rounded to active minor-unit precision (ROUND_HALF_UP).",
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

    essential_monthly_expenses: ExactMoneyDecimal = Field(
        ...,
        gt=Decimal("0"),
        le=MAX_MONETARY_AMOUNT,
        description="Essential monthly living expenses (> 0).",
    )
    target_months: ExactDurationDecimal = Field(
        ...,
        gt=Decimal("0"),
        le=MAX_EMERGENCY_COVERAGE_MONTHS,
        description="Desired coverage duration in months (> 0, <= 120).",
    )
    existing_savings: ExactMoneyDecimal = Field(
        default=Decimal("0"),
        ge=Decimal("0"),
        le=MAX_MONETARY_AMOUNT,
        description="Existing dedicated emergency savings (>= 0).",
    )
    monthly_savings_contribution: ExactMoneyDecimal | None = Field(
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

    target_amount: ExactMoneyDecimal = Field(
        ...,
        gt=Decimal("0"),
        le=MAX_MONETARY_AMOUNT,
        description="Desired future savings target amount (> 0).",
    )
    existing_savings: ExactMoneyDecimal = Field(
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
    nominal_annual_return_rate_percent: ExactRateDecimal = Field(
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
