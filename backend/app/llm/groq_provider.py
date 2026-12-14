"""Asynchronous Groq SDK provider adapter for Finance Copilot (Phase 3.4A).

Supports standard multi-turn chat completions (`generate_response`), native local
function calling (`generate_with_tools`), and sanitized HTTP rate-limit header
extraction (`x-ratelimit-*` and `retry-after`) via `AsyncGroq.with_raw_response`.

Key Design & Security Safeguards:
- Enforces `max_retries=0`, `reasoning_effort="low"`, and `include_reasoning=False`
  (never passing `reasoning_format`, which is mutually exclusive with
  `include_reasoning` and rejects `"raw"` during tool use).
- Never enables Groq built-in web search, code execution, or remote tools: only
  local `type="function"` schemas exported from our registry are accepted.
- Captures sanitized rate-limit headers from both successful responses and HTTP
  429 `RateLimitError` responses without reading or logging credentials.
- Treats valid native `tool_calls` with empty/null `message.content` as a normal
  tool-call response rather than raising `LLMEmptyResponseError`.
"""

from collections.abc import Mapping, Sequence
import copy
import logging
import re
import time
from typing import Any

import groq
from groq import AsyncGroq

from app.core.config import INVALID_API_KEY_PLACEHOLDERS
from app.llm.base import (
    ALLOWED_CLIENT_HISTORY_ROLES,
    ALLOWED_INTERNAL_TOOL_ROLES,
    BaseLLMProvider,
    LLMAuthenticationError,
    LLMConfigurationError,
    LLMEmptyResponseError,
    LLMGenerationResult,
    LLMMessage,
    LLMModelUnavailableError,
    LLMNetworkError,
    LLMRateLimitError,
    LLMRateLimitInfo,
    LLMTimeoutError,
    LLMTokenUsage,
    LLMToolCall,
    LLMToolCallError,
    LLMToolConversationMessage,
    LLMUnexpectedError,
    ToolChoiceMode,
)

# Log only sanitized operational error classes — never API keys, raw headers, or reasoning.
logger = logging.getLogger("finance_copilot.llm.groq")

# Retained alias for existing tests importing ALLOWED_HISTORY_ROLES directly.
ALLOWED_HISTORY_ROLES: frozenset[str] = ALLOWED_CLIENT_HISTORY_ROLES

# Supported Groq native tool_choice strings for local function calling.
ALLOWED_TOOL_CHOICE_MODES: frozenset[str] = frozenset({"auto", "none", "required"})

# Strict full-string Go-style duration validation supporting days/hours/minutes/seconds/ms (FC-021).
_DURATION_TOKEN_PATTERN = re.compile(r"(\d+(?:\.\d+)?)(d|h|m(?!s)|ms|s)")
_FULL_DURATION_PATTERN = re.compile(r"^(?:(?:\d+(?:\.\d+)?)(?:d|h|m(?!s)|ms|s))+$")


def _read_attr_or_key(container: Any, field_name: str, default: Any = None) -> Any:
    """Safely read an attribute from an SDK object or a key from a dict-like mock."""
    if isinstance(container, dict):
        return container.get(field_name, default)
    return getattr(container, field_name, default)


def _parse_optional_non_negative_int(raw_value: Any) -> int | None:
    """Parse an integer header value safely, returning None if absent or malformed."""
    if raw_value is None:
        return None
    text = str(raw_value).strip()
    if not text:
        return None
    try:
        parsed = int(text)
    except ValueError:
        return None
    return parsed if parsed >= 0 else None


def parse_groq_duration_seconds(raw_duration: Any) -> float | None:
    """Convert Groq reset/retry header strings into non-negative seconds.

    Handles both finite plain numeric seconds (`"12"`, `"7.5"`) and strict full-string
    composite durations (`"7.66s"`, `"2m59.56s"`, `"500ms"`, `"1h2m3s"`, `"1d2h"`),
    rejecting malformed strings with stray prefixes or suffixes (e.g. `"abc10s"`, `"10sxyz"`).
    """
    if raw_duration is None:
        return None
    text = str(raw_duration).strip().lower()
    if not text:
        return None

    # Plain numeric seconds (e.g., standard HTTP `retry-after: 15`).
    if re.fullmatch(r"\d+(?:\.\d+)?", text):
        plain_seconds = float(text)
        return round(plain_seconds, 3)

    # Composite Go-style duration tokens — must match the ENTIRE string cleanly (FC-021).
    if not _FULL_DURATION_PATTERN.fullmatch(text):
        return None

    matches = _DURATION_TOKEN_PATTERN.findall(text)
    if not matches:
        return None

    total_seconds = 0.0
    unit_multipliers = {
        "d": 86400.0,
        "h": 3600.0,
        "m": 60.0,
        "s": 1.0,
        "ms": 0.001,
    }
    for number_str, unit in matches:
        total_seconds += float(number_str) * unit_multipliers[unit]
    return round(total_seconds, 3)


