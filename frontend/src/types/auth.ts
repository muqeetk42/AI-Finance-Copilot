/**
 * TypeScript interfaces mirroring Phase 6.1 FastAPI authentication endpoints.
 */

export interface AuthUser {
  id: string;
  email: string;
  display_name: string;
  created_at: string;
}

export interface AuthSessionResponse {
  user: AuthUser;
  csrf_token: string;
}

export interface RegisterRequestPayload {
  display_name: string;
  email: string;
  password: string;
}

export interface LoginRequestPayload {
  email: string;
  password: string;
}

export interface LogoutResponsePayload {
  logged_out: boolean;
}

export interface AccountExportConversationItem {
  id: string;
  title: string;
  created_at: string;
  updated_at: string;
  messages: Array<{
    id: string;
    conversation_id: string;
    sequence_number: number;
    role: "user" | "assistant";
    content: string;
    status: string;
    client_request_id: string | null;
    metadata: Record<string, unknown> | null;
    created_at: string;
  }>;
}

export interface AccountDataExportPayload {
  exported_at: string;
  privacy_notice: string;
  retention_and_external_ai_notice: string;
  account: AuthUser;
  financial_profile: Record<string, unknown>;
  financial_goals: Array<Record<string, unknown>>;
  conversations: AccountExportConversationItem[];
}

export interface AccountDeleteRequestPayload {
  password: string;
  confirmation_text: string;
}

export interface AccountDeleteResponsePayload {
  deleted: boolean;
  message: string;
  backup_and_external_ai_notice: string;
}
