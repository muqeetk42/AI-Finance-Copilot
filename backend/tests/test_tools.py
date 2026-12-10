"""Comprehensive offline unit tests for Finance Copilot's Phase 3.2 tool layer.

Covers tool registration, uniqueness, provider-independent JSON schema export,
unsupported-construct auditing, Decimal-safe JSON parsing and serialization,
exact numerical parity with direct calculator calls, security rejections
(unknown tools, duplicate JSON keys, NaN/Infinity, oversized payloads, invalid
arguments, sanitized execution errors), and AST checks confirming zero dynamic
code execution and zero Groq/LLM SDK imports.
"""

import ast
from decimal import Decimal
import json
from pathlib import Path
from typing import Any

from pydantic import BaseModel
import pytest

from app.finance import (
    CompoundInterestInput,
    CompoundingFrequency,
    ContributionTiming,
    EmergencyFundInput,
    LoanEMIInput,
    RecurringInvestmentInput,
    SavingsGoalInput,
    calculate_compound_interest,
    calculate_emergency_fund,
    calculate_loan_emi,
    calculate_recurring_investment,
    calculate_savings_goal,
)
from app.tools import (
    MAX_TOOL_ARGUMENT_PAYLOAD_BYTES,
    ToolDefinition,
    ToolDispatcher,
    ToolExecutionStatus,
    ToolRegistry,
    create_financial_tool_dispatcher,
    create_financial_tool_registry,
    find_unsupported_schema_constructs,
)


def _assert_no_binary_floats_anywhere(value: Any, path: str = "root") -> None:
    """Recursively assert that no Python `float` appears anywhere in a result structure."""
    assert not isinstance(value, float), f"Unexpected binary float found at {path}: {value!r}"
    if isinstance(value, dict):
        for key, item in value.items():
            _assert_no_binary_floats_anywhere(item, f"{path}.{key}")
    elif isinstance(value, (list, tuple)):
        for index, item in enumerate(value):
            _assert_no_binary_floats_anywhere(item, f"{path}[{index}]")


# ------------------------------------------------------------------------------
# 1. Registration, Uniqueness & Schema Generation Tests
# ------------------------------------------------------------------------------


def test_all_five_financial_tools_are_registered_with_unique_names() -> None:
    """Verify all five deterministic calculators are registered under exact expected names."""
    registry = create_financial_tool_registry()

    expected_names = [
        "calculate_compound_interest",
        "calculate_recurring_investment",
        "calculate_loan_emi",
        "calculate_emergency_fund",
        "calculate_savings_goal",
    ]
    assert registry.list_tool_names() == expected_names
    assert len(registry.list_tools()) == 5
    for name in expected_names:
        assert registry.has_tool(name) is True
        tool_def = registry.get(name)
        assert tool_def is not None
        assert "guaranteed" not in tool_def.description.lower() or "not guaranteed" in tool_def.description.lower() or "never guaranteed" in tool_def.description.lower()


def test_registry_rejects_duplicate_and_invalid_tool_names() -> None:
    """Verify duplicate tool names and malformed tool identifiers raise ValueError."""
    registry = create_financial_tool_registry()
    existing_tool = registry.get("calculate_loan_emi")
    assert existing_tool is not None

    with pytest.raises(ValueError, match="already registered"):
        registry.register(existing_tool)

    with pytest.raises(ValueError, match="Invalid tool name"):
        ToolDefinition(
            name="Invalid-Tool Name!",
            description="Invalid name test",
            input_model=LoanEMIInput,
            output_model=existing_tool.output_model,
            handler=calculate_loan_emi,
        )