def parse_groq_rate_limit_headers(
    headers: Mapping[str, Any] | None,
) -> LLMRateLimitInfo | None:
    """Extract strictly sanitized Groq rate-limit metadata from HTTP response headers."""
    if headers is None:
        return None

    # Normalize header keys to lowercase for case-insensitive lookup across dict/httpx.Headers.
    try:
        normalized: dict[str, str] = {
            str(key).strip().lower(): str(value).strip()
            for key, value in headers.items()
        }
    except Exception:
        return None

    reset_requests_raw = normalized.get("x-ratelimit-reset-requests") or None
    reset_tokens_raw = normalized.get("x-ratelimit-reset-tokens") or None

    info = LLMRateLimitInfo(
        limit_requests=_parse_optional_non_negative_int(
            normalized.get("x-ratelimit-limit-requests")
        ),
        remaining_requests=_parse_optional_non_negative_int(
            normalized.get("x-ratelimit-remaining-requests")
        ),
        limit_tokens=_parse_optional_non_negative_int(
            normalized.get("x-ratelimit-limit-tokens")
        ),
        remaining_tokens=_parse_optional_non_negative_int(
            normalized.get("x-ratelimit-remaining-tokens")
        ),
        reset_requests=reset_requests_raw,
        reset_requests_seconds=parse_groq_duration_seconds(reset_requests_raw),
        reset_tokens=reset_tokens_raw,
        reset_tokens_seconds=parse_groq_duration_seconds(reset_tokens_raw),
        retry_after_seconds=parse_groq_duration_seconds(normalized.get("retry-after")),
    )
    return info if info.has_any_data else None


def _extract_bad_request_classification(bad_request_error: groq.BadRequestError) -> tuple[str, str]:
    """Extract lowercase machine error code and message from Groq BadRequestError for routing only.

    The returned values are used solely to select a sanitized error subclass and
    are never forwarded verbatim to end users.
    """
    error_code = ""
    error_message = ""

    raw_body = getattr(bad_request_error, "body", None)
    if isinstance(raw_body, dict):
        nested_error = raw_body.get("error")
        if isinstance(nested_error, dict):
            error_code = str(nested_error.get("code") or "").strip().lower()
            error_message = str(nested_error.get("message") or "").strip().lower()
        else:
            error_code = str(raw_body.get("code") or "").strip().lower()
            error_message = str(raw_body.get("message") or "").strip().lower()

    if not error_message:
        error_message = str(bad_request_error).strip().lower()

    return error_code, error_message


