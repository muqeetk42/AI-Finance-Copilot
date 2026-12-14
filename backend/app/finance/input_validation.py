"""Deterministic financial input validation boundary (Phase 5.1C).

Compares LLM-extracted calculator arguments against explicit, reliably interpretable
numeric signals in the active user request and permitted same-topic prior user turns
BEFORE deterministic calculator execution.

Design Guarantees (Section 11):
- Zero LLM calls, zero external NLP frameworks, zero hardcoded benchmark prompts.
- Handles Indian (`1,00,000`) and Western (`1,000,000`) comma grouping, `lakh` (`1e5`),
  `crore` (`1e7`), `k`/`thousand` (`1e3`), `million` (`1e6`), `billion` (`1e9`),
  annual percentage rates, months vs. years (including common English number words
  such as `"five years"` -> `60` months), explicit initial vs. monthly contribution
  and existing vs. target savings anchors, explicit contribution timing, and
  ambiguous numerical alternatives.
- Explicitly distinguishes:
  * `verified_explicit` — matched an explicit user-stated value
  * `disclosed_default` — omitted optional field using a documented default
  * `unverified_or_ambiguous` — no reliable deterministic anchor found in prose
  * `conflicting` — clearly contradicts an explicit user input (blocks calculation!)
- Never claims universal natural-language verification: only blocks clear, high-confidence
  contradictions or explicit numerical ambiguity so valid paraphrases are never broken.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from decimal import Decimal, InvalidOperation
from enum import Enum
import re
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.finance.models import format_decimal_fixed


class InputVerificationStatus(str, Enum):
    """Per-field deterministic comparison status between extracted args and user text."""

    VERIFIED_EXPLICIT = "verified_explicit"
    DISCLOSED_DEFAULT = "disclosed_default"
    UNVERIFIED_OR_AMBIGUOUS = "unverified_or_ambiguous"
    CONFLICTING = "conflicting"


class FieldValidationRecord(BaseModel):
    """Structured provenance record for one validated calculator parameter."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    field_name: str
    extracted_value: str
    status: InputVerificationStatus
    detail: str | None = None


