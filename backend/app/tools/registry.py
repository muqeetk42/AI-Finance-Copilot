"""Provider-independent tool registry and LLM-compatible JSON schema exporter.

Generates clean, flat JSON-Schema function-tool definitions directly from our
existing Pydantic input models while eliminating fragile or provider-unsupported
schema constructs (`$ref`, `$defs`, nested `anyOf`, and Pydantic-specific `ge`/`le`
keys) and representing `Decimal` parameters unambiguously as exact decimal strings.
"""

from decimal import Decimal
from enum import Enum
import types
from typing import Annotated, Any, Union, get_args, get_origin

from pydantic import BaseModel

from app.tools.models import ToolDefinition

# Regex matching non-negative exact decimal strings (for example: "1000", "5.25", "0").
EXACT_NON_NEGATIVE_DECIMAL_PATTERN: str = r"^\d+(?:\.\d+)?$"

# Schema constructs commonly rejected or inconsistently handled by LLM tool-calling APIs.
UNSUPPORTED_LLM_SCHEMA_KEYS: frozenset[str] = frozenset(
    {"$ref", "$defs", "anyOf", "oneOf", "allOf", "not", "patternProperties", "ge", "le", "gt", "lt"}
)


def _unwrap_optional_annotation(annotation: Any) -> tuple[Any, bool]:
    """Unwrap `T | None`, `Optional[T]`, and `Annotated[T, ...]` wrappers to the core Python type."""
    current = annotation
    is_nullable = False
    while True:
        origin = get_origin(current)
        if origin is Annotated:
            current = get_args(current)[0]
            continue
        if origin in (Union, types.UnionType):
            args = get_args(current)
            non_none_args = [arg for arg in args if arg is not type(None)]
            if len(non_none_args) < len(args):
                is_nullable = True
            if len(non_none_args) == 1:
                current = non_none_args[0]
                continue
        break
    return current, is_nullable


def _extract_numeric_bounds_from_metadata(metadata_items: list[Any]) -> dict[str, Any]:
    """Read `ge`, `gt`, `le`, `lt` constraints declared on Pydantic `Field(...)` metadata."""
    bounds: dict[str, Any] = {}
    for meta in metadata_items:
        for attr_name in ("ge", "gt", "le", "lt"):
            attr_val = getattr(meta, attr_name, None)
            if attr_val is not None:
                bounds[attr_name] = attr_val
    return bounds


def build_llm_compatible_parameters_schema(
    input_model: type[BaseModel],
) -> dict[str, Any]:
    """Export an LLM-friendly, flat JSON Schema object from a Pydantic input model.

    Design Guarantees:
    - Uses `input_model.model_json_schema()` and `input_model.model_fields` as the
      single source of truth (never duplicating field names or bounds manually).
    - Inlines all Enum values directly as `{"type": "string", "enum": [...]}` with
      zero `$ref` or `$defs` indirection.
    - Represents every `Decimal` input unambiguously as an exact decimal `string`
      so LLM JSON tool calls never pass imprecise binary floats.
    - Sets `"additionalProperties": false` so unknown arguments are rejected.
    """
    # Invoke Pydantic's native schema generator to verify schema validity and capture defaults.
    raw_pydantic_schema = input_model.model_json_schema()
    properties_schema: dict[str, Any] = {}
    required_fields: list[str] = []

    for field_name, field_info in input_model.model_fields.items():
        inner_type, is_nullable = _unwrap_optional_annotation(field_info.annotation)
        bounds = _extract_numeric_bounds_from_metadata(list(field_info.metadata))
        base_description = (field_info.description or "").strip()

        if field_info.is_required():
            required_fields.append(field_name)

        # Build a clean, flat JSON Schema property tailored to the underlying Python type.
        property_spec: dict[str, Any]

        if isinstance(inner_type, type) and issubclass(inner_type, Enum):
            enum_values = [member.value for member in inner_type]
            description_text = base_description or f"Allowed values: {', '.join(map(str, enum_values))}."
            if not field_info.is_required() and field_info.default is not None:
                default_label = (
                    field_info.default.value
                    if isinstance(field_info.default, Enum)
                    else field_info.default
                )
                description_text = f"{description_text} Optional (default: '{default_label}')."
            property_spec = {
                "type": "string",
                "enum": enum_values,
                "description": description_text,
            }

        elif inner_type is Decimal:
            description_parts = [base_description] if base_description else []
            description_parts.append(
                "Provide as an exact non-negative decimal string (for example: '1000' or '5.25')."
            )
            if not field_info.is_required():
                if is_nullable and field_info.default is None:
                    description_parts.append("Optional; omit this parameter if not provided.")
                elif field_info.default is not None:
                    description_parts.append(f"Optional (default: '{field_info.default}').")
            property_spec = {
                "type": "string",
                "pattern": EXACT_NON_NEGATIVE_DECIMAL_PATTERN,
                "description": " ".join(description_parts),
            }

        elif inner_type is int:
            description_text = base_description
            if not field_info.is_required() and field_info.default is not None:
                description_text = f"{description_text} Optional (default: {field_info.default})."
            property_spec = {
                "type": "integer",
                "description": description_text,
            }
            if "ge" in bounds:
                property_spec["minimum"] = int(bounds["ge"])
            if "gt" in bounds:
                property_spec["exclusiveMinimum"] = int(bounds["gt"])
            if "le" in bounds:
                property_spec["maximum"] = int(bounds["le"])
            if "lt" in bounds:
                property_spec["exclusiveMaximum"] = int(bounds["lt"])

        else:
            # Fallback to Pydantic's generated property dict for standard primitive fields.
            raw_prop = dict(raw_pydantic_schema.get("properties", {}).get(field_name, {}))
            raw_prop.pop("title", None)
            property_spec = raw_prop

        properties_schema[field_name] = property_spec

    return {
        "type": "object",
        "properties": properties_schema,
        "required": required_fields,
        "additionalProperties": False,
    }


