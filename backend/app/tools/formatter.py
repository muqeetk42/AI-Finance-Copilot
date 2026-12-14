"""Provider-independent deterministic result formatter for all five financial tools.

Produces clear, plain-text educational calculation summaries directly from
`ToolExecutionResult` objects without invoking any LLM.

Used as a reliable deterministic fallback whenever a calculator succeeds but the
final AI explanation request fails, is truncated, or is skipped due to quota
constraints.

Design Guarantees:
- Preserves exact Decimal-string precision (never converts values through `float`).
- Never assumes a currency when none is explicitly provided.
- Clearly labels Inputs, Outputs, Nominal vs. Effective Annual Rate (EAR),
  Theoretical vs. Illustrative Rounded Loan Totals, Assumptions, and Rounding.
- Never issues personalized financial recommendations or claims that extracted
  user inputs or overall financial advice were independently verified.
"""

from collections.abc import Sequence
from decimal import Decimal, InvalidOperation
from typing import Any

from app.finance.models import format_decimal_fixed
from app.tools.models import ToolExecutionResult, ToolExecutionStatus

# Explicit provenance note attached to deterministic summaries to distinguish
# calculator math from AI prose and avoid overstating input verification.
DETERMINISTIC_SUMMARY_SCOPE_NOTE: str = (
    "Note: This summary was generated deterministically from the Python financial "
    "calculator output without an AI explanation pass. Only the arithmetic computed "
    "from the supplied inputs is deterministic; confirm that all inputs match your "
    "intended values, and treat this as general education rather than financial advice."
)


def format_exact_decimal_string(raw_value: Any) -> str:
    """Format a Decimal string or integer with thousands separators while preserving exact scale.

    Avoids binary floating-point conversion completely: splits on the decimal
    point and inserts commas into the integer part while keeping every fractional
    digit untouched (for example: `"20698.26"` -> `"20,698.26"`, `"5"` -> `"5"`).
    """
    if raw_value is None:
        return "Not provided"

    if isinstance(raw_value, bool):
        return "Yes" if raw_value else "No"

    if isinstance(raw_value, int):
        return f"{raw_value:,}"

    text = str(raw_value).strip()
    if not text:
        return "Not provided"

    # Confirm the string represents a valid finite Decimal and expand scientific notation cleanly.
    try:
        parsed = Decimal(text)
        if not parsed.is_finite():
            return text
    except InvalidOperation:
        return text

    fixed_text = format_decimal_fixed(parsed)
    sign_prefix = ""
    unsigned_text = fixed_text
    if unsigned_text.startswith("-"):
        sign_prefix = "-"
        unsigned_text = unsigned_text[1:]
    elif unsigned_text.startswith("+"):
        unsigned_text = unsigned_text[1:]

    if "." in unsigned_text:
        integer_part, fractional_part = unsigned_text.split(".", 1)
        grouped_integer = f"{int(integer_part):,}" if integer_part.isdigit() else integer_part
        return f"{sign_prefix}{grouped_integer}.{fractional_part}"

    grouped_integer = f"{int(unsigned_text):,}" if unsigned_text.isdigit() else unsigned_text
    return f"{sign_prefix}{grouped_integer}"


def _format_money(raw_value: Any, currency_label: str | None) -> str:
    """Format an exact monetary value without ever fabricating an assumed currency."""
    formatted_number = format_exact_decimal_string(raw_value)
    if formatted_number == "Not provided":
        return formatted_number
    cleaned_currency = currency_label.strip() if isinstance(currency_label, str) else ""
    if not cleaned_currency:
        return formatted_number
    return f"{cleaned_currency} {formatted_number}"


def _format_timing_label(raw_timing: Any) -> str:
    """Translate internal contribution timing enum values into readable text."""
    timing_map = {
        "end_of_month": "End of each month (ordinary annuity)",
        "beginning_of_month": "Beginning of each month (annuity due)",
    }
    return timing_map.get(str(raw_timing), str(raw_timing))


def _append_assumptions_and_rounding(
    lines: list[str],
    execution: ToolExecutionResult,
) -> None:
    """Append clearly labeled assumptions and rounding policy lines."""
    if execution.assumptions:
        lines.append("Assumptions:")
        for assumption in execution.assumptions:
            lines.append(f"- {assumption}")
    if execution.rounding_convention:
        lines.append(f"Rounding convention: {execution.rounding_convention}")


