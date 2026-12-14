"""Safe, Decimal-exact tool dispatcher for Finance Copilot (Phase 3.2).

Responsibilities:
1. Verify requested tool names against the explicit `ToolRegistry` allowlist.
2. Parse raw JSON arguments using `json.loads(..., parse_float=Decimal)` while
   rejecting `NaN`, `Infinity`, duplicate JSON keys, malformed JSON, and oversized
   argument payloads — never converting numbers through binary Python `float`.
3. Validate arguments strictly via the registered Pydantic financial input model.
4. Execute ONLY explicitly registered Python callables (never dynamic imports,
   `eval`, `exec`, or arbitrary user/LLM code).
5. Return structured, Decimal-string-serialized `ToolExecutionResult` objects or
   sanitized error details without exposing stack traces or internal details.
"""

from collections.abc import Mapping, Sequence
from decimal import Decimal
import inspect
import json
import logging
from typing import Any

from pydantic import ValidationError

from app.finance.currency import (
    CurrencyContext,
    CurrencyResolutionStatus,
    make_unspecified_currency_context,
)
from app.finance.input_validation import (
    FinancialInputValidationReport,
    validate_extracted_tool_arguments,
)
from app.finance.models import FinancialCalculationError
from app.tools.models import (
    MAX_TOOL_ARGUMENT_PAYLOAD_BYTES,
    ToolErrorDetail,
    ToolExecutionResult,
    ToolExecutionStatus,
    serialize_model_decimal_safe,
)
from app.tools.registry import ToolRegistry

logger = logging.getLogger("finance_copilot.tools.dispatcher")


