/**
 * Pure, framework-free conversation context helpers for Finance Copilot (Phase 2.4).
 *
 * Responsibilities:
 * - Build a clean, bounded, chronological `history` array from local React state.
 * - Exclude incomplete/truncated responses and blank entries so noisy data never
 *   pollutes follow-up turns.
 * - Prevent duplicating the latest user prompt at the end of `history`.
 * - Guard against race conditions where an older in-flight response resolves
 *   after the user clicks "New Chat".
 */

import type {
  ConversationHistoryItem,
  ConversationMessage,
} from "../types/chat";

/** Default maximum number of prior conversation turns retained (5 turns = 10 messages). */
export const DEFAULT_MAX_HISTORY_TURNS = 5;

/** Default total character budget across prior history + latest user message. */
export const DEFAULT_MAX_CONTEXT_CHARS = 8000;

/**
 * Parse a positive integer from a public environment string with a safe fallback.
 */
export function parsePositiveIntConfig(
  rawValue: string | undefined,
  fallbackValue: number,
  minimumValue: number
): number {
  if (!rawValue || !rawValue.trim()) {
    return fallbackValue;
  }
  const parsed = Number.parseInt(rawValue.trim(), 10);
  if (Number.isNaN(parsed) || parsed < minimumValue) {
    return fallbackValue;
  }
  return parsed;
}

/**
 * Prepare a bounded, chronological prior-history payload for `POST /chat`.
 *
 * Excludes truncated/incomplete assistant turns, enforces both turn-count and
 * total character budgets by dropping oldest turns first, and prevents duplicating
 * the latest user message.
 */
export function buildContextHistoryPayload(
  existingMessages: readonly ConversationMessage[],
  latestUserMessage: string,
  maxTurns: number = DEFAULT_MAX_HISTORY_TURNS,
  maxContextChars: number = DEFAULT_MAX_CONTEXT_CHARS
): ConversationHistoryItem[] {
  const maxHistoryMessages = Math.max(0, maxTurns) * 2;
  if (maxHistoryMessages === 0 || existingMessages.length === 0) {
    return [];
  }

  // Step 1: Retain only completed, non-empty `user` and `assistant` messages.
  // Incomplete (truncated) or failed turns are intentionally excluded from history.
  const eligibleMessages: ConversationHistoryItem[] = [];
  for (const message of existingMessages) {
    if (message.senderRole !== "user" && message.senderRole !== "assistant") {
      continue;
    }
    if (
      message.wasTruncated === true ||
      message.explanationStatus === "failed" ||
      message.orchestrationStatus === "failed" ||
      message.orchestrationStatus === "retrieval_error"
    ) {
      continue;
    }
    const cleanedContent = message.content.trim();
    if (!cleanedContent) {
      continue;
    }
    eligibleMessages.push({
      role: message.senderRole,
      content: cleanedContent,
    });
  }

  // Step 2: Avoid duplicating the latest user prompt if it appears at the tail.
  const cleanedLatestUserMessage = latestUserMessage.trim();
  while (
    eligibleMessages.length > 0 &&
    eligibleMessages[eligibleMessages.length - 1].role === "user" &&
    eligibleMessages[eligibleMessages.length - 1].content ===
      cleanedLatestUserMessage
  ) {
    eligibleMessages.pop();
  }

  // Step 3: Walk newest -> oldest, stopping once message count or char budget is full.
  const remainingCharBudget = Math.max(
    0,
    maxContextChars - cleanedLatestUserMessage.length
  );
  const retainedNewestFirst: ConversationHistoryItem[] = [];
  let accumulatedChars = 0;

  for (let idx = eligibleMessages.length - 1; idx >= 0; idx -= 1) {
    if (retainedNewestFirst.length >= maxHistoryMessages) {
      break;
    }
    const candidate = eligibleMessages[idx];
    if (accumulatedChars + candidate.content.length > remainingCharBudget) {
      break;
    }
    retainedNewestFirst.push(candidate);
    accumulatedChars += candidate.content.length;
  }

  // Step 4: Reverse back into strict chronological order (oldest retained -> newest retained).
  retainedNewestFirst.reverse();
  return retainedNewestFirst;
}

/**
 * Verify an asynchronous response still belongs to the active conversation session.
 * Returns `false` if the user clicked "New Chat" while the request was in flight.
 */
export function shouldCommitAsyncResponse(
  requestSessionId: number,
  activeSessionId: number
): boolean {
  return requestSessionId === activeSessionId;
}