def _format_compound_interest(
    execution: ToolExecutionResult,
    currency_label: str | None,
) -> str:
    """Deterministic summary for `calculate_compound_interest`."""
    data = execution.result or {}
    lines: list[str] = [
        "Deterministic Calculator Summary — Compound Interest (calculate_compound_interest)",
        "Currency: " + (currency_label.strip() if currency_label and currency_label.strip() else "Not specified (currency-agnostic values)"),
        "Inputs:",
        f"- Initial principal: {_format_money(data.get('initial_principal'), currency_label)}",
        f"- Nominal annual interest rate: {format_exact_decimal_string(data.get('nominal_annual_rate_percent'))}%",
        f"- Effective annual rate (EAR): {format_exact_decimal_string(data.get('effective_annual_rate_percent'))}%",
        f"- Duration: {format_exact_decimal_string(data.get('duration_years'))} year(s)",
        f"- Compounding frequency: {data.get('compounding_frequency')} ({data.get('compounding_periods_per_year')} period(s)/year)",
        "Outputs:",
        f"- Future value (illustrative): {_format_money(data.get('future_value'), currency_label)}",
        f"- Total interest earned: {_format_money(data.get('total_interest_earned'), currency_label)}",
    ]
    _append_assumptions_and_rounding(lines, execution)
    lines.append(DETERMINISTIC_SUMMARY_SCOPE_NOTE)
    return "\n".join(lines)


def _format_recurring_investment(
    execution: ToolExecutionResult,
    currency_label: str | None,
) -> str:
    """Deterministic summary for `calculate_recurring_investment`."""
    data = execution.result or {}
    lines: list[str] = [
        "Deterministic Calculator Summary — Recurring Investment / SIP (calculate_recurring_investment)",
        "Currency: " + (currency_label.strip() if currency_label and currency_label.strip() else "Not specified (currency-agnostic values)"),
        "Inputs:",
        f"- Initial investment: {_format_money(data.get('initial_investment'), currency_label)}",
        f"- Monthly contribution: {_format_money(data.get('monthly_contribution'), currency_label)}",
        f"- Nominal annual return rate: {format_exact_decimal_string(data.get('nominal_annual_return_rate_percent'))}% (compounded monthly)",
        f"- Effective annual rate (EAR): {format_exact_decimal_string(data.get('effective_annual_rate_percent'))}%",
        f"- Duration: {format_exact_decimal_string(data.get('months'))} month(s)",
        f"- Contribution timing: {_format_timing_label(data.get('contribution_timing'))}",
        "Outputs (illustrative, not guaranteed):",
        f"- Future value: {_format_money(data.get('future_value'), currency_label)}",
        f"- Total contributed capital: {_format_money(data.get('total_contributed_capital'), currency_label)}",
        f"- Estimated investment growth: {_format_money(data.get('estimated_investment_growth'), currency_label)}",
    ]
    _append_assumptions_and_rounding(lines, execution)
    lines.append(DETERMINISTIC_SUMMARY_SCOPE_NOTE)
    return "\n".join(lines)


def _format_loan_emi(
    execution: ToolExecutionResult,
    currency_label: str | None,
) -> str:
    """Deterministic summary for `calculate_loan_emi`."""
    data = execution.result or {}
    lines: list[str] = [
        "Deterministic Calculator Summary — Loan EMI (calculate_loan_emi)",
        "Currency: " + (currency_label.strip() if currency_label and currency_label.strip() else "Not specified (currency-agnostic values)"),
        "Inputs:",
        f"- Loan principal: {_format_money(data.get('loan_principal'), currency_label)}",
        f"- Nominal annual interest rate: {format_exact_decimal_string(data.get('nominal_annual_rate_percent'))}% (compounded monthly)",
        f"- Effective annual rate (EAR): {format_exact_decimal_string(data.get('effective_annual_rate_percent'))}%",
        f"- Repayment duration: {format_exact_decimal_string(data.get('duration_months'))} monthly installment(s)",
        "Outputs:",
        f"- Monthly payment (EMI): {_format_money(data.get('monthly_payment'), currency_label)}",
        f"- Theoretical unrounded total repayment: {_format_money(data.get('total_repayment'), currency_label)}",
        f"- Theoretical unrounded total interest: {_format_money(data.get('total_interest'), currency_label)}",
        f"- Illustrative rounded-payment total repayment (not an actual lender amortization schedule): {_format_money(data.get('rounded_installment_total_repayment'), currency_label)}",
        f"- Illustrative rounded-payment total interest (not an actual lender amortization schedule): {_format_money(data.get('rounded_installment_total_interest'), currency_label)}",
    ]
    _append_assumptions_and_rounding(lines, execution)
    lines.append(DETERMINISTIC_SUMMARY_SCOPE_NOTE)
    return "\n".join(lines)