def test_exported_schemas_have_correct_required_optional_enums_and_no_unsupported_constructs() -> None:
    """Verify exported LLM function schemas are flat, exact, strict, and construct-clean."""
    registry = create_financial_tool_registry()
    exported_schemas = registry.export_all_function_tool_schemas()
    assert len(exported_schemas) == 5

    schemas_by_name = {
        item["function"]["name"]: item for item in exported_schemas
    }

    for tool_name, schema in schemas_by_name.items():
        issues = find_unsupported_schema_constructs(schema)
        assert issues == [], f"Schema for {tool_name} had unsupported constructs: {issues}"
        # Confirm JSON round-trip cleanly.
        json.dumps(schema)

    # Check exact required vs. optional parameters across all 5 tools.
    expected_required = {
        "calculate_compound_interest": [
            "principal",
            "nominal_annual_rate_percent",
            "duration_years",
            "compounding_frequency",
        ],
        "calculate_recurring_investment": [
            "initial_investment",
            "monthly_contribution",
            "nominal_annual_return_rate_percent",
            "months",
        ],
        "calculate_loan_emi": [
            "principal",
            "nominal_annual_rate_percent",
            "duration_months",
        ],
        "calculate_emergency_fund": [
            "essential_monthly_expenses",
            "target_months",
        ],
        "calculate_savings_goal": [
            "target_amount",
            "duration_months",
        ],
    }

    for tool_name, required_list in expected_required.items():
        params_block = schemas_by_name[tool_name]["function"]["parameters"]
        assert params_block["required"] == required_list
        assert params_block["additionalProperties"] is False

    # Verify enums are explicitly inlined without $ref/$defs.
    ci_props = schemas_by_name["calculate_compound_interest"]["function"]["parameters"]["properties"]
    assert ci_props["compounding_frequency"]["enum"] == [
        "annually",
        "semiannually",
        "quarterly",
        "monthly",
        "weekly",
        "daily",
    ]
    assert ci_props["principal"]["type"] == "string"
    assert "pattern" in ci_props["principal"]

    sip_props = schemas_by_name["calculate_recurring_investment"]["function"]["parameters"]["properties"]
    assert sip_props["contribution_timing"]["enum"] == [
        "end_of_month",
        "beginning_of_month",
    ]
    assert "contribution_timing" not in schemas_by_name["calculate_recurring_investment"]["function"]["parameters"]["required"]

    # Verify optional nullable Decimal (`monthly_savings_contribution`) exported cleanly without `ge`/`le` or `anyOf`.
    ef_props = schemas_by_name["calculate_emergency_fund"]["function"]["parameters"]["properties"]
    assert ef_props["monthly_savings_contribution"]["type"] == "string"
    assert "monthly_savings_contribution" not in schemas_by_name["calculate_emergency_fund"]["function"]["parameters"]["required"]


# ------------------------------------------------------------------------------
# 2. Successful Dispatch & Exact Parity with Direct Calculator Calls
# ------------------------------------------------------------------------------


