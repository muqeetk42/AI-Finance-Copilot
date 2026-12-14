"""Typed models and Decimal-safe serialization helpers for Finance Copilot's tool layer.

Design Principles:
- Provider-independent: imports zero LLM SDKs (no Groq, OpenAI, or LangChain).
- Exact numerical fidelity: all `Decimal` values serialize as exact decimal strings
  (preserving scale such as `"1157.63"` and `"5.0000"`) and binary `float` values
  are actively blocked from appearing in serialized financial results.
- Clear provenance: every `ToolExecutionResult` carries `source="deterministic_calculator"`
  so deterministic calculation outputs remain distinguishable from AI-generated text.
"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from decimal import Decimal
from enum import Enum
import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.finance.currency import CurrencyContext
from app.finance.input_validation import FinancialInputValidationReport
from app.finance.models import format_decimal_fixed

# Valid tool name pattern: lowercase snake_case identifier (2 to 64 characters).
TOOL_NAME_PATTERN = re.compile(r"^[a-z][a-z0-9_]{1,63}$")

# Hard upper bound on serialized tool argument payload size (16 KB).
MAX_TOOL_ARGUMENT_PAYLOAD_BYTES: int = 16384


class ToolExecutionStatus(str, Enum):
    """Explicit execution status returned by the tool dispatcher."""

    SUCCESS = "success"
    ERROR = "error"


class ToolErrorDetail(BaseModel):
    """Sanitized, structured error details returned when tool dispatch fails."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    code: str = Field(
        ...,
        description=(
            "Stable machine-readable error code (e.g., 'unknown_tool', 'invalid_json', "
            "'duplicate_json_keys', 'payload_too_large', 'validation_error', 'execution_error')."
        ),
    )
    message: str = Field(
        ...,
        description="Clean, human-readable error explanation free of stack traces or secrets.",
    )
    field_errors: list[dict[str, str]] = Field(
        default_factory=list,
        description="Optional per-field validation details when input validation fails.",
    )


class ToolExecutionResult(BaseModel):
    """Structured result envelope returned by `ToolDispatcher.dispatch()`."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    tool_name: str = Field(
        ...,
        description="Name of the requested tool.",
    )
    status: ToolExecutionStatus = Field(
        ...,
        description="Whether tool execution succeeded ('success') or failed ('error').",
    )
    source: Literal["deterministic_calculator"] = Field(
        default="deterministic_calculator",
        description="Explicit provenance marker distinguishing calculator outputs from AI prose.",
    )
    validated_inputs: dict[str, Any] | None = Field(
        default=None,
        description="Validated input parameters with Decimals serialized as exact strings.",
    )
    result: dict[str, Any] | None = Field(
        default=None,
        description="Deterministic calculator outputs with Decimals serialized as exact strings.",
    )
    assumptions: list[str] = Field(
        default_factory=list,
        description="Explicit mathematical and domain assumptions applied by the calculator.",
    )
    rounding_convention: str | None = Field(
        default=None,
        description="Documented precision and monetary rounding policy applied.",
    )
    currency: CurrencyContext | None = Field(
        default=None,
        description="Backend-resolved structured currency context carried per calculation.",
    )
    input_validation: FinancialInputValidationReport | None = Field(
        default=None,
        description="Deterministic cross-check of extracted inputs against explicit user text.",
    )
    error: ToolErrorDetail | None = Field(
        default=None,
        description="Sanitized error details populated only when `status == 'error'`.",
    )


@dataclass(frozen=True)
class ToolDefinition:
    """Explicit, immutable registration record for a deterministic tool.

    Reuses the existing Pydantic financial input and output schemas directly as
    the single source of truth — never duplicating formulas or validation rules.
    """

    name: str
    description: str
    input_model: type[BaseModel]
    output_model: type[BaseModel]
    handler: Callable[[Any], BaseModel]
    category: str = "financial_calculation"
    field_descriptions: Mapping[str, str] | None = None

    def __post_init__(self) -> None:
        if not TOOL_NAME_PATTERN.match(self.name):
            raise ValueError(
                f"Invalid tool name '{self.name}'. Tool names must match {TOOL_NAME_PATTERN.pattern}."
            )
        if not self.description.strip():
            raise ValueError(f"Tool '{self.name}' must have a non-empty description.")
        if not (isinstance(self.input_model, type) and issubclass(self.input_model, BaseModel)):
            raise TypeError(f"Tool '{self.name}' input_model must be a Pydantic BaseModel subclass.")
        if not (isinstance(self.output_model, type) and issubclass(self.output_model, BaseModel)):
            raise TypeError(f"Tool '{self.name}' output_model must be a Pydantic BaseModel subclass.")
        if not callable(self.handler):
            raise TypeError(f"Tool '{self.name}' handler must be callable.")
        if self.field_descriptions is not None:
            unknown_keys = set(self.field_descriptions) - set(self.input_model.model_fields)
            if unknown_keys:
                raise ValueError(
                    f"Tool '{self.name}' field_descriptions contains unknown field(s): "
                    f"{sorted(unknown_keys)}."
                )

    @property
    def required_parameters(self) -> list[str]:
        """Return required field names directly from the Pydantic input schema."""
        return [
            field_name
            for field_name, field_info in self.input_model.model_fields.items()
            if field_info.is_required()
        ]

    @property
    def optional_parameters(self) -> list[str]:
        """Return optional field names directly from the Pydantic input schema."""
        return [
            field_name
            for field_name, field_info in self.input_model.model_fields.items()
            if not field_info.is_required()
        ]


def _serialize_value_decimal_safe(value: Any) -> Any:
    """Recursively convert values into exact JSON-safe primitives without binary floats."""
    if isinstance(value, float):
        raise TypeError(
            "Binary float detected while serializing deterministic financial tool output. "
            "All financial numbers must remain Decimal or int."
        )
    if isinstance(value, Decimal):
        if not value.is_finite():
            raise ValueError("Cannot serialize non-finite Decimal value.")
        return format_decimal_fixed(value)
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, BaseModel):
        return serialize_model_decimal_safe(value)
    if isinstance(value, dict):
        return {str(k): _serialize_value_decimal_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_serialize_value_decimal_safe(item) for item in value]
    return value


def serialize_model_decimal_safe(model: BaseModel) -> dict[str, Any]:
    """Serialize a Pydantic model to a dict where every Decimal is an exact string."""
    raw_dict = model.model_dump(mode="python")
    return {
        field_name: _serialize_value_decimal_safe(field_value)
        for field_name, field_value in raw_dict.items()
    }