def _format_emergency_fund(
    execution: ToolExecutionResult,
    currency_label: str | None,
) -> str:
    """Deterministic summary for `calculate_emergency_fund`."""
    data = execution.result or {}
    monthly_contrib = data.get("monthly_savings_contribution")
    estimated_months = data.get("estimated_months_required")
    full_months = data.get("full_months_required")
    is_target_met = bool(data.get("is_target_met", False))

    contrib_line = (
        f"- Monthly savings contribution: {_format_money(monthly_contrib, currency_label)}"
        if monthly_contrib is not None
        else "- Monthly savings contribution: Not provided"
    )

    lines: list[str] = [
        "Deterministic Calculator Summary — Emergency Fund (calculate_emergency_fund)",
        "Currency: " + (currency_label.strip() if currency_label and currency_label.strip() else "Not specified (currency-agnostic values)"),
        "Inputs:",
        f"- Essential monthly expenses: {_format_money(data.get('essential_monthly_expenses'), currency_label)}",
        f"- Target coverage: {format_exact_decimal_string(data.get('target_months'))} month(s)",
        f"- Existing emergency savings: {_format_money(data.get('existing_savings'), currency_label)}",
        contrib_line,
        "Outputs:",
        f"- Target emergency fund: {_format_money(data.get('target_emergency_fund'), currency_label)}",
        f"- Remaining funding gap: {_format_money(data.get('remaining_funding_gap'), currency_label)}",
        f"- Surplus above target: {_format_money(data.get('surplus_amount'), currency_label)}",
        f"- Target already met: {'Yes' if is_target_met else 'No'}",
    ]

    if estimated_months is not None and full_months is not None:
        lines.append(
            f"- Estimated months required: {format_exact_decimal_string(estimated_months)} "
            f"(full whole months: {format_exact_decimal_string(full_months)})"
        )
    else:
        lines.append(
            "- Estimated months required: Unavailable (no positive monthly savings contribution provided)"
        )

    _append_assumptions_and_rounding(lines, execution)
    lines.append(DETERMINISTIC_SUMMARY_SCOPE_NOTE)
    return "\n".join(lines)


def _format_savings_goal(
    execution: ToolExecutionResult,
    currency_label: str | None,
) -> str:
    """Deterministic summary for `calculate_savings_goal`."""
    data = execution.result or {}
    is_achieved = bool(data.get("is_already_achieved", False))
    minor_decimals = (
        execution.currency.minor_unit_decimals
        if execution.currency is not None
        else 2
    )
    minor_unit_label = "1" if minor_decimals == 0 else ("0." + "0" * (minor_decimals - 1) + "1")
    lines: list[str] = [
        "Deterministic Calculator Summary — Savings Goal (calculate_savings_goal)",
        "Currency: " + (currency_label.strip() if currency_label and currency_label.strip() else "Not specified (currency-agnostic values)"),
        "Inputs:",
        f"- Target amount: {_format_money(data.get('target_amount'), currency_label)}",
        f"- Existing savings: {_format_money(data.get('existing_savings'), currency_label)}",
        f"- Duration: {format_exact_decimal_string(data.get('duration_months'))} month(s)",
        f"- Nominal annual return rate: {format_exact_decimal_string(data.get('nominal_annual_return_rate_percent'))}% (compounded monthly)",
        f"- Effective annual rate (EAR): {format_exact_decimal_string(data.get('effective_annual_rate_percent'))}%",
        f"- Contribution timing: {_format_timing_label(data.get('contribution_timing'))}",
        "Outputs (illustrative, growth not guaranteed):",
        f"- Goal already achieved without new contributions: {'Yes' if is_achieved else 'No'}",
        f"- Actionable minimum monthly contribution (rounded up to {minor_unit_label} if needed to prevent shortfall): {_format_money(data.get('required_monthly_contribution'), currency_label)}",
        f"- Theoretical half-up monthly contribution: {_format_money(data.get('theoretical_monthly_contribution'), currency_label)}",
        f"- Projected new contributions: {_format_money(data.get('projected_new_contributions'), currency_label)}",
        f"- Projected total contributions (existing + new): {_format_money(data.get('projected_total_contributions'), currency_label)}",
        f"- Estimated investment growth: {_format_money(data.get('estimated_investment_growth'), currency_label)}",
        f"- Projected ending balance: {_format_money(data.get('projected_ending_balance'), currency_label)}",
    ]
    _append_assumptions_and_rounding(lines, execution)
    lines.append(DETERMINISTIC_SUMMARY_SCOPE_NOTE)
    return "\n".join(lines)


