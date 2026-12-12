/**
 * TypeScript interfaces mirroring the FastAPI Phase 3.4B OpenAPI contract.
 * Kept strictly synchronized with `backend/app/schemas/chat.py` and
 * `shared/contracts/openapi.json`.
 */

/** Allowed speaker roles in client-supplied conversation history. */
export type ConversationHistoryRole = "user" | "assistant";

/** Single chronological prior turn sent alongside a follow-up question. */
export interface ConversationHistoryItem {
  role: ConversationHistoryRole;
  content: string;
}

/** Request body sent to `POST /chat`. */
export interface ChatRequestPayload {
  message: string;
  history?: ConversationHistoryItem[];
}

/** Aggregate token consumption breakdown returned alongside completions. */
export interface TokenUsagePayload {
  input_tokens: number;
  completion_tokens: number;
  total_tokens: number;
}

/** Sanitized error details attached when a deterministic tool call fails. */
export interface ToolErrorDetailPayload {
  code: string;
  message: string;
  field_errors?: Array<Record<string, string>>;
}

/** Structured deterministic financial calculator result (exact Decimal strings). */
export interface ChatCalculationItemPayload {
  tool_call_id: string;
  tool_name: string;
  status: "success" | "error";
  source: "deterministic_calculator";
  validated_inputs?: Record<string, unknown> | null;
  result?: Record<string, unknown> | null;
  assumptions: string[];
  rounding_convention?: string | null;
  error?: ToolErrorDetailPayload | null;
}

/** Sanitized upstream provider rate-limit header snapshot. */
export interface RateLimitSnapshotPayload {
  limit_requests?: number | null;
  remaining_requests?: number | null;
  limit_tokens?: number | null;
  remaining_tokens?: number | null;
  reset_requests?: string | null;
  reset_requests_seconds?: number | null;
  reset_tokens?: string | null;
  reset_tokens_seconds?: number | null;
  retry_after_seconds?: number | null;
}

/** Provenance & completion lifecycle status for the explanation text. */
export type ExplanationStatus =
  | "ai_generated"
  | "ai_truncated"
  | "deterministic_fallback"
  | "mock"
  | "failed";

/** Origin of the explanation text. */
export type ExplanationSource =
  | "llm"
  | "deterministic_formatter"
  | "mock"
  | "none";

/** Validated response body returned by `POST /chat`. */
export interface ChatResponsePayload {
  reply: string;
  is_mock: boolean;
  disclaimer: string;
  timestamp: string;
  provider?: string;
  model?: string | null;
  finish_reason?: string | null;
  was_truncated?: boolean;
  truncation_notice?: string | null;
  latency_seconds?: number | null;
  usage?: TokenUsagePayload | null;
  context_messages_used?: number;
  tools_enabled?: boolean;
  orchestration_status?: string;
  calculations?: ChatCalculationItemPayload[];
  failed_tool_calls?: ChatCalculationItemPayload[];
  explanation_status?: ExplanationStatus;
  explanation_source?: ExplanationSource;
  explanation_notice?: string | null;
  explanation_is_verified?: false;
  inputs_are_verified?: false;
  deterministic_summary?: string | null;
  inference_request_count?: number;
  tool_rounds_executed?: number;
  rate_limit_info?: RateLimitSnapshotPayload | null;
}

/** Response body returned by `GET /health`. */
export interface HealthResponsePayload {
  status: "ok";
  service: string;
  phase: string;
  llm_connected: boolean;
  llm_provider?: string;
  model?: string | null;
  financial_tools_enabled?: boolean;
}

/** Standardized JSON error body returned by FastAPI exception handlers. */
export interface ApiErrorPayload {
  error?: string;
  detail?: string;
}

/** Represents a single turn stored strictly in local React conversation state. */
export interface ConversationMessage {
  id: string;
  senderRole: ConversationHistoryRole;
  content: string;
  isMockResponse?: boolean;
  modelName?: string | null;
  wasTruncated?: boolean;
  truncationNotice?: string | null;
  orchestrationStatus?: string;
  explanationStatus?: ExplanationStatus;
  explanationSource?: ExplanationSource;
  explanationNotice?: string | null;
  deterministicSummary?: string | null;
  calculations?: ChatCalculationItemPayload[];
  failedToolCalls?: ChatCalculationItemPayload[];
  displayCurrency?: string | null;
  inferenceRequestCount?: number;
  createdAtIso: string;
}
