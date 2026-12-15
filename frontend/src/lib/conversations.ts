/**
 * Pure helpers mapping backend Phase 6.2 persisted conversations/messages to UI state.
 * Keeps structured calculation cards, citations, safety notices, and personalization disclosures intact.
 */

import type {
  ChatCalculationItemPayload,
  ChatKnowledgeCitationPayload,
  ChatResponsePayload,
  ConversationMessage,
  ExplanationSource,
  ExplanationStatus,
  KnowledgeRetrievalPolicy,
  QueryRoute,
} from "../types/chat";
import type {
  ConversationSummaryPayload,
  PersistedMessagePayload,
} from "../types/conversations";

let fallbackRequestSequence = 0;

/** Generate an idempotent per-submission request ID for duplicate-write protection. */
export function generateClientRequestId(): string {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return crypto.randomUUID();
  }
  fallbackRequestSequence += 1;
  return `req-${Date.now()}-${fallbackRequestSequence}`;
}

/** Sort conversation summaries newest-first matching backend ordering. */
export function sortConversationsByUpdated(
  conversations: readonly ConversationSummaryPayload[]
): ConversationSummaryPayload[] {
  return [...conversations].sort((a, b) => {
    const timeDiff = Date.parse(b.updated_at) - Date.parse(a.updated_at);
    return Number.isNaN(timeDiff) ? 0 : timeDiff;
  });
}

/** Map a live or idempotent `ChatResponsePayload` into a UI `ConversationMessage`. */
export function mapChatResponseToAssistantMessage(
  backendResponse: ChatResponsePayload,
  localId: string
): ConversationMessage {
  return {
    id: backendResponse.message_id || localId,
    senderRole: "assistant",
    content: backendResponse.reply,
    isMockResponse: backendResponse.is_mock,
    modelName: backendResponse.model,
    wasTruncated: Boolean(backendResponse.was_truncated),
    truncationNotice: backendResponse.truncation_notice,
    orchestrationStatus: backendResponse.orchestration_status,
    explanationStatus: backendResponse.explanation_status,
    explanationSource: backendResponse.explanation_source,
    explanationNotice: backendResponse.explanation_notice,
    deterministicSummary: backendResponse.deterministic_summary,
    calculations: backendResponse.calculations ?? [],
    failedToolCalls: backendResponse.failed_tool_calls ?? [],
    displayCurrency: null,
    inferenceRequestCount: backendResponse.inference_request_count,
    queryRoute: backendResponse.query_route ?? null,
    routingReasonCode: backendResponse.routing_reason_code ?? null,
    retrievalPolicy: backendResponse.retrieval_policy ?? null,
    retrievalStatus: backendResponse.retrieval_status ?? null,
    generationStatus: backendResponse.generation_status ?? null,
    knowledgeCitations: backendResponse.knowledge_citations ?? [],
    retrievedEvidenceSources: backendResponse.retrieved_evidence_sources ?? [],
    retrievedSourceIds: backendResponse.retrieved_source_ids ?? [],
    citedSourceIds: backendResponse.cited_source_ids ?? [],
    citationValidationStatus: backendResponse.citation_validation_status ?? null,
    knowledgeNotices: backendResponse.knowledge_notices ?? [],
    containsUnreviewedPreviewEvidence: Boolean(
      backendResponse.contains_unreviewed_preview_evidence
    ),
    containsHistoricalEvidence: Boolean(backendResponse.contains_historical_evidence),
    sourcesHumanApproved: Boolean(backendResponse.sources_human_approved),
    groundingVerificationStatus: backendResponse.grounding_verification_status ?? null,
    groundingVerificationIssues: backendResponse.grounding_verification_issues ?? [],
    calculatorVerificationStatus:
      backendResponse.calculator_verification_status ?? null,
    calculatorVerificationIssues: backendResponse.calculator_verification_issues ?? [],
    approvedForProductionUse: Boolean(backendResponse.approved_for_production_use),
    missingInformationFields: backendResponse.missing_information_fields ?? [],
    clarificationReason: backendResponse.clarification_reason ?? null,
    knowledgeLimitationReason: backendResponse.knowledge_limitation_reason ?? null,
    isEvidenceOnlyFallback: Boolean(backendResponse.is_evidence_only_fallback),
    calculationSummaryText: backendResponse.calculation_summary_text ?? null,
    knowledgeExplanationText: backendResponse.knowledge_explanation_text ?? null,
    personalizationUsed: Boolean(backendResponse.personalization_used),
    personalizationFieldsUsed: backendResponse.personalization_fields_used ?? [],
    personalizationNotice: backendResponse.personalization_notice ?? null,
    createdAtIso: backendResponse.timestamp,
  };
}

