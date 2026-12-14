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
 * Return true when an assistant message represents a failed, errored, or truncated
 * exchange whose entire user+assistant pair must be excluded from future context.
 */
function isIneligibleAssistantTurn(message: ConversationMessage): boolean {
  return (
    message.wasTruncated === true ||
    message.explanationStatus === "failed" ||
    message.orchestrationStatus === "failed" ||
    message.orchestrationStatus === "retrieval_error"
  );
}

/**
 * Prepare a bounded, chronological prior-history payload for `POST /chat`.
 *
 * Phase 5.2 (FC-013) Conversation Reliability:
 * - Groups messages into user-assistant exchanges and excludes BOTH sides of any
 *   failed, truncated, or retrieval-errored exchange so orphaned user messages
 *   (e.g., stale loan amounts, currencies, or failed prompts) never pollute future turns.
 * - Drops any dangling/unpaired orphaned user turn with no completed assistant reply.
 * - Preserves completed exchanges, valid follow-ups, corrections, and clarification turns.
 * - Enforces both turn-count and total character budgets (dropping oldest complete turns
 *   first) and prevents duplicating the latest user message.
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

  const cleanedLatestUserMessage = latestUserMessage.trim();

  // Step 1: Pair user prompts with their subsequent assistant replies so failed,
  // truncated, or abandoned exchanges are excluded atomically (never leaving an
  // orphaned user message behind in outbound history).
  const eligibleMessages: ConversationHistoryItem[] = [];
  let pendingUser: ConversationHistoryItem | null = null;

  for (let idx = 0; idx < existingMessages.length; idx += 1) {
    const message = existingMessages[idx];
    if (message.senderRole !== "user" && message.senderRole !== "assistant") {
      continue;
    }

    const cleanedContent = message.content.trim();
    if (!cleanedContent) {
      if (message.senderRole === "assistant") {
        // Blank assistant reply invalidates its paired user message as well.
        pendingUser = null;
      }
      continue;
    }

    if (message.senderRole === "user") {
      // If a previous user message had no completed assistant reply, drop it as orphaned
      // rather than leaking stale amounts/currencies into unrelated later turns.
      pendingUser = {
        role: "user",
        content: cleanedContent,
      };
      continue;
    }

    // Assistant message: if failed, truncated, or errored, discard BOTH the assistant
    // reply AND its preceding paired user prompt cleanly.
    if (isIneligibleAssistantTurn(message)) {
      pendingUser = null;
      continue;
    }

    // Completed assistant turn (including clarifications & deterministic fallbacks):
    // commit the paired user prompt (if any) followed by this assistant reply.
    if (pendingUser !== null) {
      eligibleMessages.push(pendingUser);
      pendingUser = null;
    }
    eligibleMessages.push({
      role: "assistant",
      content: cleanedContent,
    });
  }

  // Note: any trailing `pendingUser` without a completed assistant reply is intentionally
  // omitted (covers both latest-message deduplication and abandoned/in-flight prompts).

  // Step 2: Extra safeguard against duplicating the latest user prompt at the tail.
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
