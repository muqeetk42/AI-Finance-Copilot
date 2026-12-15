"""Pydantic schemas and strict monetary/currency validation for Phase 6.2 profiles and goals."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
import re
from typing import Any, Literal
import uuid

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.finance.currency import SUPPORTED_CURRENCIES
from app.finance.models import (
    DEFAULT_MONETARY_DECIMALS,
    FinancialCalculationError,
    MAX_MONETARY_AMOUNT,
    format_decimal_fixed,
    parse_exact_money_decimal,
    quantize_money,
    validate_monetary_input_precision,
)

RiskPreferenceLiteral = Literal["conservative", "moderate", "growth"]
OnboardingStatusLiteral = Literal["not_started", "completed", "skipped"]
GoalCategoryLiteral = Literal[
    "emergency_fund",
    "education",
    "home_purchase",
    "retirement",
    "debt_payoff",
    "travel",
    "major_purchase",
    "other",
]
GoalStatusLiteral = Literal["active", "paused", "completed", "archived"]

ALLOWED_RISK_PREFERENCES: frozenset[str] = frozenset({"conservative", "moderate", "growth"})
ALLOWED_ONBOARDING_STATUSES: frozenset[str] = frozenset({"not_started", "completed", "skipped"})
ALLOWED_GOAL_CATEGORIES: frozenset[str] = frozenset(
    {
        "emergency_fund",
        "education",
        "home_purchase",
        "retirement",
        "debt_payoff",
        "travel",
        "major_purchase",
        "other",
    }
)
ALLOWED_GOAL_STATUSES: frozenset[str] = frozenset({"active", "paused", "completed", "archived"})

FINANCIAL_DATA_COLLECTION_DISCLOSURE: str = (
    "Your optional financial baseline and goals help personalize educational savings, "
    "emergency-fund, and goal calculations. Essential and other monthly expenses exclude "
    "monthly debt payments so debt is never double-counted. Blank fields remain unknown "
    "(never assumed to be zero). Finance Copilot never collects bank credentials, "
    "government IDs, or payment card numbers. When personalization is enabled, only the "
    "minimum relevant non-PII financial context (never your email, password, or session "
    "data) may be sent to the configured external Groq AI inference provider."
)

# Conservative detector blocking accidental entry of payment card numbers, SSNs, PAN/Aadhaar IDs, or bank routing numbers.
_SENSITIVE_ID_OR_BANK_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(?:\d[ -]*?){13,19}"),
    re.compile(r"\b\d{3}-\d{2}-\d{4}\b"),
    re.compile(r"\b\d{4}[\s-]\d{4}[\s-]\d{4}\b"),
    re.compile(r"\b[A-Z]{5}\d{4}[A-Z]\b"),
    re.compile(
        r"\b(?:iban|routing\s*number|account\s*number|card\s*number|cvv|cvc|ssn|aadhaar|passport)\b",
        re.IGNORECASE,
    ),
)

PROFILE_MONETARY_FIELD_NAMES: tuple[str, ...] = (
    "monthly_income",
    "monthly_essential_expenses",
    "monthly_other_expenses",
    "monthly_debt_payments",
    "existing_liquid_savings",
)


def minor_unit_decimals_for_currency(currency_code: str | None) -> int:
    """Resolve minor-unit decimal precision for a supported currency code (default 2)."""
    if currency_code is None:
        return DEFAULT_MONETARY_DECIMALS
    spec = SUPPORTED_CURRENCIES.get(currency_code.upper())
    return spec.minor_unit_decimals if spec is not None else DEFAULT_MONETARY_DECIMALS


def format_persisted_money(value: Decimal | None, *, currency_code: str | None) -> str | None:
    """Format a persisted SQL NUMERIC Decimal into an exact fixed-point string matching currency precision."""
    if value is None:
        return None
    decimals = minor_unit_decimals_for_currency(currency_code)
    quantized = quantize_money(value, minor_unit_decimals=decimals)
    return format_decimal_fixed(quantized)


def normalize_currency_code(raw_currency: Any) -> str | None:
    """Validate optional ISO currency against Finance Copilot's 11-currency registry."""
    if raw_currency is None:
        return None
    if not isinstance(raw_currency, str):
        raise ValueError("Currency must be a 3-letter ISO currency code string.")
    cleaned = raw_currency.strip().upper()
    if not cleaned:
        return None
    if cleaned not in SUPPORTED_CURRENCIES:
        supported_list = ", ".join(sorted(SUPPORTED_CURRENCIES))
        raise ValueError(
            f"Unsupported currency '{raw_currency}'. Supported currencies: {supported_list}."
        )
    return cleaned