/** Restore a PostgreSQL-persisted message list into rich UI `ConversationMessage` cards. */
export function mapPersistedMessagesToConversationMessages(
  persistedMessages: readonly PersistedMessagePayload[]
): ConversationMessage[] {
  const ordered = [...persistedMessages].sort(
    (a, b) => a.sequence_number - b.sequence_number
  );

  return ordered.map((row) => {
    if (row.role === "user") {
      return {
        id: row.id,
        senderRole: "user",
        content: row.content,
        createdAtIso: row.created_at,
      };
    }

    const meta = (row.metadata ?? {}) as Record<string, unknown>;
    return {
      id: row.id,
      senderRole: "assistant",
      content: row.content,
      isMockResponse: Boolean(meta.is_mock),
      modelName: typeof meta.model === "string" ? meta.model : null,
      wasTruncated: Boolean(meta.was_truncated),
      truncationNotice:
        typeof meta.truncation_notice === "string" ? meta.truncation_notice : null,
      orchestrationStatus:
        typeof meta.orchestration_status === "string"
          ? meta.orchestration_status
          : undefined,
      explanationStatus: meta.explanation_status as ExplanationStatus | undefined,
      explanationSource: meta.explanation_source as ExplanationSource | undefined,
      explanationNotice:
        typeof meta.explanation_notice === "string" ? meta.explanation_notice : null,
      deterministicSummary:
        typeof meta.deterministic_summary === "string"
          ? meta.deterministic_summary
          : null,
      calculations: Array.isArray(meta.calculations)
        ? (meta.calculations as ChatCalculationItemPayload[])
        : [],
      failedToolCalls: Array.isArray(meta.failed_tool_calls)
        ? (meta.failed_tool_calls as ChatCalculationItemPayload[])
        : [],
      displayCurrency: null,
      inferenceRequestCount:
        typeof meta.inference_request_count === "number"
          ? meta.inference_request_count
          : undefined,
      queryRoute: (meta.query_route as QueryRoute | null) ?? null,
      routingReasonCode:
        typeof meta.routing_reason_code === "string" ? meta.routing_reason_code : null,
      retrievalPolicy:
        (meta.retrieval_policy as KnowledgeRetrievalPolicy | null) ?? null,
      retrievalStatus:
        typeof meta.retrieval_status === "string" ? meta.retrieval_status : null,
      generationStatus:
        typeof meta.generation_status === "string" ? meta.generation_status : null,
      knowledgeCitations: Array.isArray(meta.knowledge_citations)
        ? (meta.knowledge_citations as ChatKnowledgeCitationPayload[])
        : [],
      retrievedEvidenceSources: Array.isArray(meta.retrieved_evidence_sources)
        ? (meta.retrieved_evidence_sources as ChatKnowledgeCitationPayload[])
        : [],
      retrievedSourceIds: Array.isArray(meta.retrieved_source_ids)
        ? (meta.retrieved_source_ids as string[])
        : [],
      citedSourceIds: Array.isArray(meta.cited_source_ids)
        ? (meta.cited_source_ids as string[])
        : [],
      citationValidationStatus:
        typeof meta.citation_validation_status === "string"
          ? meta.citation_validation_status
          : null,
      knowledgeNotices: Array.isArray(meta.knowledge_notices)
        ? (meta.knowledge_notices as string[])
        : [],
      containsUnreviewedPreviewEvidence: Boolean(
        meta.contains_unreviewed_preview_evidence
      ),
      containsHistoricalEvidence: Boolean(meta.contains_historical_evidence),
      sourcesHumanApproved: Boolean(meta.sources_human_approved),
      groundingVerificationStatus:
        typeof meta.grounding_verification_status === "string"
          ? meta.grounding_verification_status
          : null,
      groundingVerificationIssues: Array.isArray(meta.grounding_verification_issues)
        ? (meta.grounding_verification_issues as string[])
        : [],
      calculatorVerificationStatus:
        typeof meta.calculator_verification_status === "string"
          ? meta.calculator_verification_status
          : null,
      calculatorVerificationIssues: Array.isArray(meta.calculator_verification_issues)
        ? (meta.calculator_verification_issues as string[])
        : [],
      approvedForProductionUse: Boolean(meta.approved_for_production_use),
      missingInformationFields: Array.isArray(meta.missing_information_fields)
        ? (meta.missing_information_fields as string[])
        : [],
      clarificationReason:
        typeof meta.clarification_reason === "string"
          ? meta.clarification_reason
          : null,
      knowledgeLimitationReason:
        typeof meta.knowledge_limitation_reason === "string"
          ? meta.knowledge_limitation_reason
          : null,
      isEvidenceOnlyFallback: Boolean(meta.is_evidence_only_fallback),
      calculationSummaryText:
        typeof meta.calculation_summary_text === "string"
          ? meta.calculation_summary_text
          : null,
      knowledgeExplanationText:
        typeof meta.knowledge_explanation_text === "string"
          ? meta.knowledge_explanation_text
          : null,
      personalizationUsed: Boolean(meta.personalization_used),
      personalizationFieldsUsed: Array.isArray(meta.personalization_fields_used)
        ? (meta.personalization_fields_used as string[])
        : [],
      personalizationNotice:
        typeof meta.personalization_notice === "string"
          ? meta.personalization_notice
          : null,
      createdAtIso: row.created_at,
    };
  });
}
