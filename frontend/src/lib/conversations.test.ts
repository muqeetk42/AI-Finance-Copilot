import assert from "node:assert/strict";
import test from "node:test";

import {
  generateClientRequestId,
  mapChatResponseToAssistantMessage,
  mapPersistedMessagesToConversationMessages,
  sortConversationsByUpdated,
} from "./conversations.ts";
import type { ChatResponsePayload } from "../types/chat.ts";
import type { PersistedMessagePayload } from "../types/conversations.ts";

test("mapPersistedMessagesToConversationMessages restores calculation cards, citations, and personalization notices", () => {
  const rows: PersistedMessagePayload[] = [
    {
      id: "msg-2",
      conversation_id: "conv-1",
      sequence_number: 2,
      role: "assistant",
      content: "An illustrative **6-month** emergency target is USD 15,000.00 [S1].",
      status: "completed",
      client_request_id: "req-1",
      created_at: "2026-12-15T08:01:00Z",
      metadata: {
        is_mock: true,
        model: "mock-offline-v1",
        explanation_status: "mock",
        explanation_source: "mock",
        query_route: "financial_tools",
        calculations: [
          {
            tool_call_id: "call-1",
            tool_name: "calculate_emergency_fund",
            status: "success",
            source: "deterministic_calculator",
            validated_inputs: { essential_monthly_expenses: "2500.00", target_months: 6 },
            result: { target_emergency_fund: "15000.00" },
            assumptions: ["Constant essential expenses"],
          },
        ],
        knowledge_citations: [
          {
            source_id: "S1",
            document_id: "doc-1",
            document_title: "Emergency Savings Primer",
            document_version: "1.0",
            chunk_id: "chunk-1",
            publisher: "CFPB",
            canonical_source_url: "https://www.consumerfinance.gov/",
            heading: "Buffer",
            section_path: ["Buffer"],
            start_line: 1,
            end_line: 5,
            source_location: "L1-L5",
            jurisdiction: "us",
            applicable_tax_or_financial_year: "not_applicable",
            publication_date: "2025-01-01",
            last_updated_date: "2025-01-01",
            retrieval_date: "2026-12-15",
            effective_from: "unknown",
            effective_until: "unknown",
            review_status: "pending_human_review",
            applicability_status: "evergreen",
            is_historical: false,
            is_preview_unreviewed: true,
            citation_count_in_answer: 1,
            is_cited: true,
          },
        ],
        cited_source_ids: ["S1"],
        personalization_used: true,
        personalization_fields_used: ["preferred_currency", "monthly_essential_expenses"],
        personalization_notice: "Personalized using saved settings (preferred currency, essential monthly expenses).",
      },
    },
    {
      id: "msg-1",
      conversation_id: "conv-1",
      sequence_number: 1,
      role: "user",
      content: "Calculate my 6-month emergency fund",
      status: "completed",
      client_request_id: "req-1",
      created_at: "2026-12-15T08:00:50Z",
      metadata: null,
    },
  ];

  // Restores sorted sequence (user msg-1 before assistant msg-2)
  const restored = mapPersistedMessagesToConversationMessages(rows);
  assert.equal(restored.length, 2);
  assert.equal(restored[0].senderRole, "user");
  assert.equal(restored[0].id, "msg-1");

  const assistant = restored[1];
  assert.equal(assistant.senderRole, "assistant");
  assert.equal(assistant.calculations?.length, 1);
  assert.equal(assistant.calculations?.[0].result?.target_emergency_fund, "15000.00");
  assert.equal(assistant.knowledgeCitations?.length, 1);
  assert.deepEqual(assistant.citedSourceIds, ["S1"]);
  assert.equal(assistant.personalizationUsed, true);
  assert.match(assistant.personalizationNotice ?? "", /Personalized using saved settings/);
});

test("mapChatResponseToAssistantMessage, generateClientRequestId, and sortConversationsByUpdated preserve live fields", () => {
  const chatResponse: ChatResponsePayload = {
    reply: "Saved cash-flow breakdown",
    is_mock: true,
    disclaimer: "Educational use only.",
    timestamp: "2026-12-15T08:05:00Z",
    conversation_id: "conv-2",
    message_id: "msg-99",
    personalization_used: true,
    personalization_fields_used: ["monthly_income"],
    personalization_notice: "Used monthly income",
  };

  const mapped = mapChatResponseToAssistantMessage(chatResponse, "local-fallback");
  assert.equal(mapped.id, "msg-99");
  assert.equal(mapped.personalizationUsed, true);
  assert.deepEqual(mapped.personalizationFieldsUsed, ["monthly_income"]);

  const reqA = generateClientRequestId();
  const reqB = generateClientRequestId();
  assert.notEqual(reqA, reqB);
  assert.ok(reqA.length >= 8);

  const sorted = sortConversationsByUpdated([
    { id: "a", title: "Older", message_count: 2, created_at: "2026-12-15T01:00:00Z", updated_at: "2026-12-15T02:00:00Z" },
    { id: "b", title: "Newer", message_count: 4, created_at: "2026-12-15T01:00:00Z", updated_at: "2026-12-15T09:00:00Z" },
  ]);
  assert.deepEqual(
    sorted.map((item) => item.id),
    ["b", "a"]
  );
});