def test_dispatch_all_five_calculators_matches_direct_calls_exactly() -> None:
    """Verify every registered calculator matches direct Python execution to the exact string."""
    dispatcher = create_financial_tool_dispatcher()

    # 1. Compound Interest (via raw JSON string)
    ci_direct = calculate_compound_interest(
        CompoundInterestInput(
            principal="1000",
            nominal_annual_rate_percent="5",
            duration_years="3",
            compounding_frequency=CompoundingFrequency.ANNUALLY,
        )
    )
    ci_dispatched = dispatcher.dispatch(
        "calculate_compound_interest",
        '{"principal": "1000", "nominal_annual_rate_percent": "5", "duration_years": "3", "compounding_frequency": "annually"}',
    )
    assert ci_dispatched.status == ToolExecutionStatus.SUCCESS
    assert ci_dispatched.source == "deterministic_calculator"
    assert ci_dispatched.error is None
    assert ci_dispatched.result is not None
    assert ci_dispatched.result["future_value"] == str(ci_direct.future_value) == "1157.63"
    assert ci_dispatched.result["total_interest_earned"] == str(ci_direct.total_interest_earned) == "157.63"
    assert ci_dispatched.rounding_convention is not None
    assert len(ci_dispatched.assumptions) >= 1
    _assert_no_binary_floats_anywhere(ci_dispatched.model_dump())

    # 2. Recurring Investment (via raw JSON containing exact JSON decimal literals parsed via parse_float=Decimal)
    sip_direct = calculate_recurring_investment(
        RecurringInvestmentInput(
            initial_investment="5000",
            monthly_contribution="200",
            nominal_annual_return_rate_percent="6",
            months=60,
            contribution_timing=ContributionTiming.END_OF_MONTH,
        )
    )
    sip_dispatched = dispatcher.dispatch(
        "calculate_recurring_investment",
        '{"initial_investment": 5000.00, "monthly_contribution": 200.00, "nominal_annual_return_rate_percent": 6.0, "months": 60, "contribution_timing": "end_of_month"}',
    )
    assert sip_dispatched.status == ToolExecutionStatus.SUCCESS
    assert sip_dispatched.result is not None
    assert sip_dispatched.result["future_value"] == str(sip_direct.future_value) == "20698.26"
    assert sip_dispatched.result["total_contributed_capital"] == str(sip_direct.total_contributed_capital) == "17000.00"
    assert sip_dispatched.result["estimated_investment_growth"] == str(sip_direct.estimated_investment_growth) == "3698.26"
    _assert_no_binary_floats_anywhere(sip_dispatched.model_dump())

    # 3. Loan EMI (via Python dict)
    loan_direct = calculate_loan_emi(
        LoanEMIInput(principal="15000", nominal_annual_rate_percent="8", duration_months=36)
    )
    loan_dispatched = dispatcher.dispatch(
        "calculate_loan_emi",
        {"principal": "15000", "nominal_annual_rate_percent": "8", "duration_months": 36},
    )
    assert loan_dispatched.status == ToolExecutionStatus.SUCCESS
    assert loan_dispatched.result is not None
    assert loan_dispatched.result["monthly_payment"] == str(loan_direct.monthly_payment) == "470.05"
    assert loan_dispatched.result["total_repayment"] == str(loan_direct.total_repayment) == "16921.64"
    assert loan_dispatched.result["rounded_installment_total_repayment"] == str(loan_direct.rounded_installment_total_repayment) == "16921.80"
    _assert_no_binary_floats_anywhere(loan_dispatched.model_dump())

    # 4. Emergency Fund (via Python dict)
    ef_direct = calculate_emergency_fund(
        EmergencyFundInput(
            essential_monthly_expenses="2500",
            target_months="6",
            existing_savings="3000",
            monthly_savings_contribution="600",
        )
    )
    ef_dispatched = dispatcher.dispatch(
        "calculate_emergency_fund",
        {
            "essential_monthly_expenses": "2500",
            "target_months": "6",
            "existing_savings": "3000",
            "monthly_savings_contribution": "600",
        },
    )
    assert ef_dispatched.status == ToolExecutionStatus.SUCCESS
    assert ef_dispatched.result is not None
    assert ef_dispatched.result["target_emergency_fund"] == str(ef_direct.target_emergency_fund) == "15000.00"
    assert ef_dispatched.result["remaining_funding_gap"] == str(ef_direct.remaining_funding_gap) == "12000.00"
    assert ef_dispatched.result["estimated_months_required"] == str(ef_direct.estimated_months_required) == "20.00"
    _assert_no_binary_floats_anywhere(ef_dispatched.model_dump())

    # 5. Savings Goal (via raw JSON string — verifies actionable upward rounding too)
    sg_direct = calculate_savings_goal(
        SavingsGoalInput(
            target_amount="10000",
            existing_savings="0",
            duration_months=12,
            nominal_annual_return_rate_percent="0",
        )
    )
    sg_dispatched = dispatcher.dispatch(
        "calculate_savings_goal",
        '{"target_amount": "10000", "existing_savings": "0", "duration_months": 12, "nominal_annual_return_rate_percent": "0"}',
    )
    assert sg_dispatched.status == ToolExecutionStatus.SUCCESS
    assert sg_dispatched.result is not None
    assert sg_dispatched.result["theoretical_monthly_contribution"] == str(sg_direct.theoretical_monthly_contribution) == "833.33"
    assert sg_dispatched.result["required_monthly_contribution"] == str(sg_direct.required_monthly_contribution) == "833.34"
    assert sg_dispatched.result["projected_ending_balance"] == str(sg_direct.projected_ending_balance) == "10000.08"
    _assert_no_binary_floats_anywhere(sg_dispatched.model_dump())


