/**
 * Centralized HTTP client for communicating with the FastAPI backend.
 * Isolates network URLs, JSON serialization, abort cancellation, and error normalization.
 */

import type {
  ApiErrorPayload,
  ChatRequestPayload,
  ChatResponsePayload,
  ConversationHistoryItem,
  HealthResponsePayload,
} from "../types/chat";

// Read the public backend URL configured in `.env.local`, defaulting safely to 127.0.0.1:8000.
const API_BASE_URL: string = (
  process.env.NEXT_PUBLIC_API_BASE_URL || "http://127.0.0.1:8000"
).replace(/\/+$/, "");

/** Default client request timeout for `/chat` (exceeds backend's 25s LLM timeout). */
export const DEFAULT_CHAT_REQUEST_TIMEOUT_MS = 35_000;

/** Default client timeout for lightweight `/health` checks. */
export const DEFAULT_HEALTH_REQUEST_TIMEOUT_MS = 8_000;

/**
 * Combine an optional caller AbortSignal (e.g. "New Chat" reset) with a bounded
 * timeout timer so stalled network sockets never hang the UI indefinitely (FC-017).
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

/**
 * Fetch lightweight backend health metadata (`GET /health`) so the UI badge
 * accurately reflects whether the backend is running in live AI or mock mode.
 */
export async function fetchBackendHealth(
  timeoutMs: number = DEFAULT_HEALTH_REQUEST_TIMEOUT_MS
): Promise<HealthResponsePayload | null> {
  const abortScope = createTimedAbortScope(timeoutMs);
  try {
    const httpResponse = await fetch(`${API_BASE_URL}/health`, {
      method: "GET",
      headers: { Accept: "application/json" },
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
 * Send a user chat message (and optional bounded prior history) to `POST /chat`.
 *
 * @param userMessage - Non-empty text entered by the user.
 * @param history - Optional chronological prior `user`/`assistant` turns.
 * @param signal - Optional AbortSignal used when "New Chat" resets an in-flight turn.
 * @param timeoutMs - Optional bounded request timeout in milliseconds.
 * @returns Parsed `ChatResponsePayload` from the backend.
 * @throws Error with a clean, human-readable message (or AbortError if cancelled by caller).
 */
export async function sendChatMessage(
  userMessage: string,
  history?: ConversationHistoryItem[],
  signal?: AbortSignal,
  timeoutMs: number = DEFAULT_CHAT_REQUEST_TIMEOUT_MS
): Promise<ChatResponsePayload> {
  // Include `history` only when non-empty to keep single-turn requests minimal.
  const requestBody: ChatRequestPayload =
    history && history.length > 0
      ? { message: userMessage, history }
      : { message: userMessage };

  const abortScope = createTimedAbortScope(timeoutMs, signal);
  let httpResponse: Response;

  try {
    // Perform the cross-origin POST request to FastAPI's `/chat` route.
    httpResponse = await fetch(`${API_BASE_URL}/chat`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Accept: "application/json",
      },
      body: JSON.stringify(requestBody),
      signal: abortScope.signal,
    });
  } catch (caughtError: unknown) {
    // Distinguish client timeout aborts from intentional caller cancellation ("New Chat").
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
    // Catch network-level failures (e.g., backend server not running or blocked CORS origin).
    throw new Error(
      `Unable to reach the Finance Copilot backend at ${API_BASE_URL}. Please ensure the FastAPI server is running.`
    );
  } finally {
    abortScope.cleanup();
  }

  // Handle non-2xx HTTP statuses by extracting FastAPI's sanitized ErrorResponse detail.
  if (!httpResponse.ok) {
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
    throw new Error(serverDetail);
  }

  // Parse and return the validated `ChatResponsePayload` JSON object.
  const responsePayload = (await httpResponse.json()) as ChatResponsePayload;
  return responsePayload;
}