def _format_generic_tool_result(
    execution: ToolExecutionResult,
    currency_label: str | None,
) -> str:
    """Clean fallback formatter if an additional registered tool is formatted."""
    lines: list[str] = [
        f"Deterministic Calculator Summary ({execution.tool_name})",
        "Currency: " + (currency_label.strip() if currency_label and currency_label.strip() else "Not specified (currency-agnostic values)"),
    ]
    if execution.validated_inputs:
        lines.append("Inputs:")
        for key, value in execution.validated_inputs.items():
            lines.append(f"- {key}: {format_exact_decimal_string(value)}")
    if execution.result:
        lines.append("Outputs:")
        for key, value in execution.result.items():
            if key in {"assumptions", "rounding_convention"}:
                continue
            lines.append(f"- {key}: {format_exact_decimal_string(value)}")
    _append_assumptions_and_rounding(lines, execution)
    lines.append(DETERMINISTIC_SUMMARY_SCOPE_NOTE)
    return "\n".join(lines)


# Dispatch table mapping each registered calculator name to its specialized formatter.
_TOOL_FORMATTERS = {
    "calculate_compound_interest": _format_compound_interest,
    "calculate_recurring_investment": _format_recurring_investment,
    "calculate_loan_emi": _format_loan_emi,
    "calculate_emergency_fund": _format_emergency_fund,
    "calculate_savings_goal": _format_savings_goal,
}


def _resolve_formatter_currency_header(
    execution: ToolExecutionResult,
    currency_label: str | None,
) -> tuple[str | None, str]:
    """Resolve safe monetary prefix and human-readable currency header from structured metadata."""
    if currency_label and currency_label.strip():
        cleaned = currency_label.strip()
        return cleaned, cleaned

    ctx = execution.currency
    if ctx is None:
        return None, "Not specified (currency-agnostic values)"

    if ctx.is_resolved and ctx.code:
        return ctx.code, f"{ctx.code} ({ctx.minor_unit_decimals} decimal place(s))"
    if ctx.formatter_label:
        return ctx.formatter_label, f"{ctx.formatter_label} (ambiguous symbol — ISO currency unspecified)"
    return None, "Not specified (currency-agnostic values)"


def format_tool_execution_result(
    execution: ToolExecutionResult,
    *,
    currency_label: str | None = None,
) -> str:
    """Format a single `ToolExecutionResult` deterministically without invoking an LLM."""
    if execution.status != ToolExecutionStatus.SUCCESS or execution.result is None:
        error_message = (
            execution.error.message
            if execution.error is not None
            else "The calculator did not produce a valid result."
        )
        return (
            f"Deterministic Calculator Error ({execution.tool_name}): {error_message}"
        )

    effective_label, header_label = _resolve_formatter_currency_header(execution, currency_label)
    formatter_fn = _TOOL_FORMATTERS.get(execution.tool_name, _format_generic_tool_result)
    formatted = formatter_fn(execution, effective_label)
    if effective_label and header_label != effective_label:
        formatted = formatted.replace(f"Currency: {effective_label}", f"Currency: {header_label}", 1)
    return formatted


def format_successful_tool_results(
    executions: Sequence[ToolExecutionResult],
    *,
    currency_label: str | None = None,
) -> str | None:
    """Format all successful calculator results in order, returning None if none succeeded."""
    successful_blocks: list[str] = [
        format_tool_execution_result(execution, currency_label=currency_label)
        for execution in executions
        if execution.status == ToolExecutionStatus.SUCCESS and execution.result is not None
    ]
    if not successful_blocks:
        return None
    return "\n\n".join(successful_blocks)
