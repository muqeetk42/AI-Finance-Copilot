/**
 * Centralized credentialed HTTP client for communicating with the FastAPI backend.
 * Isolates URLs, cookies/CSRF headers, abort cancellation, bounded timeouts, and errors.
 */

import type {
  AccountDataExportPayload,
  AccountDeleteRequestPayload,
  AccountDeleteResponsePayload,
  AuthSessionResponse,
  AuthUser,
  LoginRequestPayload,
  LogoutResponsePayload,
  RegisterRequestPayload,
} from "../types/auth";
import type {
  ApiErrorPayload,
  ChatRequestPayload,
  ChatResponsePayload,
  ConversationHistoryItem,
  HealthResponsePayload,
} from "../types/chat";
import type {
  ConversationDetailResponse,
  ConversationListResponse,
  ConversationMessageCreatePayload,
  ConversationSummaryPayload,
} from "../types/conversations";
import type { DashboardSummaryPayload } from "../types/dashboard";
import type {
  FinancialGoalCreatePayload,
  FinancialGoalListResponse,
  FinancialGoalPayload,
  FinancialGoalUpdatePayload,
  FinancialProfilePayload,
  FinancialProfileUpdatePayload,
} from "../types/profile";
import { resolveActiveCsrfToken, setInMemoryCsrfToken } from "./auth.ts";

// Standardize local default on `localhost:8000` so `localhost:3000` <-> `localhost:8000`
// share the same cookie site for SameSite=Lax HttpOnly session cookies.
const API_BASE_URL: string = (
  process.env.NEXT_PUBLIC_API_BASE_URL || "http://localhost:8000"
).replace(/\/+$/, "");

/** Default client request timeout for `/chat` (exceeds backend's 25s LLM timeout). */
export const DEFAULT_CHAT_REQUEST_TIMEOUT_MS = 35_000;

/** Default client timeout for lightweight `/health` and `/auth/*` calls. */
export const DEFAULT_HEALTH_REQUEST_TIMEOUT_MS = 8_000;

/** Raised when the backend rejects a protected request with HTTP 401 (expired/revoked session). */
export class AuthenticationRequiredError extends Error {
  constructor(message: string = "Your session has expired. Please sign in again.") {
    super(message);
    this.name = "AuthenticationRequiredError";
  }
}

/**
 * Combine an optional caller AbortSignal (e.g. "New Chat" reset or account switch) with
 * a bounded timeout timer so stalled network sockets never hang the UI indefinitely.
 */
function createTimedAbortScope(
  timeoutMs: number,
  externalSignal?: AbortSignal
): {
  signal: AbortSignal;
  didTimeout: () => boolean;
  cleanup: () => void;
} {
  const internalController = new AbortController();
  let timedOut = false;

  const onExternalAbort = (): void => {
    internalController.abort(externalSignal?.reason);
  };

  if (externalSignal) {
    if (externalSignal.aborted) {
      internalController.abort(externalSignal.reason);
    } else {
      externalSignal.addEventListener("abort", onExternalAbort, { once: true });
    }
  }

  const timerId = setTimeout(() => {
    timedOut = true;
    internalController.abort();
  }, Math.max(1, timeoutMs));

  return {
    signal: internalController.signal,
    didTimeout: () => timedOut,
    cleanup: () => {
      clearTimeout(timerId);
      if (externalSignal) {
        externalSignal.removeEventListener("abort", onExternalAbort);
      }
    },
  };
}

/** Extract sanitized error detail and optional Retry-After hint from a non-2xx response. */
async function extractApiErrorDetail(httpResponse: Response): Promise<string> {
  let serverDetail = `Backend returned status ${httpResponse.status}.`;
  try {
    const errorData = (await httpResponse.json()) as ApiErrorPayload;
    if (errorData.detail) {
      serverDetail = errorData.detail;
    }
  } catch {
    // Ignore JSON parse errors if an upstream proxy returned plain text.
  }
  const retryAfter = httpResponse.headers?.get("Retry-After");
  if (httpResponse.status === 429 && retryAfter && /^\d+$/.test(retryAfter.trim())) {
    serverDetail = `${serverDetail} (Suggested retry wait: ~${retryAfter.trim()}s.)`;
  }
  return serverDetail;
}

