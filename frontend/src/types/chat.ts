/**
 * TypeScript interfaces mirroring the FastAPI Phase 1 OpenAPI contract.
 * Keeping these aligned with `backend/app/schemas/chat.py` provides compile-time
 * safety across the frontend-to-backend boundary.
 */

/** Request body sent to `POST /chat`. */
export interface ChatRequestPayload {
  message: string;
}

/** Validated response body returned by `POST /chat`. */
export interface ChatResponsePayload {
  reply: string;
  is_mock: boolean;
  disclaimer: string;
  timestamp: string;
}

/** Standardized JSON error body returned by FastAPI exception handlers. */
export interface ApiErrorPayload {
  error?: string;
  detail?: string;
}

/** Represents a single turn stored in local React conversation state. */
export interface ConversationMessage {
  id: string;
  senderRole: "user" | "assistant";
  content: string;
  isMockResponse?: boolean;
  createdAtIso: string;
}
