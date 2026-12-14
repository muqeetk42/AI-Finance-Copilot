"""Conservative deterministic verifier for AI explanations of calculator outputs (Phase 5.2).

Architectural Boundary:
- Pure Python standard library + Pydantic + sibling `app.finance` modules only.
- Zero imports of `groq`, `fastapi`, `httpx`, `app.llm`, `app.services`, or `app.tools`.
- Never modifies deterministic calculator results to match generated prose.
- Never claims universal natural-language verification; performs conservative,
  maintainable semantic checks (currency consistency, role-labeled monetary figures,
  rates, durations, swapped financial fields, boolean target-status contradictions,
  ambiguous minor-unit sensitivity, and false claims of calculator execution).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from enum import Enum
import re
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.finance.currency import (
    CurrencyContext,
    CurrencyResolutionStatus,
    check_explanation_currency_consistency,
)

# Honest limitation note attached to every verification report.
CALCULATOR_VERIFICATION_LIMITATION_NOTE: str = (
    "Conservative deterministic checks verified currency consistency, role-labeled "
    "amounts/rates/durations, field-swap indicators, and false tool-execution claims "
    "against structured calculator outputs; this does not constitute universal "
    "natural-language or legal verification."
)


class ExplanationVerificationStatus(str, Enum):
    """Explicit verification outcome for calculator-backed or direct explanations."""

    CONSISTENT_WITH_TOOL_OUTPUTS = "consistent_with_tool_outputs"
    VERIFICATION_FAILED_FALLBACK_APPLIED = "verification_failed_fallback_applied"
    NOT_APPLICABLE = "not_applicable"


class ExplanationVerificationIssue(BaseModel):
    """Single deterministic discrepancy detected between prose and calculator results."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    code: str = Field(..., description="Stable machine-readable verification failure code.")
    field_name: str | None = Field(
        default=None,
        description="Structured calculator field involved in the mismatch, if applicable.",
    )
    expected_value: str | None = Field(
        default=None,
        description="Authoritative deterministic value from the calculator result.",
    )
    observed_value: str | None = Field(
        default=None,
        description="Conflicting value or marker observed in AI-generated prose.",
    )
    message: str = Field(..., description="Concise human-readable description of the discrepancy.")