/**
 * Fetch lightweight backend health metadata (`GET /health`) so the UI badge
 * accurately reflects live AI, mock, routing, and RAG configuration state.
 */
export async function fetchBackendHealth(
  timeoutMs: number = DEFAULT_HEALTH_REQUEST_TIMEOUT_MS
): Promise<HealthResponsePayload | null> {
  const abortScope = createTimedAbortScope(timeoutMs);
  try {
    const httpResponse = await fetch(`${API_BASE_URL}/health`, {
      method: "GET",
      headers: { Accept: "application/json" },
      credentials: "include",
      signal: abortScope.signal,
    });
    if (!httpResponse.ok) {
      return null;
    }
    return (await httpResponse.json()) as HealthResponsePayload;
  } catch {
    return null;
  } finally {
    abortScope.cleanup();
  }
}

/**
 * Inspect the current HttpOnly cookie session via `GET /auth/me`.
 * Returns the authenticated user (and hydrates in-memory CSRF token), or `null` on HTTP 401.
 */
export async function fetchCurrentSession(
  timeoutMs: number = DEFAULT_HEALTH_REQUEST_TIMEOUT_MS
): Promise<AuthUser | null> {
  const abortScope = createTimedAbortScope(timeoutMs);
  let httpResponse: Response;

  try {
    httpResponse = await fetch(`${API_BASE_URL}/auth/me`, {
      method: "GET",
      headers: { Accept: "application/json" },
      credentials: "include",
      signal: abortScope.signal,
    });
  } catch {
    if (abortScope.didTimeout()) {
      throw new Error("Checking your session timed out. Please try again.");
    }
    throw new Error(
      `Unable to reach the Finance Copilot backend at ${API_BASE_URL}. Please ensure the FastAPI server is running.`
    );
  } finally {
    abortScope.cleanup();
  }

  if (httpResponse.status === 401) {
    setInMemoryCsrfToken(null);
    return null;
  }

  if (!httpResponse.ok) {
    throw new Error(await extractApiErrorDetail(httpResponse));
  }

  const sessionData = (await httpResponse.json()) as AuthSessionResponse;
  setInMemoryCsrfToken(sessionData.csrf_token);
  return sessionData.user;
}

/** Create a new individual user account and establish an HttpOnly cookie session. */
export async function registerAccount(
  payload: RegisterRequestPayload,
  timeoutMs: number = DEFAULT_HEALTH_REQUEST_TIMEOUT_MS
): Promise<AuthUser> {
  const abortScope = createTimedAbortScope(timeoutMs);
  let httpResponse: Response;

  try {
    httpResponse = await fetch(`${API_BASE_URL}/auth/register`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Accept: "application/json",
      },
      credentials: "include",
      body: JSON.stringify(payload),
      signal: abortScope.signal,
    });
  } catch {
    if (abortScope.didTimeout()) {
      throw new Error("Registration request timed out. Please try again.");
    }
    throw new Error(
      `Unable to reach the Finance Copilot backend at ${API_BASE_URL}. Please ensure the FastAPI server is running.`
    );
  } finally {
    abortScope.cleanup();
  }

  if (!httpResponse.ok) {
    throw new Error(await extractApiErrorDetail(httpResponse));
  }

  const sessionData = (await httpResponse.json()) as AuthSessionResponse;
  setInMemoryCsrfToken(sessionData.csrf_token);
  return sessionData.user;
}

/** Authenticate an existing user via email + password and store CSRF partner token in memory. */
export async function loginAccount(
  payload: LoginRequestPayload,
  timeoutMs: number = DEFAULT_HEALTH_REQUEST_TIMEOUT_MS
): Promise<AuthUser> {
  const abortScope = createTimedAbortScope(timeoutMs);
  let httpResponse: Response;

  try {
    httpResponse = await fetch(`${API_BASE_URL}/auth/login`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Accept: "application/json",
      },
      credentials: "include",
      body: JSON.stringify(payload),
      signal: abortScope.signal,
    });
  } catch {
    if (abortScope.didTimeout()) {
      throw new Error("Sign-in request timed out. Please try again.");
    }
    throw new Error(
      `Unable to reach the Finance Copilot backend at ${API_BASE_URL}. Please ensure the FastAPI server is running.`
    );
  } finally {
    abortScope.cleanup();
  }

  if (!httpResponse.ok) {
    throw new Error(await extractApiErrorDetail(httpResponse));
  }

  const sessionData = (await httpResponse.json()) as AuthSessionResponse;
  setInMemoryCsrfToken(sessionData.csrf_token);
  return sessionData.user;
}