def find_unsupported_schema_constructs(
    exported_tool_schema: dict[str, Any],
) -> list[str]:
    """Inspect an exported function-tool schema and report any LLM-incompatible constructs."""
    findings: list[str] = []

    if exported_tool_schema.get("type") != "function":
        findings.append("Top-level schema must declare type='function'.")

    function_block = exported_tool_schema.get("function")
    if not isinstance(function_block, dict):
        findings.append("Missing 'function' block in exported tool schema.")
        return findings

    if not function_block.get("name"):
        findings.append("Missing function 'name'.")
    if not function_block.get("description"):
        findings.append("Missing function 'description'.")

    parameters_block = function_block.get("parameters")
    if not isinstance(parameters_block, dict):
        findings.append("Missing 'parameters' schema object.")
        return findings

    if parameters_block.get("additionalProperties") is not False:
        findings.append("Root parameters object must set additionalProperties=False.")

    def _walk(node: Any, path: str) -> None:
        if isinstance(node, dict):
            for key, child in node.items():
                if key in UNSUPPORTED_LLM_SCHEMA_KEYS:
                    findings.append(f"Unsupported schema construct '{key}' at '{path}'.")
                _walk(child, f"{path}.{key}")
        elif isinstance(node, list):
            for idx, item in enumerate(node):
                _walk(item, f"{path}[{idx}]")

    _walk(parameters_block, "parameters")
    return findings


class ToolRegistry:
    """Explicit in-memory registry storing validated, provider-independent tools."""

    def __init__(self) -> None:
        self._tools: dict[str, ToolDefinition] = {}

    def register(self, tool_definition: ToolDefinition) -> None:
        """Register a tool explicitly, rejecting duplicate tool names."""
        if tool_definition.name in self._tools:
            raise ValueError(
                f"Tool '{tool_definition.name}' is already registered. Tool names must be unique."
            )
        self._tools[tool_definition.name] = tool_definition

    def has_tool(self, tool_name: str) -> bool:
        """Return True if a tool with `tool_name` is explicitly registered."""
        return tool_name in self._tools

    def get(self, tool_name: str) -> ToolDefinition | None:
        """Look up a registered ToolDefinition by exact name, or return None."""
        return self._tools.get(tool_name)

    def list_tools(self) -> list[ToolDefinition]:
        """Return all registered tool definitions in registration order."""
        return list(self._tools.values())

    def list_tool_names(self) -> list[str]:
        """Return the ordered list of registered tool names."""
        return list(self._tools.keys())

    def export_function_tool_schema(self, tool_name: str) -> dict[str, Any]:
        """Export a single tool in provider-independent JSON function-tool format."""
        tool_definition = self.get(tool_name)
        if tool_definition is None:
            raise KeyError(f"Tool '{tool_name}' is not registered.")

        parameters_schema = build_llm_compatible_parameters_schema(
            tool_definition.input_model
        )

        return {
            "type": "function",
            "function": {
                "name": tool_definition.name,
                "description": tool_definition.description,
                "parameters": parameters_schema,
            },
        }

    def export_all_function_tool_schemas(self) -> list[dict[str, Any]]:
        """Export every registered tool as a JSON-compatible function-tool schema."""
        return [
            self.export_function_tool_schema(tool_name)
            for tool_name in self._tools
        ]