def validate_safe_text_field(
    raw_value: Any,
    *,
    field_name: str,
    max_length: int,
    allow_empty_to_none: bool,
) -> str | None:
    """Trim free-text inputs and reject sensitive banking, card, or government ID numbers."""
    if raw_value is None:
        return None
    if not isinstance(raw_value, str):
        raise ValueError(f"'{field_name}' must be a string.")
    cleaned = re.sub(r"\s+", " ", raw_value.strip())
    if not cleaned:
        if allow_empty_to_none:
            return None
        raise ValueError(f"'{field_name}' cannot be empty.")
    if len(cleaned) > max_length:
        raise ValueError(f"'{field_name}' cannot exceed {max_length} characters.")
    for pattern in _SENSITIVE_ID_OR_BANK_PATTERNS:
        if pattern.search(cleaned):
            raise ValueError(
                f"'{field_name}' must not contain bank account numbers, payment card numbers, "
                "or government identification numbers."
            )
    return cleaned


def parse_optional_non_negative_money(
    raw_value: Any,
    *,
    field_name: str,
    positive_only: bool = False,
) -> Decimal | None:
    """Parse optional monetary input as exact Decimal while keeping blank/None strictly unknown."""
    if raw_value is None:
        return None
    if isinstance(raw_value, str) and not raw_value.strip():
        return None
    try:
        parsed = parse_exact_money_decimal(raw_value)
    except FinancialCalculationError as exc:
        raise ValueError(str(exc)) from exc

    if positive_only:
        if parsed <= 0:
            raise ValueError(f"'{field_name}' must be greater than zero.")
    elif parsed < 0:
        raise ValueError(f"'{field_name}' cannot be negative.")

    if parsed > MAX_MONETARY_AMOUNT:
        raise ValueError(
            f"'{field_name}' exceeds the maximum supported amount of {format_decimal_fixed(MAX_MONETARY_AMOUNT)}."
        )
    return parsed


def validate_money_against_currency(
    amount: Decimal | None,
    *,
    field_name: str,
    currency_code: str | None,
) -> None:
    """Enforce currency-specific minor-unit decimal precision on exact monetary Decimals."""
    if amount is None:
        return
    minor_decimals = minor_unit_decimals_for_currency(currency_code)
    try:
        validate_monetary_input_precision(
            amount,
            field_name=field_name,
            minor_unit_decimals=minor_decimals,
            currency_code=currency_code,
        )
    except FinancialCalculationError as exc:
        raise ValueError(str(exc)) from exc


