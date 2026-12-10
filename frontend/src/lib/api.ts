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
} from "@/types/chat";

// Read the public backend URL configured in `.env.local`, defaulting safely to 127.0.0.1:8000.
const API_BASE_URL: string = (
  process.env.NEXT_PUBLIC_API_BASE_URL || "http://127.0.0.1:8000"
).replace(/\/+$/, "");

/**
 * Fetch lightweight backend health metadata (`GET /health`) so the UI badge
 * accurately reflects whether the backend is running in live AI or mock mode.
 */
export async function fetchBackendHealth(): Promise<HealthResponsePayload | null> {
  try {
    const httpResponse = await fetch(`${API_BASE_URL}/health`, {
      method: "GET",
      headers: { Accept: "application/json" },
    });
    if (!httpResponse.ok) {
      return null;
    }
    return (await httpResponse.json()) as HealthResponsePayload;
  } catch {
    return null;
  }
}

/**
 * Send a user chat message (and optional bounded prior history) to `POST /chat`.
 *
 * @param userMessage - Non-empty text entered by the user.
 * @param history - Optional chronological prior `user`/`assistant` turns.
 * @param signal - Optional AbortSignal used when "New Chat" resets an in-flight turn.
 * @returns Parsed `ChatResponsePayload` from the backend.
 * @throws Error with a clean, human-readable message (or AbortError if cancelled).
 */
export async function sendChatMessage(
  userMessage: string,
  history?: ConversationHistoryItem[],
  signal?: AbortSignal
): Promise<ChatResponsePayload> {
  // Include `history` only when non-empty to keep single-turn requests minimal.
  const requestBody: ChatRequestPayload =
    history && history.length > 0
      ? { message: userMessage, history }
      : { message: userMessage };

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
      signal,
    });
  } catch (caughtError: unknown) {
    // Propagate intentional request aborts (e.g., user clicked "New Chat") distinctly.
    if (caughtError instanceof DOMException && caughtError.name === "AbortError") {
      throw caughtError;
    }
    // Catch network-level failures (e.g., backend server not running or blocked CORS origin).
    throw new Error(
      `Unable to reach the Finance Copilot backend at ${API_BASE_URL}. Please ensure the FastAPI server is running.`
    );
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
    throw new Error(serverDetail);
  }

  // Parse and return the validated `ChatResponsePayload` JSON object.
  const responsePayload = (await httpResponse.json()) as ChatResponsePayload;
  return responsePayload;
}