class GroqLLMProvider(BaseLLMProvider):
    """Groq-hosted open-weight LLM adapter (`openai/gpt-oss-120b` by default)."""

    def __init__(
        self,
        *,
        api_key: str,
        model_id: str,
        reasoning_effort: str = "low",
        include_reasoning: bool = False,
        max_completion_tokens: int = 1536,
        timeout_seconds: float = 25.0,
        max_retries: int = 0,
        max_session_requests: int = 0,
        async_client: Any | None = None,
    ) -> None:
        cleaned_api_key = api_key.strip()
        if (
            not cleaned_api_key
            or cleaned_api_key.lower() in INVALID_API_KEY_PLACEHOLDERS
        ):
            raise LLMAuthenticationError(
                "Groq API credentials are missing or not configured on the backend. "
                "Please set a valid GROQ_API_KEY in backend/.env."
            )

        cleaned_model_id = model_id.strip()
        if not cleaned_model_id:
            raise LLMModelUnavailableError(
                "No Groq model ID is configured. Please set GROQ_MODEL in backend/.env."
            )

        self._model_id: str = cleaned_model_id
        self._reasoning_effort: str = reasoning_effort
        self._include_reasoning: bool = include_reasoning
        self._max_completion_tokens: int = max_completion_tokens
        self._timeout_seconds: float = timeout_seconds
        self._max_retries: int = max_retries
        self._max_session_requests: int = max(0, int(max_session_requests))
        self._session_request_count: int = 0
        self._owns_client: bool = async_client is None

        # Use an injected mock client during offline tests, or initialize AsyncGroq live.
        self._client: Any = (
            async_client
            if async_client is not None
            else AsyncGroq(
                api_key=cleaned_api_key,
                timeout=self._timeout_seconds,
                max_retries=self._max_retries,
            )
        )

    @property
    def provider_name(self) -> str:
        return "groq"

    @property
    def model_id(self) -> str:
        return self._model_id

    @property
    def is_mock(self) -> bool:
        return False

    @property
    def session_request_count(self) -> int:
        """Number of upstream Groq inference calls attempted during this provider's lifetime."""
        return self._session_request_count

    @property
    def max_session_requests(self) -> int:
        """Configured hard session ceiling (0 means unlimited)."""
        return self._max_session_requests

    def _build_provider_messages(
        self,
        *,
        system_prompt: str,
        conversation_history: Sequence[LLMMessage],
        user_message: str,
    ) -> list[dict[str, str]]:
        """Assemble chronological Groq chat messages with the backend system prompt first."""
        # Always anchor the conversation with the authoritative backend system prompt.
        provider_messages: list[dict[str, str]] = [
            {"role": "system", "content": system_prompt},
        ]

        # Append validated chronological history while rejecting non-user/assistant roles.
        for history_item in conversation_history:
            if history_item.role not in ALLOWED_HISTORY_ROLES:
                raise LLMConfigurationError(
                    "Conversation history contains an unauthorized message role."
                )
            provider_messages.append(
                {
                    "role": history_item.role,
                    "content": history_item.content,
                }
            )

        # Append the latest validated user message exactly once at the end.
        provider_messages.append({"role": "user", "content": user_message})
        return provider_messages

    def _build_tool_provider_messages(
        self,
        *,
        system_prompt: str,
        messages: Sequence[LLMToolConversationMessage],
    ) -> list[dict[str, Any]]:
        """Translate internal tool-orchestration messages into Groq's Chat Completions schema.

        Groq Wire Format (`groq 1.7.0` / `openai/gpt-oss-120b`):
        - `system`: always placed at index 0 from backend-controlled `system_prompt`.
        - `user`: `{"role": "user", "content": "..."}`
        - `assistant` with tool calls: `{"role": "assistant", "content": ... , "tool_calls": [...]}`
        - `tool`: `{"role": "tool", "tool_call_id": "...", "content": "..."}`
        """
        if not messages:
            raise LLMConfigurationError(
                "Tool-enabled completion request must include at least one conversation message."
            )

        provider_messages: list[dict[str, Any]] = [
            {"role": "system", "content": system_prompt},
        ]

        for message in messages:
            if message.role not in ALLOWED_INTERNAL_TOOL_ROLES:
                raise LLMConfigurationError(
                    "Tool orchestration conversation contains an unauthorized message role."
                )

            if message.role == "user":
                provider_messages.append(
                    {
                        "role": "user",
                        "content": message.content or "",
                    }
                )
            elif message.role == "assistant":
                assistant_payload: dict[str, Any] = {
                    "role": "assistant",
                    "content": message.content if message.content else None,
                }
                if message.tool_calls:
                    assistant_payload["tool_calls"] = [
                        {
                            "id": tool_call.tool_call_id,
                            "type": "function",
                            "function": {
                                "name": tool_call.tool_name,
                                "arguments": tool_call.raw_arguments_json,
                            },
                        }
                        for tool_call in message.tool_calls
                    ]
                provider_messages.append(assistant_payload)
            elif message.role == "tool":
                # Groq's ChatCompletionToolMessageParam expects role, tool_call_id, and content.
                provider_messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": message.tool_call_id,
                        "content": message.content or "",
                    }
                )

        return provider_messages

    def _adapt_tool_schemas_for_groq(
        self,
        tools: Sequence[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        """Validate and isolate provider-facing function-tool schemas for Groq.

        Security & Compatibility Guarantees:
        - Permits ONLY `type == "function"` local tool definitions; explicitly
          blocks Groq built-in web search (`browser_search`), code execution
          (`code_interpreter`), or any remote tool types.
        - Deep-copies schemas so provider adaptation never mutates the shared
          provider-independent `ToolRegistry` objects or weakens server-side validation.
        - Does not inject `strict=True`, preserving standard Groq non-strict
          function-calling compatibility on `openai/gpt-oss-120b`.
        """
        adapted_schemas: list[dict[str, Any]] = []

        for raw_schema in tools:
            if not isinstance(raw_schema, dict):
                raise LLMConfigurationError(
                    "Each tool definition passed to GroqLLMProvider must be a dictionary."
                )

            tool_type = raw_schema.get("type")
            if tool_type != "function":
                raise LLMConfigurationError(
                    f"Unsupported or disallowed tool type '{tool_type}'. "
                    "Only local 'function' tools are permitted."
                )

            function_block = raw_schema.get("function")
            if not isinstance(function_block, dict):
                raise LLMConfigurationError(
                    "Each function tool schema must contain a 'function' definition dictionary."
                )

            function_name = function_block.get("name")
            if not isinstance(function_name, str) or not function_name.strip():
                raise LLMConfigurationError(
                    "Each function tool schema must specify a non-empty function 'name'."
                )

            parameters_block = function_block.get("parameters")
            if not isinstance(parameters_block, dict):
                raise LLMConfigurationError(
                    f"Function tool '{function_name}' must specify a 'parameters' JSON Schema object."
                )

            adapted_function: dict[str, Any] = {
                "name": function_name.strip(),
                "description": str(function_block.get("description") or "").strip(),
                "parameters": copy.deepcopy(parameters_block),
            }
            adapted_schemas.append(
                {
                    "type": "function",
                    "function": adapted_function,
                }
            )

        return adapted_schemas

    def _extract_validated_tool_calls(self, raw_message: Any) -> tuple[LLMToolCall, ...]:
        """Parse and strictly validate native `tool_calls` returned by Groq."""
        raw_tool_calls = _read_attr_or_key(raw_message, "tool_calls", None)
        if raw_tool_calls is None:
            return ()

        if not isinstance(raw_tool_calls, (list, tuple)):
            logger.warning("Groq returned an unexpected non-list tool_calls structure.")
            raise LLMToolCallError(
                "The AI provider returned an unexpected tool-call structure.",
                error_code="malformed_tool_call_response",
            )

        validated_calls: list[LLMToolCall] = []
        for raw_call in raw_tool_calls:
            call_id = _read_attr_or_key(raw_call, "id", None)
            call_type = _read_attr_or_key(raw_call, "type", "function")
            function_obj = _read_attr_or_key(raw_call, "function", None)

            if call_type is not None and call_type != "function":
                logger.warning("Groq returned unsupported tool call type '%s'.", call_type)
                raise LLMToolCallError(
                    "The AI provider returned an unsupported tool call type.",
                    error_code="malformed_tool_call_response",
                )

            tool_name = _read_attr_or_key(function_obj, "name", None) if function_obj is not None else None
            raw_arguments = (
                _read_attr_or_key(function_obj, "arguments", None)
                if function_obj is not None
                else None
            )

            if (
                not isinstance(call_id, str)
                or not call_id.strip()
                or not isinstance(tool_name, str)
                or not tool_name.strip()
                or not isinstance(raw_arguments, str)
            ):
                logger.warning("Groq returned a tool call entry with missing or non-string fields.")
                raise LLMToolCallError(
                    "The AI provider returned a malformed tool call payload.",
                    error_code="malformed_tool_call_response",
                )

            validated_calls.append(
                LLMToolCall(
                    tool_call_id=call_id.strip(),
                    tool_name=tool_name.strip(),
                    raw_arguments_json=raw_arguments,
                )
            )

        return tuple(validated_calls)

    async def _execute_groq_completion(
        self,
        *,
        request_kwargs: dict[str, Any],
        allow_tool_calls: bool,
    ) -> LLMGenerationResult:
        """Invoke `AsyncGroq` (capturing rate-limit headers when available) and normalize output."""
        # Programmatic session ceiling guard (used for controlled free-tier live E2E verification).
        if (
            self._max_session_requests > 0
            and self._session_request_count >= self._max_session_requests
        ):
            logger.warning(
                "Session live Groq request ceiling reached (%d/%d); blocking additional call.",
                self._session_request_count,
                self._max_session_requests,
            )
            raise LLMRateLimitError(
                f"Configured session live AI request ceiling ({self._max_session_requests}) "
                "has been reached. No additional upstream inference call was issued."
            )

        self._session_request_count += 1
        request_start_time = time.perf_counter()
        rate_limit_info: LLMRateLimitInfo | None = None

        completions_resource = self._client.chat.completions
        raw_response_resource = getattr(completions_resource, "with_raw_response", None)

        try:
            if raw_response_resource is not None and hasattr(raw_response_resource, "create"):
                # Use Groq's `with_raw_response` to read sanitized `x-ratelimit-*` HTTP headers.
                raw_api_response = await raw_response_resource.create(**request_kwargs)
                rate_limit_info = parse_groq_rate_limit_headers(
                    getattr(raw_api_response, "headers", None)
                )
                completion_response = await raw_api_response.parse()
            else:
                # Backward-compatible path for lightweight injected offline mock clients.
                completion_response = await completions_resource.create(**request_kwargs)
        except (groq.AuthenticationError, groq.PermissionDeniedError):
            logger.warning("Groq authentication or permission error occurred.")
            raise LLMAuthenticationError(
                "The backend could not authenticate with the AI provider. "
                "Please verify your GROQ_API_KEY configuration."
            ) from None
        except groq.RateLimitError as rate_limit_error:
            error_headers = getattr(getattr(rate_limit_error, "response", None), "headers", None)
            captured_limit_info = parse_groq_rate_limit_headers(error_headers)
            logger.warning("Groq rate limit reached.")
            raise LLMRateLimitError(
                "The AI service rate limit has been reached. "
                "Please wait a moment and try your question again.",
                rate_limit_info=captured_limit_info,
            ) from None
        except groq.APITimeoutError:
            logger.warning(
                "Groq request timed out after %.1f seconds.", self._timeout_seconds
            )
            raise LLMTimeoutError(
                "The AI service took too long to respond. "
                "Please try again or ask a shorter question."
            ) from None
        except groq.APIConnectionError:
            logger.warning("Network connection failure while contacting Groq API.")
            raise LLMNetworkError(
                "Unable to reach the upstream AI service due to a network error. "
                "Please check your internet connection and try again."
            ) from None
        except (groq.NotFoundError, groq.InternalServerError):
            logger.warning(
                "Configured Groq model '%s' is unavailable or returned server error.",
                self._model_id,
            )
            raise LLMModelUnavailableError(
                "The configured AI model is currently unavailable. "
                "Please try again later or verify GROQ_MODEL."
            ) from None
        except groq.BadRequestError as bad_request_error:
            error_code, error_message = _extract_bad_request_classification(bad_request_error)
            logger.warning(
                "Groq rejected request parameters for model '%s' (status=%s, code=%s).",
                self._model_id,
                getattr(bad_request_error, "status_code", "400"),
                error_code or "bad_request",
            )
            if error_code == "tool_use_failed" or "tool_use_failed" in error_message:
                raise LLMToolCallError(
                    "The AI model could not generate a valid structured tool call for this request. "
                    "Please try rephrasing your question.",
                    error_code="provider_tool_use_failed",
                ) from None
            if allow_tool_calls and any(
                keyword in error_message
                for keyword in ("tool", "schema", "function", "parameters")
            ):
                raise LLMToolCallError(
                    "The AI provider rejected the tool schema or tool-calling parameters for the configured model.",
                    error_code="provider_schema_rejected",
                ) from None
            raise LLMModelUnavailableError(
                "The AI provider rejected the request configuration for the selected model. "
                "Please verify GROQ_MODEL and model parameters."
            ) from None
        except (groq.APIStatusError, groq.GroqError) as api_error:
            logger.warning(
                "Unexpected Groq SDK error (type=%s, status=%s).",
                type(api_error).__name__,
                getattr(api_error, "status_code", "unknown"),
            )
            raise LLMUnexpectedError(
                "The AI service encountered an unexpected error while generating a reply. "
                "Please try again shortly."
            ) from None
        except Exception as unexpected_error:
            logger.warning(
                "Unhandled exception inside GroqLLMProvider (type=%s).",
                type(unexpected_error).__name__,
            )
            raise LLMUnexpectedError(
                "An unexpected AI provider error occurred. Please try again shortly."
            ) from None

        elapsed_seconds = round(time.perf_counter() - request_start_time, 3)

        # Extract strictly visible `message.content` and `message.tool_calls` — never `reasoning`.
        choices = getattr(completion_response, "choices", None) or []
        first_choice = choices[0] if choices else None
        finish_reason = (
            str(getattr(first_choice, "finish_reason", None) or "unknown")
            if first_choice is not None
            else "unknown"
        )
        raw_message = getattr(first_choice, "message", None) if first_choice else None
        raw_content = _read_attr_or_key(raw_message, "content", None) if raw_message else None
        visible_content = raw_content.strip() if isinstance(raw_content, str) else ""

        raw_tool_calls = (
            _read_attr_or_key(raw_message, "tool_calls", None)
            if raw_message is not None
            else None
        )
        if not allow_tool_calls and raw_tool_calls:
            logger.warning(
                "Groq returned unexpected tool_calls while tool execution was disabled (finish_reason=%s).",
                finish_reason,
            )
            raise LLMToolCallError(
                "The AI provider emitted unexpected tool calls when tool execution was disabled.",
                error_code="unexpected_tool_calls_disabled",
            )

        extracted_tool_calls: tuple[LLMToolCall, ...] = (
            self._extract_validated_tool_calls(raw_message)
            if allow_tool_calls and raw_message is not None
            else ()
        )

        # Valid tool calls with empty assistant text are normal and MUST NOT raise LLMEmptyResponseError.
        if not visible_content and not extracted_tool_calls:
            logger.warning(
                "Groq returned neither visible content nor tool calls (finish_reason=%s).",
                finish_reason,
            )
            raise LLMEmptyResponseError(
                "The AI model returned an empty response. Please try rephrasing your question."
            )

        was_truncated = finish_reason == "length"
        served_model_id = (
            getattr(completion_response, "model", None) or self._model_id
        )

        # Capture token accounting metrics when reported by Groq.
        usage_payload = getattr(completion_response, "usage", None)
        token_usage = LLMTokenUsage(
            input_tokens=int(getattr(usage_payload, "prompt_tokens", 0) or 0),
            completion_tokens=int(getattr(usage_payload, "completion_tokens", 0) or 0),
            total_tokens=int(getattr(usage_payload, "total_tokens", 0) or 0),
        )

        return LLMGenerationResult(
            content=visible_content,
            model_id=str(served_model_id),
            provider=self.provider_name,
            is_mock=False,
            finish_reason=finish_reason,
            was_truncated=was_truncated,
            latency_seconds=elapsed_seconds,
            token_usage=token_usage,
            tool_calls=extracted_tool_calls,
            rate_limit_info=rate_limit_info,
        )

    async def generate_response(
        self,
        user_message: str,
        system_prompt: str,
        conversation_history: Sequence[LLMMessage] = (),
    ) -> LLMGenerationResult:
        """Send a single async multi-turn chat completion request to Groq without tools."""
        provider_messages = self._build_provider_messages(
            system_prompt=system_prompt,
            conversation_history=conversation_history,
            user_message=user_message,
        )

        request_kwargs: dict[str, Any] = {
            "model": self._model_id,
            "messages": provider_messages,
            "reasoning_effort": self._reasoning_effort,
            "include_reasoning": self._include_reasoning,
            "max_completion_tokens": self._max_completion_tokens,
        }
        return await self._execute_groq_completion(
            request_kwargs=request_kwargs,
            allow_tool_calls=False,
        )

    async def generate_with_tools(
        self,
        *,
        system_prompt: str,
        messages: Sequence[LLMToolConversationMessage],
        tools: Sequence[dict[str, Any]] = (),
        tool_choice: ToolChoiceMode | None = "auto",
    ) -> LLMGenerationResult:
        """Send a single async tool-enabled completion request to Groq without retries."""
        provider_messages = self._build_tool_provider_messages(
            system_prompt=system_prompt,
            messages=messages,
        )

        request_kwargs: dict[str, Any] = {
            "model": self._model_id,
            "messages": provider_messages,
            "reasoning_effort": self._reasoning_effort,
            "include_reasoning": self._include_reasoning,
            "max_completion_tokens": self._max_completion_tokens,
        }

        if tools:
            adapted_tools = self._adapt_tool_schemas_for_groq(tools)
            if tool_choice is not None and tool_choice not in ALLOWED_TOOL_CHOICE_MODES:
                raise LLMConfigurationError(
                    f"Unsupported tool_choice '{tool_choice}'. Allowed values: auto, none, required."
                )
            request_kwargs["tools"] = adapted_tools
            if tool_choice is not None:
                request_kwargs["tool_choice"] = tool_choice

        return await self._execute_groq_completion(
            request_kwargs=request_kwargs,
            allow_tool_calls=bool(tools) and tool_choice != "none",
        )

    async def close(self) -> None:
        """Close the underlying AsyncGroq HTTP client pool cleanly on app shutdown."""
        if self._owns_client and hasattr(self._client, "close"):
            await self._client.close()