class FinancialProfileUpdateRequest(BaseModel):
    """Validated payload for `PUT /profile` supporting explicit partial updates or null clears.

    Security boundaries:
    - Uses `extra='forbid'` so client-supplied `user_id` or unrecognized keys are rejected.
    - Rejects binary floats and sub-minor-unit monetary decimals.
    - Leaves omitted fields untouched and treats explicit `null`/empty strings as SQL NULL (unknown).
    """

    model_config = ConfigDict(extra="forbid")

    preferred_currency: str | None = Field(
        default=None,
        description="Optional ISO 4217 currency code from Finance Copilot's 11 supported currencies.",
    )
    country_or_jurisdiction: str | None = Field(
        default=None,
        description="Optional explicitly provided country or jurisdiction (never inferred from currency).",
    )
    monthly_income: Decimal | str | int | None = Field(
        default=None,
        description="Optional net/take-home monthly income as an exact Decimal string/integer (>= 0).",
    )
    monthly_essential_expenses: Decimal | str | int | None = Field(
        default=None,
        description="Optional monthly essential living expenses EXCLUDING debt payments (>= 0).",
    )
    monthly_other_expenses: Decimal | str | int | None = Field(
        default=None,
        description="Optional monthly discretionary/other expenses EXCLUDING debt payments (>= 0).",
    )
    monthly_debt_payments: Decimal | str | int | None = Field(
        default=None,
        description="Optional monthly recurring debt payments tracked separately from expenses (>= 0).",
    )
    existing_liquid_savings: Decimal | str | int | None = Field(
        default=None,
        description="Optional existing liquid emergency/cash savings (>= 0).",
    )
    risk_preference: RiskPreferenceLiteral | None = Field(
        default=None,
        description="Optional educational risk comfort level ('conservative', 'moderate', or 'growth').",
    )
    personalization_enabled: bool | None = Field(
        default=None,
        description="Explicit user opt-in consent to allow saved profile/goals in AI personalization.",
    )
    onboarding_status: OnboardingStatusLiteral | None = Field(
        default=None,
        description="Optional onboarding workflow status ('not_started', 'completed', or 'skipped').",
    )

    @field_validator("preferred_currency", mode="before")
    @classmethod
    def _validate_currency(cls, value: Any) -> str | None:
        return normalize_currency_code(value)

    @field_validator("country_or_jurisdiction", mode="before")
    @classmethod
    def _validate_country(cls, value: Any) -> str | None:
        return validate_safe_text_field(
            value,
            field_name="country_or_jurisdiction",
            max_length=64,
            allow_empty_to_none=True,
        )

    @field_validator(
        "monthly_income",
        "monthly_essential_expenses",
        "monthly_other_expenses",
        "monthly_debt_payments",
        "existing_liquid_savings",
        mode="before",
    )
    @classmethod
    def _validate_monetary_fields(cls, value: Any, info: Any) -> Decimal | None:
        return parse_optional_non_negative_money(value, field_name=str(info.field_name))

    @field_validator("onboarding_status", mode="before")
    @classmethod
    def _reject_null_onboarding_status(cls, value: Any) -> Any:
        if value is None:
            raise ValueError("'onboarding_status' cannot be null when explicitly supplied.")
        return value

    @field_validator("personalization_enabled", mode="before")
    @classmethod
    def _reject_null_personalization_flag(cls, value: Any) -> Any:
        if value is None or not isinstance(value, bool):
            raise ValueError("'personalization_enabled' must be a boolean true or false.")
        return value

    @model_validator(mode="after")
    def _validate_precision_if_currency_provided(self) -> "FinancialProfileUpdateRequest":
        """Validate monetary fields right away when `preferred_currency` is included in payload."""
        if "preferred_currency" in self.model_fields_set:
            for field_name in PROFILE_MONETARY_FIELD_NAMES:
                amount = getattr(self, field_name)
                if isinstance(amount, Decimal):
                    validate_money_against_currency(
                        amount,
                        field_name=field_name,
                        currency_code=self.preferred_currency,
                    )
        return self


class FinancialProfileResponse(BaseModel):
    """Serialized financial profile returned to the owning authenticated user."""

    model_config = ConfigDict(extra="forbid")

    user_id: uuid.UUID
    preferred_currency: str | None = None
    country_or_jurisdiction: str | None = None
    monthly_income: str | None = None
    monthly_essential_expenses: str | None = None
    monthly_other_expenses: str | None = None
    monthly_debt_payments: str | None = None
    existing_liquid_savings: str | None = None
    risk_preference: RiskPreferenceLiteral | None = None
    personalization_enabled: bool = False
    personalization_consent_at: datetime | None = None
    onboarding_status: OnboardingStatusLiteral = "not_started"
    has_profile_data: bool = False
    data_use_disclosure: str = FINANCIAL_DATA_COLLECTION_DISCLOSURE
    created_at: datetime | None = None
    updated_at: datetime | None = None