# ------------------------------------------------------------------------------
# 3. Security, Malformed JSON, Bounds & Sanitized Error Handling Tests
# ------------------------------------------------------------------------------


def test_dispatcher_rejects_unknown_or_unauthorized_tool_names() -> None:
    """Verify arbitrary or unregistered tool names are cleanly rejected."""
    dispatcher = create_financial_tool_dispatcher()

    for bad_tool in ("eval", "__import__", "os.system", "calculate_taxes", ""):
        res = dispatcher.dispatch(bad_tool, {})
        assert res.status == ToolExecutionStatus.ERROR
        assert res.error is not None
        assert res.error.code == "unknown_tool"
        assert res.result is None


def test_dispatcher_rejects_duplicate_keys_malformed_json_non_finite_and_oversized_payloads() -> None:
    """Verify raw JSON parsing guards block duplicate keys, NaN/Infinity, bad JSON, and huge payloads."""
    dispatcher = create_financial_tool_dispatcher()

    # Duplicate JSON keys
    dup_res = dispatcher.dispatch(
        "calculate_emergency_fund",
        '{"essential_monthly_expenses": "2500", "essential_monthly_expenses": "5000", "target_months": "6"}',
    )
    assert dup_res.status == ToolExecutionStatus.ERROR
    assert dup_res.error is not None
    assert dup_res.error.code == "duplicate_json_keys"

    # Malformed JSON
    malformed_res = dispatcher.dispatch("calculate_loan_emi", '{"principal": "15000",')
    assert malformed_res.status == ToolExecutionStatus.ERROR
    assert malformed_res.error is not None
    assert malformed_res.error.code == "invalid_json"

    # Non-finite JSON constants (NaN, Infinity, -Infinity)
    for bad_const in ("NaN", "Infinity", "-Infinity"):
        const_res = dispatcher.dispatch(
            "calculate_loan_emi",
            f'{{"principal": {bad_const}, "nominal_annual_rate_percent": "8", "duration_months": 36}}',
        )
        assert const_res.status == ToolExecutionStatus.ERROR
        assert const_res.error is not None
        assert const_res.error.code == "non_finite_json_number"

    # Non-object JSON top-level value
    array_res = dispatcher.dispatch("calculate_loan_emi", '["15000", "8", 36]')
    assert array_res.status == ToolExecutionStatus.ERROR
    assert array_res.error is not None
    assert array_res.error.code == "invalid_arguments_type"

    # Oversized argument payload (> 16 KB)
    oversized_json = '{"principal": "' + ("9" * (MAX_TOOL_ARGUMENT_PAYLOAD_BYTES + 100)) + '"}'
    oversized_res = dispatcher.dispatch("calculate_loan_emi", oversized_json)
    assert oversized_res.status == ToolExecutionStatus.ERROR
    assert oversized_res.error is not None
    assert oversized_res.error.code == "payload_too_large"


