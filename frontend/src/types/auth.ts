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
