/**
 * TypeScript interfaces mirroring the FastAPI Phase 2.3 OpenAPI contract.
 * Kept strictly synchronized with `backend/app/schemas/chat.py` and
 * `shared/contracts/openapi.json`.
 */

/** Request body sent to `POST /chat`. */
export interface ChatRequestPayload {
  message: string;
}

/** Token consumption breakdown returned alongside live AI completions. */
export interface TokenUsagePayload {
  input_tokens: number;
  completion_tokens: number;
  total_tokens: number;
}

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
}

/** Response body returned by `GET /health`. */
export interface HealthResponsePayload {
  status: "ok";
  service: string;
  phase: string;
  llm_connected: boolean;
  llm_provider?: string;
  model?: string | null;
}

/** Standardized JSON error body returned by FastAPI exception handlers. */
export interface ApiErrorPayload {
  error?: string;
  detail?: string;
}

/** Represents a single turn stored in local React conversation state only. */
export interface ConversationMessage {
  id: string;
  senderRole: "user" | "assistant";
  content: string;
  isMockResponse?: boolean;
  modelName?: string | null;
  wasTruncated?: boolean;
  truncationNotice?: string | null;
  createdAtIso: string;
}