/** Revoke the server-side session cookie and clear in-memory CSRF state. */
export async function logoutAccount(
  timeoutMs: number = DEFAULT_HEALTH_REQUEST_TIMEOUT_MS
): Promise<LogoutResponsePayload> {
  const abortScope = createTimedAbortScope(timeoutMs);
  const csrfToken = resolveActiveCsrfToken();

  try {
    const headers: Record<string, string> = { Accept: "application/json" };
    if (csrfToken) {
      headers["X-CSRF-Token"] = csrfToken;
    }
    const httpResponse = await fetch(`${API_BASE_URL}/auth/logout`, {
      method: "POST",
      headers,
      credentials: "include",
      signal: abortScope.signal,
    });
    if (!httpResponse.ok && httpResponse.status !== 401) {
      throw new Error(await extractApiErrorDetail(httpResponse));
    }
    if (httpResponse.ok) {
      return (await httpResponse.json()) as LogoutResponsePayload;
    }
    return { logged_out: true };
  } finally {
    // Always wipe client CSRF token regardless of response outcome.
    setInMemoryCsrfToken(null);
    abortScope.cleanup();
  }
}

/** Shared credentialed + CSRF-protected JSON helper for all authenticated backend endpoints. */
async function authorizedJsonRequest<T>(
  path: string,
  options: {
    method: "GET" | "POST" | "PUT" | "PATCH" | "DELETE";
    body?: unknown;
    signal?: AbortSignal;
    timeoutMs?: number;
  }
): Promise<T> {
  const timeoutMs = options.timeoutMs ?? DEFAULT_HEALTH_REQUEST_TIMEOUT_MS;
  const abortScope = createTimedAbortScope(timeoutMs, options.signal);
  const csrfToken = resolveActiveCsrfToken();
  let httpResponse: Response;

  try {
    const headers: Record<string, string> = {
      Accept: "application/json",
    };
    if (options.body !== undefined) {
      headers["Content-Type"] = "application/json";
    }
    if (options.method !== "GET" && csrfToken) {
      headers["X-CSRF-Token"] = csrfToken;
    }

    httpResponse = await fetch(`${API_BASE_URL}${path}`, {
      method: options.method,
      headers,
      credentials: "include",
      body: options.body !== undefined ? JSON.stringify(options.body) : undefined,
      signal: abortScope.signal,
    });
  } catch (caughtError: unknown) {
    if (abortScope.didTimeout()) {
      throw new Error(
        "The request to Finance Copilot timed out. Please try again in a moment."
      );
    }
    if (
      options.signal?.aborted ||
      (caughtError instanceof DOMException && caughtError.name === "AbortError")
    ) {
      throw caughtError instanceof Error
        ? caughtError
        : new DOMException("Request cancelled.", "AbortError");
    }
    throw new Error(
      `Unable to reach the Finance Copilot backend at ${API_BASE_URL}. Please ensure the FastAPI server is running.`
    );
  } finally {
    abortScope.cleanup();
  }

  if (httpResponse.status === 401) {
    setInMemoryCsrfToken(null);
    throw new AuthenticationRequiredError(
      await extractApiErrorDetail(httpResponse)
    );
  }

  if (!httpResponse.ok) {
    throw new Error(await extractApiErrorDetail(httpResponse));
  }

  if (httpResponse.status === 204) {
    return undefined as T;
  }

  return (await httpResponse.json()) as T;
}

/**
 * Send an authenticated user chat message (optionally persisted to a conversation) to `POST /chat`.
 */