def test_dispatcher_rejects_missing_extra_binary_float_and_out_of_bounds_arguments() -> None:
    """Verify Pydantic validation errors and computational bounds surface cleanly."""
    dispatcher = create_financial_tool_dispatcher()

    # Missing required parameter
    missing_res = dispatcher.dispatch("calculate_loan_emi", {"principal": "15000"})
    assert missing_res.status == ToolExecutionStatus.ERROR
    assert missing_res.error is not None
    assert missing_res.error.code == "validation_error"
    assert len(missing_res.error.field_errors) >= 1

    # Unexpected extra argument (`extra='forbid'`)
    extra_res = dispatcher.dispatch(
        "calculate_loan_emi",
        {
            "principal": "15000",
            "nominal_annual_rate_percent": "8",
            "duration_months": 36,
            "currency": "USD",
        },
    )
    assert extra_res.status == ToolExecutionStatus.ERROR
    assert extra_res.error is not None
    assert extra_res.error.code == "validation_error"

    # Raw Python binary float in dict rejected
    float_res = dispatcher.dispatch(
        "calculate_loan_emi",
        {"principal": 15000.5, "nominal_annual_rate_percent": "8", "duration_months": 36},
    )
    assert float_res.status == ToolExecutionStatus.ERROR
    assert float_res.error is not None
    assert float_res.error.code == "validation_error"

    # Computational bound exceeded (principal > 1e12)
    overflow_res = dispatcher.dispatch(
        "calculate_compound_interest",
        {
            "principal": "1000000000001",
            "nominal_annual_rate_percent": "5",
            "duration_years": "3",
            "compounding_frequency": "annually",
        },
    )
    assert overflow_res.status == ToolExecutionStatus.ERROR
    assert overflow_res.error is not None
    assert overflow_res.error.code == "validation_error"


def test_dispatcher_sanitizes_unexpected_handler_execution_errors() -> None:
    """Verify unexpected runtime failures inside a handler never leak raw internal error text."""

    class DummyInput(BaseModel):
        value: str

    class DummyOutput(BaseModel):
        result: str

    def broken_handler(_params: DummyInput) -> DummyOutput:
        raise RuntimeError("INTERNAL_SECRET_TRACE_DO_NOT_LEAK")

    custom_registry = ToolRegistry()
    custom_registry.register(
        ToolDefinition(
            name="dummy_failing_tool",
            description="Synthetic test tool raising a runtime error.",
            input_model=DummyInput,
            output_model=DummyOutput,
            handler=broken_handler,
        )
    )
    dispatcher = ToolDispatcher(registry=custom_registry)

    res = dispatcher.dispatch("dummy_failing_tool", {"value": "test"})
    assert res.status == ToolExecutionStatus.ERROR
    assert res.error is not None
    assert res.error.code == "execution_error"
    assert "INTERNAL_SECRET_TRACE_DO_NOT_LEAK" not in res.model_dump_json()


def test_tools_package_has_no_dynamic_code_execution_and_no_llm_provider_imports() -> None:
    """AST security audit: confirm zero eval/exec/importlib and zero groq/fastapi/app.llm imports."""
    tools_dir = Path(__file__).resolve().parents[1] / "app" / "tools"
    forbidden_import_prefixes = (
        "groq",
        "openai",
        "langchain",
        "langgraph",
        "fastapi",
        "httpx",
        "importlib",
        "subprocess",
        "app.llm",
        "app.api",
        "app.services",
    )
    forbidden_call_names = {"eval", "exec", "compile", "__import__"}

    py_files = list(tools_dir.glob("*.py"))
    assert len(py_files) == 5

    for py_file in py_files:
        parsed_tree = ast.parse(py_file.read_text(encoding="utf-8"))
        for node in ast.walk(parsed_tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert not alias.name.startswith(forbidden_import_prefixes), (
                        f"Forbidden import '{alias.name}' in {py_file.name}"
                    )
            elif isinstance(node, ast.ImportFrom) and node.module:
                assert not node.module.startswith(forbidden_import_prefixes), (
                    f"Forbidden import '{node.module}' in {py_file.name}"
                )
            elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                assert node.func.id not in forbidden_call_names, (
                    f"Forbidden dynamic execution call '{node.func.id}' in {py_file.name}"
                )
