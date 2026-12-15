/**
 * Centralized credentialed HTTP client for communicating with the FastAPI backend.
 * Isolates URLs, cookies/CSRF headers, abort cancellation, bounded timeouts, and errors.
 */

import type {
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

/**
 * Send an authenticated user chat message (plus bounded prior history) to `POST /chat`.
 */
export async function sendChatMessage(
  userMessage: string,
  history?: ConversationHistoryItem[],
  signal?: AbortSignal,
  timeoutMs: number = DEFAULT_CHAT_REQUEST_TIMEOUT_MS
): Promise<ChatResponsePayload> {
  const requestBody: ChatRequestPayload =
    history && history.length > 0
      ? { message: userMessage, history }
      : { message: userMessage };

  const abortScope = createTimedAbortScope(timeoutMs, signal);
  const csrfToken = resolveActiveCsrfToken();
  let httpResponse: Response;

  try {
    const headers: Record<string, string> = {
      "Content-Type": "application/json",
      Accept: "application/json",
    };
    if (csrfToken) {
      headers["X-CSRF-Token"] = csrfToken;
    }

    httpResponse = await fetch(`${API_BASE_URL}/chat`, {
      method: "POST",
      headers,
      credentials: "include",
      body: JSON.stringify(requestBody),
      signal: abortScope.signal,
    });
  } catch (caughtError: unknown) {
    if (abortScope.didTimeout()) {
      throw new Error(
        "The request to Finance Copilot timed out. Please try again in a moment."
      );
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
    setInMemoryCsrfToken(null);
    throw new AuthenticationRequiredError(
      await extractApiErrorDetail(httpResponse)
    );
  }

  if (!httpResponse.ok) {
    throw new Error(await extractApiErrorDetail(httpResponse));
  }

  return (await httpResponse.json()) as ChatResponsePayload;
}