export async function sendChatMessage(
  userMessage: string,
  history?: ConversationHistoryItem[],
  signal?: AbortSignal,
  timeoutMs: number = DEFAULT_CHAT_REQUEST_TIMEOUT_MS,
  persistenceOptions?: {
    conversationId?: string | null;
    clientRequestId?: string | null;
  }
): Promise<ChatResponsePayload> {
  const requestBody: ChatRequestPayload = {
    message: userMessage,
  };
  if (history && history.length > 0 && !persistenceOptions?.conversationId) {
    requestBody.history = history;
  }
  if (persistenceOptions?.conversationId) {
    requestBody.conversation_id = persistenceOptions.conversationId;
  }
  if (persistenceOptions?.clientRequestId) {
    requestBody.client_request_id = persistenceOptions.clientRequestId;
  }

  return authorizedJsonRequest<ChatResponsePayload>("/chat", {
    method: "POST",
    body: requestBody,
    signal,
    timeoutMs,
  });
}

/** Read the authenticated user's deterministic Financial Dashboard summary (`GET /dashboard`). */
export async function fetchDashboardSummary(
  signal?: AbortSignal
): Promise<DashboardSummaryPayload> {
  return authorizedJsonRequest<DashboardSummaryPayload>("/dashboard", {
    method: "GET",
    signal,
  });
}

/** Read the authenticated user's financial profile and personalization consent settings. */
export async function fetchFinancialProfile(
  signal?: AbortSignal
): Promise<FinancialProfilePayload> {
  return authorizedJsonRequest<FinancialProfilePayload>("/profile", {
    method: "GET",
    signal,
  });
}

/** Save partial or complete financial profile fields and personalization consent. */
export async function updateFinancialProfile(
  payload: FinancialProfileUpdatePayload,
  signal?: AbortSignal
): Promise<FinancialProfilePayload> {
  return authorizedJsonRequest<FinancialProfilePayload>("/profile", {
    method: "PUT",
    body: payload,
    signal,
  });
}

/** Clear all saved financial profile values and disable personalization. */
export async function clearFinancialProfile(
  signal?: AbortSignal
): Promise<FinancialProfilePayload> {
  return authorizedJsonRequest<FinancialProfilePayload>("/profile", {
    method: "DELETE",
    signal,
  });
}

/** List financial goals owned by the signed-in user. */
export async function fetchFinancialGoals(
  signal?: AbortSignal
): Promise<FinancialGoalPayload[]> {
  const res = await authorizedJsonRequest<FinancialGoalListResponse>("/goals", {
    method: "GET",
    signal,
  });
  return res.goals;
}

/** Create a new owned financial goal. */
export async function createFinancialGoal(
  payload: FinancialGoalCreatePayload,
  signal?: AbortSignal
): Promise<FinancialGoalPayload> {
  return authorizedJsonRequest<FinancialGoalPayload>("/goals", {
    method: "POST",
    body: payload,
    signal,
  });
}

/** Update an owned financial goal by UUID. */
export async function updateFinancialGoal(
  goalId: string,
  payload: FinancialGoalUpdatePayload,
  signal?: AbortSignal
): Promise<FinancialGoalPayload> {
  return authorizedJsonRequest<FinancialGoalPayload>(
    `/goals/${encodeURIComponent(goalId)}`,
    {
      method: "PATCH",
      body: payload,
      signal,
    }
  );
}

/** Delete an owned financial goal by UUID. */
export async function deleteFinancialGoal(
  goalId: string,
  signal?: AbortSignal
): Promise<void> {
  await authorizedJsonRequest<void>(`/goals/${encodeURIComponent(goalId)}`, {
    method: "DELETE",
    signal,
  });
}

/** List saved conversations owned by the signed-in user. */
export async function fetchConversations(
  signal?: AbortSignal
): Promise<ConversationSummaryPayload[]> {
  const res = await authorizedJsonRequest<ConversationListResponse>(
    "/conversations",
    {
      method: "GET",
      signal,
    }
  );
  return res.conversations;
}

/** Create a new empty persisted conversation. */
export async function createConversation(
  title?: string | null,
  signal?: AbortSignal
): Promise<ConversationSummaryPayload> {
  return authorizedJsonRequest<ConversationSummaryPayload>("/conversations", {
    method: "POST",
    body: title ? { title } : {},
    signal,
  });
}

/** Load bounded ordered messages and structured metadata for an owned conversation. */
export async function fetchConversationDetail(
  conversationId: string,
  signal?: AbortSignal,
  limit: number = 50,
  beforeSequence?: number
): Promise<ConversationDetailResponse> {
  const params = new URLSearchParams({ limit: String(limit) });
  if (beforeSequence !== undefined) {
    params.set("before_sequence", String(beforeSequence));
  }
  return authorizedJsonRequest<ConversationDetailResponse>(
    `/conversations/${encodeURIComponent(conversationId)}?${params.toString()}`,
    {
      method: "GET",
      signal,
    }
  );
}