class FinancialGoalCreateRequest(BaseModel):
    """Validated payload for `POST /goals` creating an owned financial goal."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(..., min_length=1, max_length=120)
    category: GoalCategoryLiteral
    target_amount: Decimal | str | int
    currency: str = Field(..., min_length=3, max_length=3)
    current_saved_amount: Decimal | str | int | None = None
    target_date: date | None = None
    status: GoalStatusLiteral = "active"

    @field_validator("name", mode="before")
    @classmethod
    def _validate_name(cls, value: Any) -> str:
        validated = validate_safe_text_field(
            value,
            field_name="name",
            max_length=120,
            allow_empty_to_none=False,
        )
        assert validated is not None
        return validated

    @field_validator("currency", mode="before")
    @classmethod
    def _validate_currency(cls, value: Any) -> str:
        normalized = normalize_currency_code(value)
        if normalized is None:
            raise ValueError("'currency' is required for a financial goal.")
        return normalized

    @field_validator("target_amount", mode="before")
    @classmethod
    def _validate_target(cls, value: Any) -> Decimal:
        parsed = parse_optional_non_negative_money(
            value,
            field_name="target_amount",
            positive_only=True,
        )
        if parsed is None:
            raise ValueError("'target_amount' is required and must be greater than zero.")
        return parsed

    @field_validator("current_saved_amount", mode="before")
    @classmethod
    def _validate_current_saved(cls, value: Any) -> Decimal | None:
        return parse_optional_non_negative_money(value, field_name="current_saved_amount")

    @field_validator("target_date")
    @classmethod
    def _validate_target_date_range(cls, value: date | None) -> date | None:
        if value is not None and (value.year < 2000 or value.year > 2150):
            raise ValueError("'target_date' must fall between years 2000 and 2150.")
        return value

    @model_validator(mode="after")
    def _validate_currency_precision(self) -> "FinancialGoalCreateRequest":
        assert isinstance(self.target_amount, Decimal)
        validate_money_against_currency(
            self.target_amount,
            field_name="target_amount",
            currency_code=self.currency,
        )
        if isinstance(self.current_saved_amount, Decimal):
            validate_money_against_currency(
                self.current_saved_amount,
                field_name="current_saved_amount",
                currency_code=self.currency,
            )
        return self


class FinancialGoalUpdateRequest(BaseModel):
    """Validated payload for `PATCH /goals/{goal_id}`."""

    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=120)
    category: GoalCategoryLiteral | None = None
    target_amount: Decimal | str | int | None = None
    currency: str | None = Field(default=None, min_length=3, max_length=3)
    current_saved_amount: Decimal | str | int | None = None
    target_date: date | None = None
    status: GoalStatusLiteral | None = None

    @field_validator("name", mode="before")
    @classmethod
    def _validate_name(cls, value: Any) -> str:
        validated = validate_safe_text_field(
            value,
            field_name="name",
            max_length=120,
            allow_empty_to_none=False,
        )
        assert validated is not None
        return validated

    @field_validator("currency", mode="before")
    @classmethod
    def _validate_currency(cls, value: Any) -> str:
        normalized = normalize_currency_code(value)
        if normalized is None:
            raise ValueError("'currency' cannot be null or blank.")
        return normalized

    @field_validator("target_amount", mode="before")
    @classmethod
    def _validate_target(cls, value: Any) -> Decimal:
        parsed = parse_optional_non_negative_money(
            value,
            field_name="target_amount",
            positive_only=True,
        )
        if parsed is None:
            raise ValueError("'target_amount' cannot be null and must be greater than zero.")
        return parsed

    @field_validator("current_saved_amount", mode="before")
    @classmethod
    def _validate_current_saved(cls, value: Any) -> Decimal | None:
        return parse_optional_non_negative_money(value, field_name="current_saved_amount")

    @field_validator("category", "status", mode="before")
    @classmethod
    def _reject_null_required_enums(cls, value: Any, info: Any) -> Any:
        if value is None:
            raise ValueError(f"'{info.field_name}' cannot be null.")
        return value

    @field_validator("target_date")
    @classmethod
    def _validate_target_date_range(cls, value: date | None) -> date | None:
        if value is not None and (value.year < 2000 or value.year > 2150):
            raise ValueError("'target_date' must fall between years 2000 and 2150.")
        return value


class FinancialGoalResponse(BaseModel):
    """Serialized financial goal returned to its owner."""

    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    user_id: uuid.UUID
    name: str
    category: GoalCategoryLiteral
    target_amount: str
    currency: str
    current_saved_amount: str | None = None
    target_date: date | None = None
    status: GoalStatusLiteral
    created_at: datetime
    updated_at: datetime


class FinancialGoalListResponse(BaseModel):
    """List envelope returned by `GET /goals`."""

    model_config = ConfigDict(extra="forbid")

    goals: list[FinancialGoalResponse]
