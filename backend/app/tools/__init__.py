"""Provider-independent financial tools registry, formatter, and execution layer."""

from app.tools.dispatcher import ToolDispatcher, parse_tool_arguments
from app.tools.financial_tools import (
    FINANCIAL_TOOL_DEFINITIONS,
    create_financial_tool_dispatcher,
    create_financial_tool_registry,
)
from app.tools.formatter import (
    DETERMINISTIC_SUMMARY_SCOPE_NOTE,
    format_exact_decimal_string,
    format_successful_tool_results,
    format_tool_execution_result,
)
from app.tools.models import (
    MAX_TOOL_ARGUMENT_PAYLOAD_BYTES,
    ToolDefinition,
    ToolErrorDetail,
    ToolExecutionResult,
    ToolExecutionStatus,
    serialize_model_decimal_safe,
)
from app.tools.registry import (
    EXACT_NON_NEGATIVE_DECIMAL_PATTERN,
    UNSUPPORTED_LLM_SCHEMA_KEYS,
    ToolRegistry,
    build_llm_compatible_parameters_schema,
    find_unsupported_schema_constructs,
)

__all__ = [
    "DETERMINISTIC_SUMMARY_SCOPE_NOTE",
    "EXACT_NON_NEGATIVE_DECIMAL_PATTERN",
    "FINANCIAL_TOOL_DEFINITIONS",
    "MAX_TOOL_ARGUMENT_PAYLOAD_BYTES",
    "ToolDefinition",
    "ToolDispatcher",
    "ToolErrorDetail",
    "ToolExecutionResult",
    "ToolExecutionStatus",
    "ToolRegistry",
    "UNSUPPORTED_LLM_SCHEMA_KEYS",
    "build_llm_compatible_parameters_schema",
    "create_financial_tool_dispatcher",
    "create_financial_tool_registry",
    "find_unsupported_schema_constructs",
    "format_exact_decimal_string",
    "format_successful_tool_results",
    "format_tool_execution_result",
    "parse_tool_arguments",
    "serialize_model_decimal_safe",
]
