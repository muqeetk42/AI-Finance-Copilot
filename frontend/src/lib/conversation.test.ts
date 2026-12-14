/**
 * Offline unit tests for frontend conversation context management and New Chat
 * stale-response protection (runs natively on Node 22 with zero extra test libraries).
 */

import assert from "node:assert/strict";
import test from "node:test";

import {
  buildContextHistoryPayload,
  shouldCommitAsyncResponse,
} from "./conversation.ts";
import type { ConversationMessage } from "../types/chat";

function makeMessage(
  id: string,
  senderRole: "user" | "assistant",
  content: string,
  wasTruncated: boolean = false
): ConversationMessage {
  return {
    id,
    senderRole,
    content,
    wasTruncated,
    createdAtIso: "2026-12-10T00:00:00.000Z",
  };
}

test("buildContextHistoryPayload preserves chronological order and excludes latest duplicate", () => {
  const messages: ConversationMessage[] = [
    makeMessage("1", "user", "I earn $4,000 and spend $2,500 on essentials."),
    makeMessage("2", "assistant", "Noted. I will keep $2,500 in mind."),
    makeMessage("3", "user", "What is a 6-month target?"),
  ];

  const history = buildContextHistoryPayload(
    messages,
    "What is a 6-month target?",
    5,
    8000
  );

  assert.deepEqual(history, [
    { role: "user", content: "I earn $4,000 and spend $2,500 on essentials." },
    { role: "assistant", content: "Noted. I will keep $2,500 in mind." },
  ]);
});

test("buildContextHistoryPayload excludes BOTH truncated assistant reply and its paired user prompt (FC-013)", () => {
  const messages: ConversationMessage[] = [
    makeMessage("1", "user", "Explain index funds for my $200,000 portfolio."),
    makeMessage("2", "assistant", "Partial cut-off reply...", true),
    makeMessage("3", "user", "What about emergency funds?"),
    makeMessage("4", "assistant", "Complete emergency fund reply.", false),
  ];

  const history = buildContextHistoryPayload(
    messages,
    "And how much should I save?",
    5,
    8000
  );

  assert.deepEqual(history, [
    { role: "user", content: "What about emergency funds?" },
    { role: "assistant", content: "Complete emergency fund reply." },
  ]);
});

test("buildContextHistoryPayload enforces max turns and max context char budget", () => {
  const messages: ConversationMessage[] = [
    makeMessage("1", "user", "Turn 1 user"),
    makeMessage("2", "assistant", "Turn 1 assistant"),
    makeMessage("3", "user", "Turn 2 user"),
    makeMessage("4", "assistant", "Turn 2 assistant"),
    makeMessage("5", "user", "Turn 3 user"),
    makeMessage("6", "assistant", "Turn 3 assistant"),
  ];

  // Cap at 1 previous turn (= 2 messages)
  const turnCapped = buildContextHistoryPayload(messages, "Turn 4 user", 1, 8000);
  assert.deepEqual(turnCapped, [
    { role: "user", content: "Turn 3 user" },
    { role: "assistant", content: "Turn 3 assistant" },
  ]);

  // Cap by tight total character budget (latest = 11 chars, leaving 40 chars)
  const charCapped = buildContextHistoryPayload(messages, "Turn 4 user", 5, 51);
  assert.deepEqual(charCapped, [
    { role: "user", content: "Turn 3 user" },
    { role: "assistant", content: "Turn 3 assistant" },
  ]);
});

test("shouldCommitAsyncResponse rejects stale in-flight replies after New Chat reset", () => {
  let activeSessionId = 0;

  // Request starts in session 0
  const inFlightSessionId = activeSessionId;
  assert.equal(shouldCommitAsyncResponse(inFlightSessionId, activeSessionId), true);

  // User clicks "New Chat" while request is still in flight -> session increments
  activeSessionId += 1;

  // Late-arriving reply from session 0 must be discarded cleanly
  assert.equal(shouldCommitAsyncResponse(inFlightSessionId, activeSessionId), false);
});

test("buildContextHistoryPayload excludes failed exchange pair so orphaned user prompts never leak (FC-013)", () => {
  const messages: ConversationMessage[] = [
    makeMessage("1", "user", "My loan is $15,000."),
    makeMessage("2", "assistant", "Monthly payment is $470.05."),
    makeMessage("3", "user", "Run broken calculation for €999,999 loan."),
    {
      ...makeMessage("4", "assistant", "Calculation failed."),
      orchestrationStatus: "failed",
      explanationStatus: "failed",
    },
  ];

  const history = buildContextHistoryPayload(
    messages,
    "What if rate increases to 10%?",
    5,
    8000
  );

  assert.deepEqual(history, [
    { role: "user", content: "My loan is $15,000." },
    { role: "assistant", content: "Monthly payment is $470.05." },
  ]);
});

test("buildContextHistoryPayload drops abandoned/unpaired user prompts while retaining clarifications and corrections (FC-013)", () => {
  const messages: ConversationMessage[] = [
    makeMessage("1", "user", "Abandoned loan prompt for INR 50 lakh"),
    makeMessage("2", "user", "What are the capital gains tax thresholds?"),
    {
      ...makeMessage("3", "assistant", "Clarification Needed: please specify country and tax year."),
      orchestrationStatus: "clarification_required",
      explanationStatus: "clarification_required",
    },
    makeMessage("4", "user", "United States, Tax Year 2025"),
    {
      ...makeMessage("5", "assistant", "Knowledge catalog failed validation."),
      orchestrationStatus: "retrieval_error",
      explanationStatus: "failed",
    },
  ];

  const history = buildContextHistoryPayload(
    messages,
    "United States, Tax Year 2025",
    5,
    8000
  );

  assert.deepEqual(history, [
    { role: "user", content: "What are the capital gains tax thresholds?" },
    {
      role: "assistant",
      content: "Clarification Needed: please specify country and tax year.",
    },
  ]);
});
