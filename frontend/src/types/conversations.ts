/**
 * TypeScript contracts for Phase 6.2 PostgreSQL-persisted conversations and messages.
 * Synchronized with `backend/app/schemas/conversations.py`.
 */

export type PersistedMessageRole = "user" | "assistant";

export type PersistedMessageStatus =
  | "completed"
  | "failed"
  | "truncated"
  | "cancelled"
  | "clarification_required"
  | "unsupported_request"
  | "insufficient_evidence"
  | "partial_fallback";

export interface ConversationSummaryPayload {
  id: string;
  title: string;
  message_count: number;
  created_at: string;
  updated_at: string;
}

export interface ConversationListResponse {
  conversations: ConversationSummaryPayload[];
}

export interface PersistedMessagePayload {
  id: string;
  conversation_id: string;
  sequence_number: number;
  role: PersistedMessageRole;
  content: string;
  status: PersistedMessageStatus;
  client_request_id: string | null;
  metadata: Record<string, unknown> | null;
  created_at: string;
}

export interface ConversationDetailResponse {
  conversation: ConversationSummaryPayload;
  messages: PersistedMessagePayload[];
  has_more: boolean;
  next_before_sequence: number | null;
}

export interface ConversationMessageCreatePayload {
  message: string;
  client_request_id?: string | null;
}
