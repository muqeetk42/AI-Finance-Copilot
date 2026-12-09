/**
 * Centralized HTTP client for communicating with the FastAPI backend.
 * Isolates network URLs, JSON serialization, and error normalization away from UI components.
 */

import type {
  ApiErrorPayload,
  ChatRequestPayload,
  ChatResponsePayload,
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
 * Send a user chat message to `POST /chat` on the FastAPI backend.
 *
 * @param userMessage - Non-empty text entered by the user.
 * @returns Parsed `ChatResponsePayload` from the backend.
 * @throws Error with a clean, human-readable message if the network or provider fails.
 */
export async function sendChatMessage(
  userMessage: string
): Promise<ChatResponsePayload> {
  const requestBody: ChatRequestPayload = {
    message: userMessage,
  };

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
    });
  } catch {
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