class FinancialInputValidationReport(BaseModel):
    """Aggregate deterministic validation outcome prior to calculator execution."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    is_valid_to_execute: bool = Field(
        ...,
        description="False when a clear contradiction or ambiguous numeric alternative blocks execution.",
    )
    error_code: str | None = Field(
        default=None,
        description="Machine-readable error code ('input_contradiction' or 'ambiguous_input_values') when blocked.",
    )
    summary_message: str | None = Field(
        default=None,
        description="Clean user-facing explanation when execution is blocked for clarification.",
    )
    verified_explicit_fields: list[str] = Field(default_factory=list)
    disclosed_default_fields: list[str] = Field(default_factory=list)
    unverified_fields: list[str] = Field(default_factory=list)
    conflicting_fields: list[dict[str, str]] = Field(default_factory=list)
    field_records: list[FieldValidationRecord] = Field(default_factory=list)


# ------------------------------------------------------------------------------
# Exact Number / Magnitude / Word-Number Parsing Helpers
# ------------------------------------------------------------------------------

_WORD_NUMBERS: dict[str, Decimal] = {
    "zero": Decimal("0"),
    "one": Decimal("1"),
    "two": Decimal("2"),
    "three": Decimal("3"),
    "four": Decimal("4"),
    "five": Decimal("5"),
    "six": Decimal("6"),
    "seven": Decimal("7"),
    "eight": Decimal("8"),
    "nine": Decimal("9"),
    "ten": Decimal("10"),
    "eleven": Decimal("11"),
    "twelve": Decimal("12"),
    "fifteen": Decimal("15"),
    "eighteen": Decimal("18"),
    "twenty": Decimal("20"),
    "twenty-four": Decimal("24"),
    "twenty four": Decimal("24"),
    "twenty-five": Decimal("25"),
    "twenty five": Decimal("25"),
    "thirty": Decimal("30"),
    "thirty-six": Decimal("36"),
    "thirty six": Decimal("36"),
    "forty": Decimal("40"),
    "forty-eight": Decimal("48"),
    "forty eight": Decimal("48"),
    "fifty": Decimal("50"),
    "sixty": Decimal("60"),
}

_MAGNITUDE_MULTIPLIERS: dict[str, Decimal] = {
    "k": Decimal("1000"),
    "thousand": Decimal("1000"),
    "lakh": Decimal("100000"),
    "lakhs": Decimal("100000"),
    "lac": Decimal("100000"),
    "lacs": Decimal("100000"),
    "million": Decimal("1000000"),
    "mn": Decimal("1000000"),
    "crore": Decimal("10000000"),
    "crores": Decimal("10000000"),
    "cr": Decimal("10000000"),
    "billion": Decimal("1000000000"),
    "bn": Decimal("1000000000"),
}

_NUMBER_TOKEN = r"\d(?:[\d,]*\d)?(?:\.\d+)?"
_UNIT_TOKEN = r"(?:lakh|lakhs|lac|lacs|crore|crores|cr|million|mn|billion|bn|thousand|k)\b"

# Matches numbers with optional currency prefix and optional scale suffix (supports both
# Western 1,000,000 and Indian 1,00,000 comma grouping cleanly).
_GENERAL_NUMBER_WITH_UNIT_PATTERN = re.compile(
    rf"(?P<num>{_NUMBER_TOKEN})(?:\s*(?P<unit>{_UNIT_TOKEN}))?",
    re.IGNORECASE,
)

# Percentage rates (excludes currency-prefixed numbers; includes "zero interest" / "0%").
_RATE_PATTERN = re.compile(
    rf"(?P<num>{_NUMBER_TOKEN})\s*(?:%(?!\w)|\b(?:percent|per\s*cent|p\.a\.|apr)\b)",
    re.IGNORECASE,
)
_ZERO_RATE_WORD_PATTERN = re.compile(
    r"\b(?:zero|no)\s+(?:interest|return|apr|rate)\b|\binterest[- ]?free\b",
    re.IGNORECASE,
)

# Duration patterns supporting both numeric and English word counts (e.g., "five years", "36 months").
_WORD_NUM_REGEX = "|".join(
    sorted((re.escape(k) for k in _WORD_NUMBERS), key=len, reverse=True)
)
_YEARS_DURATION_PATTERN = re.compile(
    rf"(?:(?P<num>{_NUMBER_TOKEN})|\b(?P<word>{_WORD_NUM_REGEX})\b)[\s-]*(?:years?|yrs?)\b",
    re.IGNORECASE,
)
_MONTHS_DURATION_PATTERN = re.compile(
    rf"(?:(?P<num>{_NUMBER_TOKEN})|\b(?P<word>{_WORD_NUM_REGEX})\b)[\s-]*(?:months?|mos?)\b",
    re.IGNORECASE,
)

# Role-specific monetary anchor patterns (high-confidence cues only — never broad guesswork).
_CURR_PREFIX = r"(?:(?:US|CA|AU|CN|JP|CAD|AUD|USD|INR|EUR|GBP|JPY|CNY|RMB|KRW|KWD|BHD|Rs\.?|KD|BD)\s*)?(?:[$₹€£¥₩]\s*)?"
_AMT_CAPTURE = rf"{_CURR_PREFIX}(?P<num>{_NUMBER_TOKEN})(?:\s*(?P<unit>{_UNIT_TOKEN}))?"
_ASSIGN_CONNECTOR = r"(?:of|is|are|to|now|(?:increased|decreased|changed|raised|lowered|updated|revised|adjusted|bumped|cut)\s+to)"

_INITIAL_INVESTMENT_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(rf"\b(?:initial\s+(?:investment|principal|deposit|lump\s+sum)|start(?:ing)?\s+with|lump\s+sum)\s+(?:{_ASSIGN_CONNECTOR}\s+)?{_AMT_CAPTURE}", re.IGNORECASE),
    re.compile(rf"{_AMT_CAPTURE}\s+(?:initially|upfront|initial\s+investment|to\s+start)\b", re.IGNORECASE),
)
_MONTHLY_CONTRIBUTION_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(rf"\b(?:monthly\s+(?:contribution|investment|deposit|addition|sip|savings?)|contribute|investing|invest|adding|add|putting|put|saving|save)\s+(?:{_ASSIGN_CONNECTOR}\s+)?{_AMT_CAPTURE}\s+(?:(?:at\s+the\s+(?:end|beginning|start)\s+of\s+)?(?:every|each|per|a)\s+month|monthly)\b", re.IGNORECASE),
    re.compile(rf"\bmonthly\s+(?:contribution|investment|deposit|addition|sip|savings?)\s+{_ASSIGN_CONNECTOR}\s+{_AMT_CAPTURE}", re.IGNORECASE),
    re.compile(rf"{_AMT_CAPTURE}\s+(?:monthly|(?:at\s+the\s+(?:end|beginning|start)\s+of\s+)?(?:every|each|per|a)\s+month)\b", re.IGNORECASE),
)
_EXISTING_SAVINGS_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(rf"\b(?:existing|current|starting)\s+(?:emergency\s+)?savings?\s+{_ASSIGN_CONNECTOR}\s+{_AMT_CAPTURE}", re.IGNORECASE),
    re.compile(rf"\b(?:already\s+have|currently\s+have|have)\s+{_AMT_CAPTURE}\s+saved\b", re.IGNORECASE),
    re.compile(rf"{_AMT_CAPTURE}\s+(?:already\s+saved|currently\s+saved|existing\s+savings?|in\s+savings?)\b", re.IGNORECASE),
)
_TARGET_AMOUNT_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(rf"\b(?:target\s+(?:amount|savings?|goal)|savings?\s+goal|goal|reach(?:\s+a\s+(?:goal|target))?)\s+{_ASSIGN_CONNECTOR}\s+{_AMT_CAPTURE}", re.IGNORECASE),
    re.compile(rf"\bsave\s+{_AMT_CAPTURE}\s+(?:in|over|within)\b", re.IGNORECASE),
)
_MONTHLY_EXPENSES_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(rf"\b(?:essential\s+)?monthly\s+(?:living\s+)?expenses?\s+{_ASSIGN_CONNECTOR}\s+{_AMT_CAPTURE}", re.IGNORECASE),
    re.compile(rf"{_AMT_CAPTURE}\s+(?:in\s+)?(?:essential\s+)?monthly\s+(?:living\s+)?expenses?\b", re.IGNORECASE),
)

# Explicit contribution timing markers.
_BEGINNING_TIMING_PATTERN = re.compile(
    r"\b(?:beginning\s+of\s+(?:each|every|the)\s+month|start\s+of\s+(?:each|every|the)\s+month|annuity\s+due)\b",
    re.IGNORECASE,
)
_END_TIMING_PATTERN = re.compile(
    r"\b(?:end\s+of\s+(?:each|every|the)\s+month|ordinary\s+annuity)\b",
    re.IGNORECASE,
)

# Explicit ambiguous numerical alternatives (e.g., "8% or 12%", "3 or 5 years", "$500 or $1,000").
_AMBIGUOUS_ALTERNATIVES_PATTERN = re.compile(
    r"(?:\b\d+(?:\.\d+)?\s*%\s+or\s+\d+(?:\.\d+)?\s*%|\b(?:for\s+)?\d+\s+or\s+\d+\s*(?:years?|yrs?|months?|mos?)\b|"
    r"(?:[$₹€£¥₩]|(?:USD|INR|CAD|AUD|EUR|GBP)\s*)\d[\d,]*(?:\.\d+)?\s+or\s+(?:[$₹€£¥₩]|(?:USD|INR|CAD|AUD|EUR|GBP)\s*)?\d[\d,]*(?:\.\d+)?)",
    re.IGNORECASE,
)

# Documented optional parameter defaults across the five financial calculators.
_DOCUMENTED_OPTIONAL_DEFAULTS: dict[str, dict[str, str]] = {
    "calculate_recurring_investment": {
        "contribution_timing": "end_of_month",
    },
    "calculate_emergency_fund": {
        "existing_savings": "0",
        "monthly_savings_contribution": "None",
    },
    "calculate_savings_goal": {
        "existing_savings": "0",
        "nominal_annual_return_rate_percent": "0",
        "contribution_timing": "end_of_month",
    },
}


def _parse_scaled_number(num_str: str, unit_str: str | None = None) -> Decimal | None:
    """Parse an Indian- or Western-comma-grouped number with optional magnitude suffix into Decimal."""
    cleaned = num_str.replace(",", "").strip()
    if not cleaned:
        return None
    try:
        base = Decimal(cleaned)
    except InvalidOperation:
        return None
    if not base.is_finite():
        return None
    if unit_str:
        mult = _MAGNITUDE_MULTIPLIERS.get(unit_str.strip().lower())
        if mult is not None:
            return base * mult
    return base


def _to_decimal_safe(value: Any) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        dec = Decimal(str(value).replace(",", "").strip())
        return dec if dec.is_finite() else None
    except InvalidOperation:
        return None


def extract_explicit_monetary_values(text: str) -> set[Decimal]:
    """Extract all explicit numeric magnitudes (after lakh/crore/k/million expansion) in `text`."""
    if not text:
        return set()

    # Mask out percentage spans and explicit duration spans so e.g. "8.5%" or "36 months"
    # are not mistaken for monetary amounts when checking monetary fields!
    masked = _RATE_PATTERN.sub(" ", text)
    masked = _YEARS_DURATION_PATTERN.sub(" ", masked)
    masked = _MONTHS_DURATION_PATTERN.sub(" ", masked)

    values: set[Decimal] = set()
    for match in _GENERAL_NUMBER_WITH_UNIT_PATTERN.finditer(masked):
        parsed = _parse_scaled_number(match.group("num"), match.group("unit"))
        if parsed is not None:
            values.add(parsed)
    return values


def extract_explicit_annual_rates(text: str) -> set[Decimal]:
    """Extract explicit percentage rates (e.g., `8.5%` -> `Decimal('8.5')`, `zero interest` -> `0`)."""
    if not text:
        return set()
    rates: set[Decimal] = set()
    for match in _RATE_PATTERN.finditer(text):
        parsed = _parse_scaled_number(match.group("num"))
        if parsed is not None:
            rates.add(parsed)
    if _ZERO_RATE_WORD_PATTERN.search(text):
        rates.add(Decimal("0"))
    return rates


def extract_explicit_durations(text: str) -> tuple[set[Decimal], set[Decimal]]:
    """Return `(explicit_years_set, explicit_months_set)` including converted equivalents.

    Example: `"five years"` -> years `{5}`, months `{60}`.
             `"36 months"` -> years `{3}`, months `{36}`.
    """
    if not text:
        return set(), set()

    years_set: set[Decimal] = set()
    months_set: set[Decimal] = set()

    for match in _YEARS_DURATION_PATTERN.finditer(text):
        val = (
            _parse_scaled_number(match.group("num"))
            if match.group("num")
            else _WORD_NUMBERS.get((match.group("word") or "").strip().lower())
        )
        if val is not None and val > 0:
            years_set.add(val)
            months_set.add(val * Decimal("12"))

    for match in _MONTHS_DURATION_PATTERN.finditer(text):
        val = (
            _parse_scaled_number(match.group("num"))
            if match.group("num")
            else _WORD_NUMBERS.get((match.group("word") or "").strip().lower())
        )
        if val is not None and val > 0:
            months_set.add(val)
            # Only add exact decimal year equivalents (e.g., 36 -> 3, 18 -> 1.5, 6 -> 0.5).
            if (val * Decimal("100")) % Decimal("12") == 0:
                years_set.add(val / Decimal("12"))

    return years_set, months_set


def _extract_role_anchored_amounts(
    text: str,
    patterns: Sequence[re.Pattern[str]],
) -> set[Decimal]:
    found: set[Decimal] = set()
    for pat in patterns:
        for match in pat.finditer(text):
            val = _parse_scaled_number(match.group("num"), match.group("unit"))
            if val is not None:
                found.add(val)
    return found


def extract_explicit_contribution_timing(text: str) -> str | None:
    """Return explicit contribution timing if unambiguously stated in `text`, else None."""
    has_begin = bool(_BEGINNING_TIMING_PATTERN.search(text))
    has_end = bool(_END_TIMING_PATTERN.search(text))
    if has_begin and not has_end:
        return "beginning_of_month"
    if has_end and not has_begin:
        return "end_of_month"
    return None


def _decimal_in_set(target: Decimal, candidates: set[Decimal]) -> bool:
    return any(target == cand for cand in candidates)


def validate_extracted_tool_arguments(
    *,
    tool_name: str,
    raw_arguments: Mapping[str, Any],
    validated_arguments: Mapping[str, Any],
    current_user_message: str,
    same_topic_prior_user_texts: Sequence[str] = (),
) -> FinancialInputValidationReport:
    """Independently cross-check LLM-extracted arguments against explicit user-stated values.

    Only blocks execution when an extracted argument clearly contradicts an explicit,
    unambiguous value in `current_user_message` / `same_topic_prior_user_texts` or
    when explicit ambiguous numerical alternatives exist in the active prompt.
    """
    current_text = current_user_message.strip()
    combined_text = " ".join([*same_topic_prior_user_texts, current_text]).strip()

    # 1. Explicit ambiguous numerical alternatives in the active prompt -> request clarification.
    if _AMBIGUOUS_ALTERNATIVES_PATTERN.search(current_text):
        return FinancialInputValidationReport(
            is_valid_to_execute=False,
            error_code="ambiguous_input_values",
            summary_message=(
                "Your request includes multiple alternative numerical inputs (for example, two "
                "different rates, durations, or amounts). Please specify one concrete scenario "
                "so Finance Copilot does not guess which figure to calculate."
            ),
            conflicting_fields=[
                {
                    "field": "__prompt__",
                    "message": "Detected alternative numerical values in user prompt.",
                }
            ],
        )

    # Extract explicit signals from current turn (override authority) and combined same-topic context.
    curr_money = extract_explicit_monetary_values(current_text)
    all_money = extract_explicit_monetary_values(combined_text)
    curr_rates = extract_explicit_annual_rates(current_text)
    all_rates = extract_explicit_annual_rates(combined_text)
    curr_years, curr_months = extract_explicit_durations(current_text)
    all_years, all_months = extract_explicit_durations(combined_text)

    # Role-anchored monetary amounts: track current-turn anchors separately from prior-turn anchors
    # so a follow-up update in `current_text` (e.g. "make it $450 instead") is never blocked by Turn 1!
    curr_init = _extract_role_anchored_amounts(current_text, _INITIAL_INVESTMENT_PATTERNS)
    prior_init = _extract_role_anchored_amounts(combined_text, _INITIAL_INVESTMENT_PATTERNS)
    curr_monthly = _extract_role_anchored_amounts(current_text, _MONTHLY_CONTRIBUTION_PATTERNS)
    prior_monthly = _extract_role_anchored_amounts(combined_text, _MONTHLY_CONTRIBUTION_PATTERNS)
    curr_existing = _extract_role_anchored_amounts(current_text, _EXISTING_SAVINGS_PATTERNS)
    prior_existing = _extract_role_anchored_amounts(combined_text, _EXISTING_SAVINGS_PATTERNS)
    curr_target = _extract_role_anchored_amounts(current_text, _TARGET_AMOUNT_PATTERNS)
    prior_target = _extract_role_anchored_amounts(combined_text, _TARGET_AMOUNT_PATTERNS)
    curr_expense = _extract_role_anchored_amounts(current_text, _MONTHLY_EXPENSES_PATTERNS)
    prior_expense = _extract_role_anchored_amounts(combined_text, _MONTHLY_EXPENSES_PATTERNS)

    explicit_timing = extract_explicit_contribution_timing(current_text) or (
        extract_explicit_contribution_timing(combined_text)
    )

    defaults_for_tool = _DOCUMENTED_OPTIONAL_DEFAULTS.get(tool_name, {})

    verified_fields: list[str] = []
    default_fields: list[str] = []
    unverified_fields: list[str] = []
    conflicting_fields: list[dict[str, str]] = []
    field_records: list[FieldValidationRecord] = []

    def _record(
        field_name: str,
        raw_val: Any,
        status: InputVerificationStatus,
        detail: str | None = None,
    ) -> None:
        val_str = format_decimal_fixed(raw_val) if isinstance(raw_val, Decimal) else str(raw_val)
        field_records.append(
            FieldValidationRecord(
                field_name=field_name,
                extracted_value=val_str,
                status=status,
                detail=detail,
            )
        )
        if status == InputVerificationStatus.VERIFIED_EXPLICIT:
            verified_fields.append(field_name)
        elif status == InputVerificationStatus.DISCLOSED_DEFAULT:
            default_fields.append(field_name)
        elif status == InputVerificationStatus.UNVERIFIED_OR_AMBIGUOUS:
            unverified_fields.append(field_name)
        elif status == InputVerificationStatus.CONFLICTING:
            conflicting_fields.append(
                {"field": field_name, "message": detail or f"Extracted '{val_str}' contradicts user input."}
            )

    def _check_money_field(
        field_name: str,
        curr_role_anchors: set[Decimal] | None = None,
        prior_role_anchors: set[Decimal] | None = None,
        is_optional_zero_default: bool = False,
    ) -> None:
        val = _to_decimal_safe(validated_arguments.get(field_name))
        was_explicitly_supplied = field_name in raw_arguments and raw_arguments.get(field_name) is not None
        active_anchors = curr_role_anchors if curr_role_anchors else prior_role_anchors
        anchor_is_from_prior_only = bool(not curr_role_anchors and prior_role_anchors)

        if val is None:
            if field_name in defaults_for_tool:
                _record(field_name, "None", InputVerificationStatus.DISCLOSED_DEFAULT, "Optional parameter omitted.")
            return

        # Optional zero default (e.g., existing_savings=0 when user didn't mention existing savings).
        if is_optional_zero_default and val == 0 and (not was_explicitly_supplied or not (active_anchors or set())):
            if not (active_anchors and not _decimal_in_set(val, active_anchors)):
                _record(
                    field_name,
                    val,
                    InputVerificationStatus.DISCLOSED_DEFAULT,
                    "Defaulted to 0 because no starting amount was stated.",
                )
                return

        # Check unambiguous role anchor first (catches swapped initial_investment vs monthly_contribution
        # and swapped existing_savings vs target_amount!).
        if active_anchors:
            if _decimal_in_set(val, active_anchors):
                _record(field_name, val, InputVerificationStatus.VERIFIED_EXPLICIT, "Matched role-anchored user amount.")
            elif anchor_is_from_prior_only and _decimal_in_set(val, curr_money):
                # Current follow-up turn explicitly introduced a new monetary value overriding Turn 1!
                _record(field_name, val, InputVerificationStatus.VERIFIED_EXPLICIT, "Matched follow-up override amount from current turn.")
            else:
                expected_str = ", ".join(format_decimal_fixed(x) for x in sorted(active_anchors))
                _record(
                    field_name,
                    val,
                    InputVerificationStatus.CONFLICTING,
                    f"Extracted {field_name}={format_decimal_fixed(val)}, but user text explicitly stated {expected_str} for this role.",
                )
            return

        # General monetary pool check: if user stated explicit monetary number(s), extracted
        # monetary value must match one of them (catches e.g. ₹1.2 crore extracted as 1,200,000!).
        if all_money:
            if _decimal_in_set(val, all_money):
                _record(field_name, val, InputVerificationStatus.VERIFIED_EXPLICIT, "Matched explicit user monetary magnitude.")
            elif val == 0 and field_name in ("initial_investment", "existing_savings"):
                _record(
                    field_name,
                    val,
                    InputVerificationStatus.DISCLOSED_DEFAULT,
                    "Zero starting balance assumed where not explicitly stated.",
                )
            else:
                expected_str = ", ".join(format_decimal_fixed(x) for x in sorted(all_money))
                _record(
                    field_name,
                    val,
                    InputVerificationStatus.CONFLICTING,
                    f"Extracted {field_name}={format_decimal_fixed(val)} does not match any explicit monetary amount stated by the user ({expected_str}).",
                )
        else:
            _record(field_name, val, InputVerificationStatus.UNVERIFIED_OR_AMBIGUOUS, "No explicit monetary anchor detected.")

    def _check_rate_field(field_name: str, is_optional_zero_default: bool = False) -> None:
        val = _to_decimal_safe(validated_arguments.get(field_name))
        if val is None:
            return
        # If current turn explicitly specifies rate(s) (e.g., follow-up "What if the rate changes to 10%?"),
        # current turn takes precedence over older turns!
        active_rates = curr_rates if curr_rates else all_rates
        if not active_rates:
            if is_optional_zero_default and val == 0:
                _record(field_name, val, InputVerificationStatus.DISCLOSED_DEFAULT, "Default 0% return rate.")
            else:
                _record(field_name, val, InputVerificationStatus.UNVERIFIED_OR_AMBIGUOUS, "No explicit percentage rate detected.")
            return

        if _decimal_in_set(val, active_rates):
            _record(field_name, val, InputVerificationStatus.VERIFIED_EXPLICIT, "Matched explicit annual percentage rate.")
        else:
            expected_str = ", ".join(f"{format_decimal_fixed(r)}%" for r in sorted(active_rates))
            _record(
                field_name,
                val,
                InputVerificationStatus.CONFLICTING,
                f"Extracted {field_name}={format_decimal_fixed(val)}% contradicts explicit user rate ({expected_str}).",
            )

    def _check_duration_months_field(field_name: str) -> None:
        val = _to_decimal_safe(validated_arguments.get(field_name))
        if val is None:
            return
        active_months = curr_months if curr_months else all_months
        if not active_months:
            _record(field_name, val, InputVerificationStatus.UNVERIFIED_OR_AMBIGUOUS, "No explicit duration detected.")
            return
        if _decimal_in_set(val, active_months):
            _record(field_name, val, InputVerificationStatus.VERIFIED_EXPLICIT, "Matched explicit duration in months.")
        else:
            expected_str = ", ".join(f"{format_decimal_fixed(m)} month(s)" for m in sorted(active_months))
            _record(
                field_name,
                val,
                InputVerificationStatus.CONFLICTING,
                f"Extracted {field_name}={format_decimal_fixed(val)} months contradicts explicit user duration ({expected_str}).",
            )

    def _check_duration_years_field(field_name: str) -> None:
        val = _to_decimal_safe(validated_arguments.get(field_name))
        if val is None:
            return
        active_years = curr_years if curr_years else all_years
        if not active_years:
            _record(field_name, val, InputVerificationStatus.UNVERIFIED_OR_AMBIGUOUS, "No explicit duration in years detected.")
            return
        if _decimal_in_set(val, active_years):
            _record(field_name, val, InputVerificationStatus.VERIFIED_EXPLICIT, "Matched explicit duration in years.")
        else:
            expected_str = ", ".join(f"{format_decimal_fixed(y)} year(s)" for y in sorted(active_years))
            _record(
                field_name,
                val,
                InputVerificationStatus.CONFLICTING,
                f"Extracted {field_name}={format_decimal_fixed(val)} years contradicts explicit user duration ({expected_str}).",
            )

    def _check_timing_field() -> None:
        extracted_timing = str(validated_arguments.get("contribution_timing") or "")
        if not extracted_timing:
            return
        if explicit_timing is not None:
            if extracted_timing == explicit_timing:
                _record("contribution_timing", extracted_timing, InputVerificationStatus.VERIFIED_EXPLICIT, "Matched explicit contribution timing.")
            else:
                _record(
                    "contribution_timing",
                    extracted_timing,
                    InputVerificationStatus.CONFLICTING,
                    f"Extracted contribution_timing='{extracted_timing}', but user explicitly requested '{explicit_timing}'.",
                )
        elif extracted_timing == "end_of_month":
            _record(
                "contribution_timing",
                extracted_timing,
                InputVerificationStatus.DISCLOSED_DEFAULT,
                "Defaulted to end_of_month (ordinary annuity) because timing was not explicitly specified.",
            )
        else:
            _record(
                "contribution_timing",
                extracted_timing,
                InputVerificationStatus.UNVERIFIED_OR_AMBIGUOUS,
                "Non-default timing extracted without explicit timing phrase.",
            )

    # Dispatch per registered calculator schema.
    if tool_name == "calculate_compound_interest":
        _check_money_field("principal")
        _check_rate_field("nominal_annual_rate_percent")
        _check_duration_years_field("duration_years")
    elif tool_name == "calculate_recurring_investment":
        _check_money_field("initial_investment", curr_role_anchors=curr_init, prior_role_anchors=prior_init, is_optional_zero_default=True)
        _check_money_field("monthly_contribution", curr_role_anchors=curr_monthly, prior_role_anchors=prior_monthly)
        _check_rate_field("nominal_annual_return_rate_percent")
        _check_duration_months_field("months")
        _check_timing_field()
    elif tool_name == "calculate_loan_emi":
        _check_money_field("principal")
        _check_rate_field("nominal_annual_rate_percent")
        _check_duration_months_field("duration_months")
    elif tool_name == "calculate_emergency_fund":
        _check_money_field("essential_monthly_expenses", curr_role_anchors=curr_expense, prior_role_anchors=prior_expense)
        _check_duration_months_field("target_months")
        _check_money_field("existing_savings", curr_role_anchors=curr_existing, prior_role_anchors=prior_existing, is_optional_zero_default=True)
        _check_money_field("monthly_savings_contribution", curr_role_anchors=curr_monthly, prior_role_anchors=prior_monthly)
    elif tool_name == "calculate_savings_goal":
        _check_money_field("target_amount", curr_role_anchors=curr_target, prior_role_anchors=prior_target)
        _check_money_field("existing_savings", curr_role_anchors=curr_existing, prior_role_anchors=prior_existing, is_optional_zero_default=True)
        _check_duration_months_field("duration_months")
        _check_rate_field("nominal_annual_return_rate_percent", is_optional_zero_default=True)
        _check_timing_field()

    if conflicting_fields:
        reasons = "; ".join(item["message"] for item in conflicting_fields)
        return FinancialInputValidationReport(
            is_valid_to_execute=False,
            error_code="input_contradiction",
            summary_message=(
                "The extracted calculator arguments contradicted your stated inputs, so no "
                f"calculation was executed: {reasons} Please confirm your exact parameters."
            ),
            verified_explicit_fields=verified_fields,
            disclosed_default_fields=default_fields,
            unverified_fields=unverified_fields,
            conflicting_fields=conflicting_fields,
            field_records=field_records,
        )

    return FinancialInputValidationReport(
        is_valid_to_execute=True,
        verified_explicit_fields=verified_fields,
        disclosed_default_fields=default_fields,
        unverified_fields=unverified_fields,
        conflicting_fields=[],
        field_records=field_records,
    )