class CalculatorExplanationVerificationReport(BaseModel):
    """Structured audit report emitted by `verify_calculator_explanation()`."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    status: ExplanationVerificationStatus
    is_consistent: bool
    checked_tool_names: list[str] = Field(default_factory=list)
    issues: list[ExplanationVerificationIssue] = Field(default_factory=list)
    ambiguous_currency_precision_warning: str | None = Field(
        default=None,
        description=(
            "Disclosed warning when an ambiguous currency symbol (such as '¥') spans "
            "currencies with different minor-unit precision that materially affect rounding."
        ),
    )
    limitation_note: str = CALCULATOR_VERIFICATION_LIMITATION_NOTE


# ------------------------------------------------------------------------------
# Numeric Parsing & Comparison Helpers
# ------------------------------------------------------------------------------

# Matches a monetary or numeric token with optional currency prefix and scale suffix.
_NUM_TOKEN_PATTERN = re.compile(
    r"(?P<approx>\b(?:about|approximately|approx\.?|roughly|around|nearly)\s+|~\s*)?"
    r"(?:(?:US|CA|AU|CN|JP|USD|INR|CAD|AUD|EUR|GBP|JPY|CNY|RMB|KRW|KWD|BHD|Rs\.?|KD|BD)\s*)?"
    r"(?:[\$₹€£¥₩]\s*)?"
    r"(?P<num>\d[\d,\u202f\u00a0]*(?:\.\d+)?)"
    r"(?:\s*(?P<scale>crores?|crore|lakhs?|lakh|millions?|billions?|k\b))?",
    re.IGNORECASE,
)

_SCALE_MULTIPLIERS: dict[str, Decimal] = {
    "k": Decimal("1000"),
    "lakh": Decimal("100000"),
    "lakhs": Decimal("100000"),
    "million": Decimal("1000000"),
    "millions": Decimal("1000000"),
    "crore": Decimal("10000000"),
    "crores": Decimal("10000000"),
    "billion": Decimal("1000000000"),
    "billions": Decimal("1000000000"),
}

# False-claim patterns when prose asserts a deterministic calculator executed despite none running.
_FALSE_CALCULATOR_EXECUTION_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"\b(?:using|via|from|with|by)\s+(?:our|the|my)?\s*"
        r"(?:deterministic|built[- ]in|python|verified)?\s*"
        r"(?:financial\s+)?calculator(?:\s+tool)?\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:the\s+)?(?:deterministic\s+)?(?:financial\s+)?calculator\s+"
        r"(?:computed|calculated|returned|produced|verified|confirmed)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:verified|computed|calculated)\s+by\s+(?:the\s+|our\s+)?"
        r"(?:deterministic\s+)?(?:financial\s+)?(?:calculator|tool|engine)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\bi\s+(?:ran|executed|invoked|called)\s+(?:the\s+|our\s+)?"
        r"(?:financial\s+)?(?:calculator|emi|sip|compound\s+interest|emergency\s+fund|savings\s+goal)\s+tool\b",
        re.IGNORECASE,
    ),
)

# Negations that exempt honest disclaimers ("no deterministic calculator was executed").
_CALCULATOR_NEGATION_PATTERN = re.compile(
    r"\b(?:no|not|without|unable\s+to|could\s+not|did\s+not|has\s+not|was\s+not|cannot|disabled)\b",
    re.IGNORECASE,
)


def detect_false_calculator_execution_claim(
    explanation_text: str,
    *,
    has_successful_calculation: bool,
) -> ExplanationVerificationIssue | None:
    """Detect prose falsely claiming a deterministic calculator executed when none succeeded."""
    if has_successful_calculation or not explanation_text or not explanation_text.strip():
        return None

    for sentence in re.split(r"(?<=[.!?])\s+|\n+", explanation_text):
        cleaned = sentence.strip()
        if not cleaned:
            continue
        for pat in _FALSE_CALCULATOR_EXECUTION_PATTERNS:
            match = pat.search(cleaned)
            if match is None:
                continue
            # Check local preceding window (~40 chars) for explicit negation ("not verified by...").
            window_start = max(0, match.start() - 40)
            local_prefix = cleaned[window_start : match.end()]
            if _CALCULATOR_NEGATION_PATTERN.search(local_prefix):
                continue
            return ExplanationVerificationIssue(
                code="unsupported_calculator_execution_claim",
                field_name=None,
                expected_value="no_calculator_executed",
                observed_value=match.group(0),
                message=(
                    "Generated text claimed a deterministic financial calculator was executed "
                    "even though no calculator succeeded for this turn."
                ),
            )
    return None


def _to_decimal(raw: Any) -> Decimal | None:
    if raw is None or isinstance(raw, bool):
        return None
    try:
        val = Decimal(str(raw).strip().replace(",", "").replace("\u202f", "").replace("\u00a0", ""))
        return val if val.is_finite() else None
    except InvalidOperation:
        return None


def _parse_numeric_match(match: re.Match[str]) -> tuple[Decimal | None, bool]:
    raw_num = match.group("num")
    if not raw_num:
        return None, False
    val = _to_decimal(raw_num)
    if val is None:
        return None, False
    scale_raw = (match.group("scale") or "").strip().lower()
    if scale_raw and scale_raw in _SCALE_MULTIPLIERS:
        val = val * _SCALE_MULTIPLIERS[scale_raw]
    is_approx = bool(match.group("approx"))
    return val, is_approx


def _amounts_match(
    *,
    observed: Decimal,
    expected: Decimal,
    minor_unit_decimals: int,
    is_approximate: bool,
) -> bool:
    """Compare observed monetary prose amount against exact calculator value conservatively."""
    if observed == expected:
        return True

    # Allow 1 minor unit rounding difference (e.g., display truncation/rounding edge).
    minor_tol = Decimal(1) / (Decimal(10) ** max(0, minor_unit_decimals))
    diff = abs(observed - expected)
    if diff <= minor_tol:
        return True

    # Allow whole-unit rounding (e.g., "about $14,445" for 14444.88) ONLY when explicitly
    # hedged with approximate language ("about", "roughly", "~", "approximately") AND within 1 unit.
    if is_approximate and diff <= Decimal("1"):
        return True

    # Allow compact k/lakh/crore/million rounded representations when approximate (within 0.5%).
    if is_approximate and expected > 0 and (diff / expected) <= Decimal("0.005"):
        return True

    return False


# ------------------------------------------------------------------------------
# Role-Anchored Field Verification Specs per Registered Calculator
# ------------------------------------------------------------------------------

# Each tuple: (canonical_field_key, display_role_label, regex_matching_role_phrase_before_number, kind)
# kind in {"money", "percent", "duration_months", "duration_years"}
_RoleSpec = tuple[str, str, re.Pattern[str], str]

_CONNECTOR = r"(?:\s*\([^)]{0,45}\))?\s*(?:is|of|will\s+be|would\s+be|comes?\s+to|equals?|reaches?|grows?\s+to|totals?|amounts?\s+to|:|-|–|—|=)\s*"

_TOOL_ROLE_SPECS: dict[str, tuple[_RoleSpec, ...]] = {
    "calculate_compound_interest": (
        (
            "future_value",
            "future value",
            re.compile(r"\b(?:future\s+value|ending\s+balance|final\s+(?:value|balance|amount))\b" + _CONNECTOR, re.IGNORECASE),
            "money",
        ),
        (
            "total_interest_earned",
            "total interest earned",
            re.compile(r"\b(?:total\s+interest(?:\s+earned)?|interest\s+earned)\b" + _CONNECTOR, re.IGNORECASE),
            "money",
        ),
        (
            "initial_principal",
            "initial principal",
            re.compile(r"\b(?:initial\s+principal|starting\s+principal|principal(?:\s+amount)?)\b" + _CONNECTOR, re.IGNORECASE),
            "money",
        ),
        (
            "nominal_annual_rate_percent",
            "nominal annual interest rate",
            re.compile(r"\b(?:nominal\s+annual\s+(?:interest\s+)?rate|annual\s+interest\s+rate|interest\s+rate)\b" + _CONNECTOR, re.IGNORECASE),
            "percent",
        ),
        (
            "duration_years",
            "duration in years",
            re.compile(r"\b(?:duration|term|period|time\s+horizon)\b" + _CONNECTOR, re.IGNORECASE),
            "duration_years",
        ),
    ),
    "calculate_recurring_investment": (
        (
            "future_value",
            "future value",
            re.compile(r"\b(?:future\s+value|projected\s+(?:value|ending\s+balance|corpus)|ending\s+balance|final\s+(?:value|balance))\b" + _CONNECTOR, re.IGNORECASE),
            "money",
        ),
        (
            "total_contributed_capital",
            "total contributed capital",
            re.compile(r"\b(?:total\s+contributed(?:\s+capital)?|total\s+contributions?|total\s+invested(?:\s+amount)?|contributed\s+capital)\b" + _CONNECTOR, re.IGNORECASE),
            "money",
        ),
        (
            "estimated_investment_growth",
            "estimated investment growth",
            re.compile(r"\b(?:estimated\s+investment\s+growth|investment\s+growth|total\s+(?:estimated\s+)?(?:growth|gains?|returns?\s+earned))\b" + _CONNECTOR, re.IGNORECASE),
            "money",
        ),
        (
            "monthly_contribution",
            "monthly contribution",
            re.compile(r"\b(?:monthly\s+(?:contribution|investment|sip))\b" + _CONNECTOR, re.IGNORECASE),
            "money",
        ),
        (
            "nominal_annual_return_rate_percent",
            "nominal annual return rate",
            re.compile(r"\b(?:nominal\s+annual\s+return(?:\s+rate)?|annual\s+return(?:\s+rate)?|expected\s+(?:annual\s+)?return(?:\s+rate)?)\b" + _CONNECTOR, re.IGNORECASE),
            "percent",
        ),
        (
            "months",
            "duration in months",
            re.compile(r"\b(?:duration|investment\s+horizon|period)\b" + _CONNECTOR, re.IGNORECASE),
            "duration_months",
        ),
    ),
    "calculate_loan_emi": (
        (
            "monthly_payment",
            "monthly payment (EMI)",
            re.compile(r"\b(?:monthly\s+(?:payment|installment|emi)|emi)\b" + _CONNECTOR, re.IGNORECASE),
            "money",
        ),
        (
            "total_repayment",
            "total repayment",
            re.compile(r"\b(?:(?:theoretical\s+(?:unrounded\s+)?)?total\s+(?:repayment|amount\s+paid|payments?))\b" + _CONNECTOR, re.IGNORECASE),
            "money",
        ),
        (
            "total_interest",
            "total interest",
            re.compile(r"\b(?:(?:theoretical\s+(?:unrounded\s+)?)?total\s+interest(?:\s+paid)?|interest\s+paid)\b" + _CONNECTOR, re.IGNORECASE),
            "money",
        ),
        (
            "loan_principal",
            "loan principal",
            re.compile(r"\b(?:loan\s+principal|loan\s+amount|principal(?:\s+amount)?)\b" + _CONNECTOR, re.IGNORECASE),
            "money",
        ),
        (
            "nominal_annual_rate_percent",
            "nominal annual interest rate",
            re.compile(r"\b(?:nominal\s+annual\s+(?:interest\s+)?rate|annual\s+interest\s+rate|interest\s+rate)\b" + _CONNECTOR, re.IGNORECASE),
            "percent",
        ),
        (
            "duration_months",
            "loan duration",
            re.compile(r"\b(?:loan\s+duration|repayment\s+(?:duration|term|period)|loan\s+term)\b" + _CONNECTOR, re.IGNORECASE),
            "duration_months",
        ),
    ),
    "calculate_emergency_fund": (
        (
            "target_emergency_fund",
            "target emergency fund",
            re.compile(r"\b(?:target\s+emergency\s+fund|emergency\s+fund\s+target|recommended\s+target)\b" + _CONNECTOR, re.IGNORECASE),
            "money",
        ),
        (
            "remaining_funding_gap",
            "remaining funding gap",
            re.compile(r"\b(?:remaining\s+(?:funding\s+)?gap|funding\s+gap|shortfall|amount\s+(?:still\s+)?needed)\b" + _CONNECTOR, re.IGNORECASE),
            "money",
        ),
        (
            "essential_monthly_expenses",
            "essential monthly expenses",
            re.compile(r"\b(?:essential\s+monthly\s+expenses|monthly\s+(?:essential\s+)?expenses)\b" + _CONNECTOR, re.IGNORECASE),
            "money",
        ),
        (
            "existing_savings",
            "existing emergency savings",
            re.compile(r"\b(?:existing\s+(?:emergency\s+)?savings|current\s+(?:emergency\s+)?savings)\b" + _CONNECTOR, re.IGNORECASE),
            "money",
        ),
        (
            "estimated_months_required",
            "estimated months required",
            re.compile(r"\b(?:estimated\s+months\s+required|time\s+to\s+reach\s+(?:the\s+)?target|months\s+required)\b" + _CONNECTOR, re.IGNORECASE),
            "duration_months",
        ),
    ),
    "calculate_savings_goal": (
        (
            "required_monthly_contribution",
            "required monthly contribution",
            re.compile(r"\b(?:required\s+monthly\s+(?:contribution|savings?)|actionable\s+minimum\s+monthly\s+contribution|monthly\s+savings?\s+needed|need\s+to\s+save\s+monthly)\b" + _CONNECTOR, re.IGNORECASE),
            "money",
        ),
        (
            "projected_ending_balance",
            "projected ending balance",
            re.compile(r"\b(?:projected\s+ending\s+balance|ending\s+balance)\b" + _CONNECTOR, re.IGNORECASE),
            "money",
        ),
        (
            "projected_total_contributions",
            "projected total contributions",
            re.compile(r"\b(?:projected\s+total\s+contributions?|total\s+contributions?)\b" + _CONNECTOR, re.IGNORECASE),
            "money",
        ),
        (
            "estimated_investment_growth",
            "estimated investment growth",
            re.compile(r"\b(?:estimated\s+investment\s+growth|investment\s+growth)\b" + _CONNECTOR, re.IGNORECASE),
            "money",
        ),
        (
            "target_amount",
            "target savings goal",
            re.compile(r"\b(?:target\s+(?:savings\s+)?(?:amount|goal)|savings\s+goal)\b" + _CONNECTOR, re.IGNORECASE),
            "money",
        ),
        (
            "existing_savings",
            "existing savings",
            re.compile(r"\b(?:existing\s+savings|current\s+savings|starting\s+savings)\b" + _CONNECTOR, re.IGNORECASE),
            "money",
        ),
        (
            "duration_months",
            "duration",
            re.compile(r"\b(?:duration|time\s+horizon|savings\s+period)\b" + _CONNECTOR, re.IGNORECASE),
            "duration_months",
        ),
    ),
}

# Accepted sibling fields that represent valid alternate conventions of the same financial role
# (e.g., theoretical vs rounded-installment loan repayment totals, actionable vs theoretical savings goal).
_ACCEPTED_ROLE_ALIASES: dict[str, dict[str, tuple[str, ...]]] = {
    "calculate_loan_emi": {
        "total_repayment": ("total_repayment", "rounded_installment_total_repayment"),
        "total_interest": ("total_interest", "rounded_installment_total_interest"),
        "nominal_annual_rate_percent": (
            "nominal_annual_rate_percent",
            "effective_annual_rate_percent",
        ),
    },
    "calculate_compound_interest": {
        "nominal_annual_rate_percent": (
            "nominal_annual_rate_percent",
            "effective_annual_rate_percent",
        ),
    },
    "calculate_recurring_investment": {
        "nominal_annual_return_rate_percent": (
            "nominal_annual_return_rate_percent",
            "effective_annual_rate_percent",
        ),
    },
    "calculate_savings_goal": {
        "required_monthly_contribution": (
            "required_monthly_contribution",
            "theoretical_monthly_contribution",
        ),
        "projected_total_contributions": (
            "projected_total_contributions",
            "projected_new_contributions",
        ),
    },
    "calculate_emergency_fund": {
        "estimated_months_required": (
            "estimated_months_required",
            "full_months_required",
        ),
    },
}

# Distinct monetary fields within a single calculator that must NEVER be swapped with one another.
_SWAP_CANDIDATE_FIELDS: dict[str, tuple[str, ...]] = {
    "calculate_compound_interest": ("future_value", "total_interest_earned", "initial_principal"),
    "calculate_recurring_investment": (
        "future_value",
        "total_contributed_capital",
        "estimated_investment_growth",
        "monthly_contribution",
        "initial_investment",
    ),
    "calculate_loan_emi": (
        "monthly_payment",
        "total_repayment",
        "total_interest",
        "loan_principal",
    ),
    "calculate_emergency_fund": (
        "target_emergency_fund",
        "remaining_funding_gap",
        "essential_monthly_expenses",
        "existing_savings",
        "surplus_amount",
    ),
    "calculate_savings_goal": (
        "required_monthly_contribution",
        "projected_ending_balance",
        "projected_total_contributions",
        "estimated_investment_growth",
        "target_amount",
        "existing_savings",
    ),
}


def _check_ambiguous_currency_minor_unit_impact(
    *,
    currency_context: CurrencyContext,
    successful_results: Sequence[tuple[str, Mapping[str, Any]]],
) -> str | None:
    """Flag when an ambiguous currency symbol ('¥') spans different minor-unit conventions (0dp vs 2dp)."""
    if (
        currency_context.resolution_status != CurrencyResolutionStatus.AMBIGUOUS_SYMBOL
        or "AMBIGUOUS_YEN" not in currency_context.detected_markers
    ):
        return None

    material_diff_detected = False
    for _, result_data in successful_results:
        for key, value in result_data.items():
            if key in {"assumptions", "rounding_convention"} or key.endswith("_percent") or "months" in key or "years" in key:
                continue
            dec_val = _to_decimal(value)
            if dec_val is None:
                continue
            rounded_zero = dec_val.quantize(Decimal("1"), rounding=ROUND_HALF_UP)
            if rounded_zero != dec_val:
                material_diff_detected = True
                break
        if material_diff_detected:
            break

    if material_diff_detected:
        return (
            "Ambiguous currency symbol '¥' can represent currencies with 0 decimal places "
            "(JPY) or 2 decimal places (CNY), which materially changes minor-unit rounding "
            "for these results. Specify an explicit 3-letter ISO currency code ('JPY' or 'CNY') "
            "for exact minor-unit rounding."
        )
    return None


def _check_boolean_status_contradictions(
    *,
    tool_name: str,
    result_data: Mapping[str, Any],
    explanation_text: str,
) -> list[ExplanationVerificationIssue]:
    """Catch direct contradictions on target-met / goal-achieved boolean outputs."""
    issues: list[ExplanationVerificationIssue] = []
    lowered = explanation_text.lower()

    if tool_name == "calculate_emergency_fund" and "is_target_met" in result_data:
        is_met = bool(result_data["is_target_met"])
        claims_already_met = bool(
            re.search(
                r"\b(?:target\s+(?:is\s+)?already\s+met|already\s+met\s+(?:your\s+)?(?:emergency\s+fund\s+)?target|"
                r"emergency\s+fund\s+is\s+already\s+fully\s+funded)\b",
                lowered,
            )
        ) and not bool(
            re.search(r"\b(?:not\s+already\s+met|target\s+is\s+not\s+(?:yet\s+)?met)\b", lowered)
        )
        claims_not_met = bool(
            re.search(
                r"\b(?:target\s+is\s+not\s+(?:yet\s+)?met|still\s+have\s+a\s+(?:funding\s+)?gap\s+of\s+[1-9])\b",
                lowered,
            )
        )
        if not is_met and claims_already_met:
            issues.append(
                ExplanationVerificationIssue(
                    code="contradicted_target_status",
                    field_name="is_target_met",
                    expected_value="False",
                    observed_value="already_met",
                    message=(
                        "AI explanation stated the emergency fund target is already met, "
                        "contradicting the deterministic calculator output (is_target_met=False)."
                    ),
                )
            )
        elif is_met and claims_not_met:
            issues.append(
                ExplanationVerificationIssue(
                    code="contradicted_target_status",
                    field_name="is_target_met",
                    expected_value="True",
                    observed_value="not_met",
                    message=(
                        "AI explanation stated the emergency fund target is not met, "
                        "contradicting the deterministic calculator output (is_target_met=True)."
                    ),
                )
            )

    if tool_name == "calculate_savings_goal" and "is_already_achieved" in result_data:
        achieved = bool(result_data["is_already_achieved"])
        claims_achieved = bool(
            re.search(
                r"\b(?:goal\s+is\s+already\s+(?:achieved|met|reached)|already\s+reached\s+(?:your\s+)?savings\s+goal)\b",
                lowered,
            )
        ) and not bool(
            re.search(r"\b(?:not\s+already\s+(?:achieved|met|reached)|has\s+not\s+been\s+achieved)\b", lowered)
        )
        if not achieved and claims_achieved:
            issues.append(
                ExplanationVerificationIssue(
                    code="contradicted_goal_status",
                    field_name="is_already_achieved",
                    expected_value="False",
                    observed_value="already_achieved",
                    message=(
                        "AI explanation stated the savings goal is already achieved, "
                        "contradicting the deterministic calculator output (is_already_achieved=False)."
                    ),
                )
            )

    return issues


def _verify_single_tool_role_mentions(
    *,
    tool_name: str,
    result_data: Mapping[str, Any],
    explanation_text: str,
    minor_unit_decimals: int,
    all_successful_results: Sequence[tuple[str, Mapping[str, Any]]] = (),
) -> list[ExplanationVerificationIssue]:
    """Verify role-labeled monetary figures, rates, durations, and field swaps for one calculator."""
    specs = _TOOL_ROLE_SPECS.get(tool_name, ())
    if not specs:
        return []

    issues: list[ExplanationVerificationIssue] = []
    aliases_for_tool = _ACCEPTED_ROLE_ALIASES.get(tool_name, {})
    swap_pool = _SWAP_CANDIDATE_FIELDS.get(tool_name, ())

    # On multi-tool turns, shared role labels (e.g., 'total interest' appearing in both
    # compound interest and loan EMI) legitimately match the corresponding role from any
    # calculator executed in that turn.
    shared_role_cross_fields: dict[str, tuple[str, ...]] = {
        "total_interest_earned": ("total_interest_earned", "total_interest", "rounded_installment_total_interest"),
        "total_interest": ("total_interest", "rounded_installment_total_interest", "total_interest_earned"),
        "future_value": ("future_value", "projected_ending_balance"),
        "projected_ending_balance": ("projected_ending_balance", "future_value"),
        "initial_principal": ("initial_principal", "loan_principal", "initial_investment"),
        "loan_principal": ("loan_principal", "initial_principal", "initial_investment"),
        "nominal_annual_rate_percent": (
            "nominal_annual_rate_percent",
            "nominal_annual_return_rate_percent",
            "effective_annual_rate_percent",
        ),
        "nominal_annual_return_rate_percent": (
            "nominal_annual_return_rate_percent",
            "nominal_annual_rate_percent",
            "effective_annual_rate_percent",
        ),
        "estimated_investment_growth": ("estimated_investment_growth", "total_interest_earned"),
    }

    for field_key, role_label, role_pattern, kind in specs:
        expected_keys = aliases_for_tool.get(field_key, (field_key,))
        expected_values: list[Decimal] = []
        for k in expected_keys:
            dec = _to_decimal(result_data.get(k))
            if dec is not None:
                expected_values.append(dec)
        if not expected_values:
            continue

        primary_expected = expected_values[0]

        # Collect cross-tool same-role values only when > 1 distinct calculator ran.
        cross_tool_expected: list[Decimal] = list(expected_values)
        if len(all_successful_results) > 1:
            cross_keys = shared_role_cross_fields.get(field_key, expected_keys)
            for other_tool, other_data in all_successful_results:
                if other_tool == tool_name and other_data is result_data:
                    continue
                for ck in cross_keys:
                    dec = _to_decimal(other_data.get(ck))
                    if dec is not None:
                        cross_tool_expected.append(dec)

        for role_match in role_pattern.finditer(explanation_text):
            # Look immediately after the matched role label + connector (within 36 chars).
            after_slice = explanation_text[role_match.end() : role_match.end() + 48]
            num_match = _NUM_TOKEN_PATTERN.match(after_slice)
            if num_match is None:
                continue

            observed_val, is_approx = _parse_numeric_match(num_match)
            if observed_val is None:
                continue

            # Guard against matching a non-percent number as percent or vice versa.
            trailing_slice = after_slice[num_match.end() : num_match.end() + 18].lower()

            if kind == "percent":
                if not (
                    trailing_slice.startswith("%")
                    or re.match(r"^\s*(?:%|percent|per\s*cent)", trailing_slice)
                ):
                    continue
                if any(abs(observed_val - exp) <= Decimal("0.05") for exp in cross_tool_expected):
                    continue
                issues.append(
                    ExplanationVerificationIssue(
                        code="rate_mismatch",
                        field_name=field_key,
                        expected_value=f"{primary_expected}%",
                        observed_value=f"{observed_val}%",
                        message=(
                            f"AI explanation stated {role_label} as {observed_val}%, "
                            f"but the deterministic calculator used {primary_expected}%."
                        ),
                    )
                )
                continue

            if kind in ("duration_months", "duration_years"):
                unit_match = re.match(
                    r"^\s*(years?|yrs?|months?|mos?)\b",
                    trailing_slice,
                )
                if unit_match is None:
                    continue
                unit = unit_match.group(1).lower()
                if kind == "duration_months":
                    observed_in_target = (
                        observed_val * Decimal("12") if unit.startswith("y") else observed_val
                    )
                    unit_label = "month(s)"
                else:
                    observed_in_target = (
                        observed_val / Decimal("12") if unit.startswith("m") else observed_val
                    )
                    unit_label = "year(s)"

                if any(abs(observed_in_target - exp) <= Decimal("0.05") for exp in cross_tool_expected):
                    continue
                issues.append(
                    ExplanationVerificationIssue(
                        code="duration_mismatch",
                        field_name=field_key,
                        expected_value=f"{primary_expected} {unit_label}",
                        observed_value=f"{observed_val} {unit}",
                        message=(
                            f"AI explanation stated {role_label} as {observed_val} {unit}, "
                            f"but the deterministic calculator used {primary_expected} {unit_label}."
                        ),
                    )
                )
                continue

            # Monetary field check: ignore if immediately followed by '%' or duration unit.
            if re.match(r"^\s*(?:%|percent|years?|yrs?|months?|mos?)\b", trailing_slice):
                continue

            if any(
                _amounts_match(
                    observed=observed_val,
                    expected=exp,
                    minor_unit_decimals=minor_unit_decimals,
                    is_approximate=is_approx,
                )
                for exp in cross_tool_expected
            ):
                continue

            # Check if the observed value actually belongs to a DIFFERENT field in the same
            # calculator result (classic swapped-financial-field defect!).
            swapped_from_field: str | None = None
            for other_key in swap_pool:
                if other_key in expected_keys:
                    continue
                other_val = _to_decimal(result_data.get(other_key))
                if other_val is None:
                    continue
                if _amounts_match(
                    observed=observed_val,
                    expected=other_val,
                    minor_unit_decimals=minor_unit_decimals,
                    is_approximate=is_approx,
                ):
                    swapped_from_field = other_key
                    break

            if swapped_from_field is not None:
                issues.append(
                    ExplanationVerificationIssue(
                        code="swapped_financial_field",
                        field_name=field_key,
                        expected_value=str(primary_expected),
                        observed_value=str(observed_val),
                        message=(
                            f"AI explanation assigned the value of '{swapped_from_field}' "
                            f"({observed_val}) to '{role_label}' (expected {primary_expected})."
                        ),
                    )
                )
            else:
                issues.append(
                    ExplanationVerificationIssue(
                        code="monetary_amount_mismatch",
                        field_name=field_key,
                        expected_value=str(primary_expected),
                        observed_value=str(observed_val),
                        message=(
                            f"AI explanation stated '{role_label}' as {observed_val}, "
                            f"contradicting the deterministic calculator value {primary_expected}."
                        ),
                    )
                )

    return issues


def verify_calculator_explanation(
    *,
    explanation_text: str,
    successful_results: Sequence[tuple[str, Mapping[str, Any]]],
    currency_context: CurrencyContext,
) -> CalculatorExplanationVerificationReport:
    """Verify AI-generated prose conservatively against successful deterministic calculator results.

    Parameters
    ----------
    explanation_text:
        Final AI-generated natural-language text from Round 2 (or Round 1 direct path).
    successful_results:
        Sequence of `(tool_name, result_dict)` tuples from confirmed `ToolDispatcher` successes.
    currency_context:
        Backend-resolved `CurrencyContext` governing the calculation(s).
    """
    tool_names = [name for name, _ in successful_results]

    if not successful_results:
        false_claim = detect_false_calculator_execution_claim(
            explanation_text,
            has_successful_calculation=False,
        )
        if false_claim is not None:
            return CalculatorExplanationVerificationReport(
                status=ExplanationVerificationStatus.VERIFICATION_FAILED_FALLBACK_APPLIED,
                is_consistent=False,
                checked_tool_names=[],
                issues=[false_claim],
            )
        return CalculatorExplanationVerificationReport(
            status=ExplanationVerificationStatus.NOT_APPLICABLE,
            is_consistent=True,
            checked_tool_names=[],
            issues=[],
        )

    issues: list[ExplanationVerificationIssue] = []

    # 1. Currency consistency check (reuses Phase 5.1B numeric currency safeguard).
    currency_check = check_explanation_currency_consistency(
        currency_context=currency_context,
        explanation_text=explanation_text,
    )
    if not currency_check.is_consistent:
        issues.append(
            ExplanationVerificationIssue(
                code="currency_mismatch_fallback",
                field_name="currency",
                expected_value=currency_context.code or currency_context.display_label or "neutral",
                observed_value=", ".join(currency_check.detected_output_markers) or "unknown",
                message=currency_check.reason or "Currency mismatch detected in AI explanation.",
            )
        )

    # 2. Ambiguous minor-unit precision check (e.g., bare '¥' spanning JPY 0dp vs CNY 2dp).
    precision_warning = _check_ambiguous_currency_minor_unit_impact(
        currency_context=currency_context,
        successful_results=successful_results,
    )

    # 3. Per-calculator role-labeled monetary, rate, duration, field-swap & status checks.
    #    When multiple calculators of DIFFERENT types ran, check each calculator's own role specs;
    #    skip cross-tool role checks only if the same tool ran twice with different values.
    tool_counts: dict[str, int] = {}
    for name in tool_names:
        tool_counts[name] = tool_counts.get(name, 0) + 1

    minor_decimals = currency_context.minor_unit_decimals
    for tool_name, result_data in successful_results:
        if tool_counts.get(tool_name, 0) == 1:
            issues.extend(
                _verify_single_tool_role_mentions(
                    tool_name=tool_name,
                    result_data=result_data,
                    explanation_text=explanation_text,
                    minor_unit_decimals=minor_decimals,
                    all_successful_results=successful_results,
                )
            )
            issues.extend(
                _check_boolean_status_contradictions(
                    tool_name=tool_name,
                    result_data=result_data,
                    explanation_text=explanation_text,
                )
            )

    if issues:
        return CalculatorExplanationVerificationReport(
            status=ExplanationVerificationStatus.VERIFICATION_FAILED_FALLBACK_APPLIED,
            is_consistent=False,
            checked_tool_names=tool_names,
            issues=issues,
            ambiguous_currency_precision_warning=precision_warning,
        )

    return CalculatorExplanationVerificationReport(
        status=ExplanationVerificationStatus.CONSISTENT_WITH_TOOL_OUTPUTS,
        is_consistent=True,
        checked_tool_names=tool_names,
        issues=[],
        ambiguous_currency_precision_warning=precision_warning,
    )