class _ToolArgumentParseError(Exception):
    """Internal exception carrying a structured error code and sanitized message."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code: str = code
        self.message: str = message


def _reject_non_finite_json_constant(constant_token: str) -> Any:
    """Block non-standard JSON constants (`NaN`, `Infinity`, `-Infinity`)."""
    raise _ToolArgumentParseError(
        code="non_finite_json_number",
        message=f"Non-finite JSON numeric constant '{constant_token}' is not allowed.",
    )


def _reject_duplicate_json_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    """Object hook that rejects duplicate JSON object keys to prevent ambiguous tool inputs."""
    parsed_object: dict[str, Any] = {}
    for key, value in pairs:
        if key in parsed_object:
            raise _ToolArgumentParseError(
                code="duplicate_json_keys",
                message=f"Duplicate JSON argument key detected: '{key}'.",
            )
        parsed_object[key] = value
    return parsed_object


def _estimate_mapping_payload_bytes(arguments_mapping: Mapping[str, Any]) -> int:
    """Measure approximate UTF-8 JSON payload size of a Python argument mapping safely."""
    try:
        serialized = json.dumps(
            dict(arguments_mapping),
            default=str,
            ensure_ascii=False,
        )
    except (TypeError, ValueError) as serialization_error:
        raise _ToolArgumentParseError(
            code="invalid_arguments_type",
            message="Tool arguments could not be serialized safely.",
        ) from serialization_error
    return len(serialized.encode("utf-8"))


def parse_tool_arguments(
    raw_arguments: str | Mapping[str, Any],
    *,
    max_payload_bytes: int = MAX_TOOL_ARGUMENT_PAYLOAD_BYTES,
) -> dict[str, Any]:
    """Safely parse raw JSON text or a Python mapping into a validated argument dict.

    Transport vs. Internal Arithmetic Distinction:
    - When `raw_arguments` is a JSON string, `json.loads(..., parse_float=Decimal)`
      converts JSON decimal literals directly into exact Python `Decimal` objects
      without passing through IEEE-754 binary floats.
    - When `raw_arguments` is a Python `dict`, raw Python `float` values remain
      untouched here so the Pydantic `ExactDecimal` validator rejects them cleanly.
    """
    if isinstance(raw_arguments, str):
        encoded_length = len(raw_arguments.encode("utf-8"))
        if encoded_length > max_payload_bytes:
            raise _ToolArgumentParseError(
                code="payload_too_large",
                message=(
                    f"Tool argument payload ({encoded_length} bytes) exceeds the maximum "
                    f"allowed limit of {max_payload_bytes} bytes."
                ),
            )
        if not raw_arguments.strip():
            raise _ToolArgumentParseError(
                code="invalid_json",
                message="Tool argument JSON string cannot be empty.",
            )
        try:
            decoded_payload = json.loads(
                raw_arguments,
                parse_float=Decimal,
                parse_constant=_reject_non_finite_json_constant,
                object_pairs_hook=_reject_duplicate_json_keys,
            )
        except _ToolArgumentParseError:
            raise
        except json.JSONDecodeError:
            raise _ToolArgumentParseError(
                code="invalid_json",
                message="Tool arguments contain malformed JSON.",
            ) from None

        if not isinstance(decoded_payload, dict):
            raise _ToolArgumentParseError(
                code="invalid_arguments_type",
                message="Tool arguments must decode to a JSON object mapping parameter names to values.",
            )
        return decoded_payload

    if isinstance(raw_arguments, Mapping):
        estimated_bytes = _estimate_mapping_payload_bytes(raw_arguments)
        if estimated_bytes > max_payload_bytes:
            raise _ToolArgumentParseError(
                code="payload_too_large",
                message=(
                    f"Tool argument payload ({estimated_bytes} bytes) exceeds the maximum "
                    f"allowed limit of {max_payload_bytes} bytes."
                ),
            )
        return dict(raw_arguments)

    raise _ToolArgumentParseError(
        code="invalid_arguments_type",
        message="Tool arguments must be provided as a JSON object string or dictionary.",
    )


def _format_pydantic_validation_errors(
    validation_error: ValidationError,
) -> list[dict[str, str]]:
    """Convert Pydantic validation errors into clean, structured `{field, message}` entries."""
    formatted_errors: list[dict[str, str]] = []
    for err in validation_error.errors():
        location_parts = [str(part) for part in err.get("loc", ())]
        field_path = ".".join(location_parts) if location_parts else "__root__"
        raw_msg = str(err.get("msg", "Invalid argument value."))
        formatted_errors.append({"field": field_path, "message": raw_msg})
    return formatted_errors


class ToolDispatcher:
    """Validated dispatcher executing only explicitly registered deterministic tools."""

    def __init__(
        self,
        registry: ToolRegistry,
        *,
        max_payload_bytes: int = MAX_TOOL_ARGUMENT_PAYLOAD_BYTES,
    ) -> None:
        self._registry: ToolRegistry = registry
        self._max_payload_bytes: int = max_payload_bytes

    def dispatch(
        self,
        tool_name: str,
        arguments: str | Mapping[str, Any],
        *,
        currency_context: CurrencyContext | None = None,
        user_message: str | None = None,
        same_topic_prior_user_texts: Sequence[str] = (),
    ) -> ToolExecutionResult:
        """Validate tool authorization and arguments, invoke calculator, and return structured output."""
        cleaned_tool_name = tool_name.strip() if isinstance(tool_name, str) else ""
        active_currency = currency_context or make_unspecified_currency_context()

        # Step 1: Reject unknown or unauthorized tool names immediately.
        tool_definition = self._registry.get(cleaned_tool_name)
        if tool_definition is None:
            return ToolExecutionResult(
                tool_name=cleaned_tool_name or "<invalid>",
                status=ToolExecutionStatus.ERROR,
                currency=active_currency,
                error=ToolErrorDetail(
                    code="unknown_tool",
                    message=(
                        f"Tool '{cleaned_tool_name}' is not registered or authorized. "
                        f"Available tools: {', '.join(self._registry.list_tool_names())}."
                    ),
                ),
            )

        # Reject conflicting currencies explicitly before executing any calculation.
        if active_currency.resolution_status == CurrencyResolutionStatus.CONFLICTING:
            return ToolExecutionResult(
                tool_name=tool_definition.name,
                status=ToolExecutionStatus.ERROR,
                currency=active_currency,
                error=ToolErrorDetail(
                    code="conflicting_currencies",
                    message=(
                        active_currency.ambiguity_note
                        or "Detected multiple conflicting currencies in one calculation."
                    ),
                ),
            )

        # Step 2: Parse raw JSON or dict safely without introducing binary floats.
        try:
            parsed_arguments = parse_tool_arguments(
                arguments,
                max_payload_bytes=self._max_payload_bytes,
            )
        except _ToolArgumentParseError as parse_error:
            return ToolExecutionResult(
                tool_name=tool_definition.name,
                status=ToolExecutionStatus.ERROR,
                currency=active_currency,
                error=ToolErrorDetail(
                    code=parse_error.code,
                    message=parse_error.message,
                ),
            )

        # Step 3: Validate parsed arguments strictly against the existing Pydantic input schema.
        try:
            validated_input_model = tool_definition.input_model.model_validate(
                parsed_arguments
            )
        except ValidationError as validation_error:
            field_errors = _format_pydantic_validation_errors(validation_error)
            first_summary = (
                f"{field_errors[0]['field']}: {field_errors[0]['message']}"
                if field_errors
                else "One or more tool arguments failed validation."
            )
            return ToolExecutionResult(
                tool_name=tool_definition.name,
                status=ToolExecutionStatus.ERROR,
                currency=active_currency,
                error=ToolErrorDetail(
                    code="validation_error",
                    message=f"Invalid arguments for '{tool_definition.name}': {first_summary}",
                    field_errors=field_errors,
                ),
            )

        # Step 3B (Phase 5.1C): Cross-check extracted arguments against explicit user text.
        validation_report: FinancialInputValidationReport | None = None
        if user_message and user_message.strip():
            serialized_validated = serialize_model_decimal_safe(validated_input_model)
            validation_report = validate_extracted_tool_arguments(
                tool_name=tool_definition.name,
                raw_arguments=parsed_arguments,
                validated_arguments=serialized_validated,
                current_user_message=user_message,
                same_topic_prior_user_texts=same_topic_prior_user_texts,
            )
            if not validation_report.is_valid_to_execute:
                logger.info(
                    "Tool '%s' blocked prior to execution by input validation (code=%s).",
                    tool_definition.name,
                    validation_report.error_code,
                )
                return ToolExecutionResult(
                    tool_name=tool_definition.name,
                    status=ToolExecutionStatus.ERROR,
                    currency=active_currency,
                    input_validation=validation_report,
                    error=ToolErrorDetail(
                        code=validation_report.error_code or "input_contradiction",
                        message=(
                            validation_report.summary_message
                            or "Extracted calculator arguments contradicted your stated inputs."
                        ),
                        field_errors=list(validation_report.conflicting_fields),
                    ),
                )

        # Step 4: Execute the explicitly registered deterministic calculator callable.
        try:
            handler_sig = inspect.signature(tool_definition.handler)
            handler_kwargs: dict[str, Any] = {}
            if "minor_unit_decimals" in handler_sig.parameters:
                handler_kwargs["minor_unit_decimals"] = active_currency.minor_unit_decimals
            if "currency_code" in handler_sig.parameters:
                handler_kwargs["currency_code"] = active_currency.code

            calculator_output = tool_definition.handler(validated_input_model, **handler_kwargs)
            if not isinstance(calculator_output, tool_definition.output_model):
                raise TypeError(
                    f"Tool handler returned unexpected output type '{type(calculator_output).__name__}'."
                )

            serialized_inputs = serialize_model_decimal_safe(validated_input_model)
            serialized_output = serialize_model_decimal_safe(calculator_output)
        except FinancialCalculationError as domain_error:
            # Return clean, controlled precision or numerical-bounds errors without stack traces.
            logger.info(
                "Tool '%s' returned controlled numerical error (code=%s).",
                tool_definition.name,
                domain_error.error_code,
            )
            return ToolExecutionResult(
                tool_name=tool_definition.name,
                status=ToolExecutionStatus.ERROR,
                currency=active_currency,
                error=ToolErrorDetail(
                    code=domain_error.error_code,
                    message=str(domain_error),
                ),
            )
        except Exception as execution_error:
            # Never expose raw exception messages or tracebacks across tool boundaries.
            logger.warning(
                "Tool '%s' failed during execution (error_type=%s).",
                tool_definition.name,
                type(execution_error).__name__,
            )
            return ToolExecutionResult(
                tool_name=tool_definition.name,
                status=ToolExecutionStatus.ERROR,
                currency=active_currency,
                error=ToolErrorDetail(
                    code="execution_error",
                    message=(
                        f"An internal calculation error occurred while executing "
                        f"'{tool_definition.name}'."
                    ),
                ),
            )

        # Extract top-level assumptions and rounding policy for explicit provenance.
        assumptions = list(serialized_output.get("assumptions", []))
        if active_currency.ambiguity_note and active_currency.ambiguity_note not in assumptions:
            assumptions.append(active_currency.ambiguity_note)
        rounding_convention = serialized_output.get("rounding_convention")

        return ToolExecutionResult(
            tool_name=tool_definition.name,
            status=ToolExecutionStatus.SUCCESS,
            validated_inputs=serialized_inputs,
            result=serialized_output,
            assumptions=assumptions,
            rounding_convention=rounding_convention,
            currency=active_currency,
            input_validation=validation_report,
        )