/** Rename an owned conversation. */
export async function renameConversation(
  conversationId: string,
  title: string,
  signal?: AbortSignal
): Promise<ConversationSummaryPayload> {
  return authorizedJsonRequest<ConversationSummaryPayload>(
    `/conversations/${encodeURIComponent(conversationId)}`,
    {
      method: "PATCH",
      body: { title },
      signal,
    }
  );
}

/** Delete an owned conversation and its persisted messages. */
export async function deleteConversation(
  conversationId: string,
  signal?: AbortSignal
): Promise<void> {
  await authorizedJsonRequest<void>(
    `/conversations/${encodeURIComponent(conversationId)}`,
    {
      method: "DELETE",
      signal,
    }
  );
}

/** Submit a chat message to a specific owned persistent conversation. */
export async function sendConversationMessage(
  conversationId: string,
  userMessage: string,
  clientRequestId: string | null,
  signal?: AbortSignal,
  timeoutMs: number = DEFAULT_CHAT_REQUEST_TIMEOUT_MS
): Promise<ChatResponsePayload> {
  const payload: ConversationMessageCreatePayload = {
    message: userMessage,
    client_request_id: clientRequestId ?? undefined,
  };
  return authorizedJsonRequest<ChatResponsePayload>(
    `/conversations/${encodeURIComponent(conversationId)}/messages`,
    {
      method: "POST",
      body: payload,
      signal,
      timeoutMs,
    }
  );
}

/** Export the signed-in user's stored profile, goals, and conversations (`GET /account/export`). */
export async function exportAccountData(
  signal?: AbortSignal
): Promise<AccountDataExportPayload> {
  return authorizedJsonRequest<AccountDataExportPayload>("/account/export", {
    method: "GET",
    signal,
  });
}

/**
 * Permanently delete the signed-in user's account after explicit password reauthentication
 * (`POST /account/delete`). Wrong-password HTTP 401 keeps the user signed in with an inline error,
 * whereas an expired session still throws `AuthenticationRequiredError`.
 */
export async function deleteAccount(
  payload: AccountDeleteRequestPayload,
  signal?: AbortSignal,
  timeoutMs: number = DEFAULT_HEALTH_REQUEST_TIMEOUT_MS
): Promise<AccountDeleteResponsePayload> {
  const abortScope = createTimedAbortScope(timeoutMs, signal);
  const csrfToken = resolveActiveCsrfToken();
  let httpResponse: Response;

  try {
    const headers: Record<string, string> = {
      Accept: "application/json",
      "Content-Type": "application/json",
    };
    if (csrfToken) {
      headers["X-CSRF-Token"] = csrfToken;
    }
    httpResponse = await fetch(`${API_BASE_URL}/account/delete`, {
      method: "POST",
      headers,
      credentials: "include",
      body: JSON.stringify(payload),
      signal: abortScope.signal,
    });
  } catch (caughtError: unknown) {
    if (abortScope.didTimeout()) {
      throw new Error("Account deletion request timed out. Please try again.");
    }
    if (
      signal?.aborted ||
      (caughtError instanceof DOMException && caughtError.name === "AbortError")
    ) {
      throw caughtError instanceof Error
        ? caughtError
        : new DOMException("Request cancelled.", "AbortError");
    }
    throw new Error(
      `Unable to reach the Finance Copilot backend at ${API_BASE_URL}. Please ensure the FastAPI server is running.`
    );
  } finally {
    abortScope.cleanup();
  }

  if (httpResponse.status === 401) {
    const detail = await extractApiErrorDetail(httpResponse);
    if (/password/i.test(detail)) {
      throw new Error(detail);
    }
    setInMemoryCsrfToken(null);
    throw new AuthenticationRequiredError(detail);
  }

  if (!httpResponse.ok) {
    throw new Error(await extractApiErrorDetail(httpResponse));
  }

  setInMemoryCsrfToken(null);
  return (await httpResponse.json()) as AccountDeleteResponsePayload;
}
