/**
 * TypeScript interfaces mirroring the FastAPI Phase 4.5 OpenAPI contract.
 * Kept strictly synchronized with `backend/app/schemas/chat.py` and
 * `shared/contracts/openapi.json`.
 */

/** Allowed speaker roles in client-supplied conversation history. */
export type ConversationHistoryRole = "user" | "assistant";

/** Deterministic query routes emitted when intelligent routing is active. */
export type QueryRoute =
  | "direct_llm"
  | "financial_tools"
  | "knowledge_retrieval"
  | "combined"
  | "clarification_required"
  | "unsupported_request";

/** Server-enforced knowledge governance policy (never client-selectable). */
export type KnowledgeRetrievalPolicy = "strict" | "development_preview";

/** Single chronological prior turn sent alongside a follow-up question. */
export interface ConversationHistoryItem {
  role: ConversationHistoryRole;
  content: string;
}

/** Request body sent to `POST /chat`. */
export interface ChatRequestPayload {
  message: string;
  history?: ConversationHistoryItem[];
  conversation_id?: string | null;
  client_request_id?: string | null;
}

/** Aggregate token consumption breakdown returned alongside completions. */
export interface TokenUsagePayload {
  input_tokens: number;
  completion_tokens: number;
  total_tokens: number;
}

/** Sanitized error details attached when a deterministic tool call fails. */
export interface ToolErrorDetailPayload {
  code: string;
  message: string;
  field_errors?: Array<Record<string, string>>;
}

/** Backend-resolved structured currency context propagated per calculation (Phase 5.1B). */
export type CurrencyResolutionStatus =
  | "resolved"
  | "unspecified"
  | "ambiguous_symbol"
  | "conflicting";

export type CurrencyProvenance =
  | "current_user_message"
  | "inherited_same_topic_user_turn"
  | "none";

export interface CurrencyContextPayload {
  code?: string | null;
  display_label?: string | null;
  symbol?: string | null;
  minor_unit_decimals: number;
  resolution_status: CurrencyResolutionStatus;
  provenance: CurrencyProvenance;
  detected_markers?: string[];
  ambiguity_note?: string | null;
}

/** Per-field deterministic cross-check record between extracted arguments and user text (Phase 5.1C). */
export interface FieldValidationRecordPayload {
  field_name: string;
  extracted_value: string;
  status:
    | "verified_explicit"
    | "disclosed_default"
    | "unverified_or_ambiguous"
    | "conflicting";
  detail?: string | null;
}

/** Aggregate deterministic input validation summary attached per calculation (Phase 5.1C). */
export interface FinancialInputValidationReportPayload {
  is_valid_to_execute: boolean;
  error_code?: string | null;
  summary_message?: string | null;
  verified_explicit_fields?: string[];
  disclosed_default_fields?: string[];
  unverified_fields?: string[];
  conflicting_fields?: Array<Record<string, string>>;
  field_records?: FieldValidationRecordPayload[];
}

/** Structured deterministic financial calculator result (exact Decimal strings). */
export interface ChatCalculationItemPayload {
  tool_call_id: string;
  tool_name: string;
  status: "success" | "error";
  source: "deterministic_calculator";
  validated_inputs?: Record<string, unknown> | null;
  result?: Record<string, unknown> | null;
  assumptions: string[];
  rounding_convention?: string | null;
  currency?: CurrencyContextPayload | null;
  input_validation?: FinancialInputValidationReportPayload | null;
  error?: ToolErrorDetailPayload | null;
}

/** Backend-resolved authoritative knowledge source citation or evidence record. */
export interface ChatKnowledgeCitationPayload {
  source_id: string;
  document_id: string;
  document_title: string;
  document_version: string;
  chunk_id: string;
  publisher: string;
  canonical_source_url: string;
  heading: string;
  section_path: string[];
  start_line: number;
  end_line: number;
  source_location: string;
  jurisdiction: string;
  applicable_tax_or_financial_year: string;
  publication_date: string;
  last_updated_date: string;
  retrieval_date: string;
  effective_from: string;
  effective_until: string;
  review_status: string;
  applicability_status: string;
  is_historical: boolean;
  is_preview_unreviewed: boolean;
  freshness_warning?: string | null;
  citation_count_in_answer: number;
  is_cited: boolean;
  excerpt?: string | null;
}

/** Sanitized upstream provider rate-limit header snapshot. */
export interface RateLimitSnapshotPayload {
  limit_requests?: number | null;
  remaining_requests?: number | null;
  limit_tokens?: number | null;
  remaining_tokens?: number | null;
  reset_requests?: string | null;
  reset_requests_seconds?: number | null;
  reset_tokens?: string | null;
  reset_tokens_seconds?: number | null;
  retry_after_seconds?: number | null;
}

/** Provenance & completion lifecycle status for the explanation text. */
export type ExplanationStatus =
  | "ai_generated"
  | "ai_truncated"
  | "deterministic_fallback"
  | "clarification_required"
  | "unsupported_request"
  | "insufficient_evidence"
  | "evidence_only_fallback"
  | "mock"
  | "failed";

/** Origin of the explanation text. */
export type ExplanationSource =
  | "llm"
  | "deterministic_formatter"
  | "deterministic_router"
  | "knowledge_fallback"
  | "mock"
  | "none";

/** Validated response body returned by `POST /chat`. */
export interface ChatResponsePayload {
  reply: string;
  is_mock: boolean;
  disclaimer: string;
  timestamp: string;
  provider?: string;
  model?: string | null;
  finish_reason?: string | null;
  was_truncated?: boolean;
  truncation_notice?: string | null;
  latency_seconds?: number | null;
  usage?: TokenUsagePayload | null;
  context_messages_used?: number;
  tools_enabled?: boolean;
  orchestration_status?: string;
  calculations?: ChatCalculationItemPayload[];
  failed_tool_calls?: ChatCalculationItemPayload[];
  explanation_status?: ExplanationStatus;
  explanation_source?: ExplanationSource;
  explanation_notice?: string | null;
  explanation_is_verified?: false;
  inputs_are_verified?: false;
  deterministic_summary?: string | null;
  inference_request_count?: number;
  tool_rounds_executed?: number;
  rate_limit_info?: RateLimitSnapshotPayload | null;
  // Phase 4.5 routing, RAG & citation governance fields
  intelligent_routing_enabled?: boolean;
  knowledge_retrieval_enabled?: boolean;
  query_route?: QueryRoute | null;
  routing_reason_code?: string | null;
  retrieval_policy?: KnowledgeRetrievalPolicy | null;
  retrieval_status?: string | null;
  generation_status?: string | null;
  knowledge_citations?: ChatKnowledgeCitationPayload[];
  retrieved_evidence_sources?: ChatKnowledgeCitationPayload[];
  retrieved_source_ids?: string[];
  cited_source_ids?: string[];
  citation_validation_status?: string | null;
  citations_verify_factual_accuracy?: false;
  evidence_jurisdictions?: string[];
  evidence_applicable_dates?: Array<Record<string, string>>;
  knowledge_notices?: string[];
  contains_unreviewed_preview_evidence?: boolean;
  contains_historical_evidence?: boolean;
  sources_human_approved?: boolean;
  grounding_verification_status?: string | null;
  grounding_verification_issues?: string[];
  calculator_verification_status?: string | null;
  calculator_verification_issues?: string[];
  approved_for_production_use?: boolean;
  missing_information_fields?: string[];
  clarification_reason?: string | null;
  knowledge_limitation_reason?: string | null;
  is_evidence_only_fallback?: boolean;
  calculation_summary_text?: string | null;
  knowledge_explanation_text?: string | null;
  // Phase 6.2 persistence & transparent personalization fields
  conversation_id?: string | null;
  message_id?: string | null;
  personalization_used?: boolean;
  personalization_fields_used?: string[];
  personalization_notice?: string | null;
}

/** Response body returned by `GET /health`. */
export interface HealthResponsePayload {
  status: "ok";
  service: string;
  phase: string;
  llm_connected: boolean;
  llm_provider?: string;
  model?: string | null;
  financial_tools_enabled?: boolean;
  intelligent_routing_enabled?: boolean;
  knowledge_retrieval_enabled?: boolean;
  knowledge_retrieval_policy?: KnowledgeRetrievalPolicy;
  database_configured?: boolean;
  shared_quota_enabled?: boolean;
  public_registration_enabled?: boolean;
}

/** Standardized JSON error body returned by FastAPI exception handlers. */
export interface ApiErrorPayload {
  error?: string;
  detail?: string;
}

/** Represents a single turn stored strictly in local React conversation state. */
export interface ConversationMessage {
  id: string;
  senderRole: ConversationHistoryRole;
  content: string;
  isMockResponse?: boolean;
  modelName?: string | null;
  wasTruncated?: boolean;
  truncationNotice?: string | null;
  orchestrationStatus?: string;
  explanationStatus?: ExplanationStatus;
  explanationSource?: ExplanationSource;
  explanationNotice?: string | null;
  deterministicSummary?: string | null;
  calculations?: ChatCalculationItemPayload[];
  failedToolCalls?: ChatCalculationItemPayload[];
  displayCurrency?: string | null;
  inferenceRequestCount?: number;
  // Phase 4.5 routing & RAG fields (never trusted when sent back to backend)
  queryRoute?: QueryRoute | null;
  routingReasonCode?: string | null;
  retrievalPolicy?: KnowledgeRetrievalPolicy | null;
  retrievalStatus?: string | null;
  generationStatus?: string | null;
  knowledgeCitations?: ChatKnowledgeCitationPayload[];
  retrievedEvidenceSources?: ChatKnowledgeCitationPayload[];
  retrievedSourceIds?: string[];
  citedSourceIds?: string[];
  citationValidationStatus?: string | null;
  knowledgeNotices?: string[];
  containsUnreviewedPreviewEvidence?: boolean;
  containsHistoricalEvidence?: boolean;
  sourcesHumanApproved?: boolean;
  groundingVerificationStatus?: string | null;
  groundingVerificationIssues?: string[];
  calculatorVerificationStatus?: string | null;
  calculatorVerificationIssues?: string[];
  approvedForProductionUse?: boolean;
  missingInformationFields?: string[];
  clarificationReason?: string | null;
  knowledgeLimitationReason?: string | null;
  isEvidenceOnlyFallback?: boolean;
  calculationSummaryText?: string | null;
  knowledgeExplanationText?: string | null;
  personalizationUsed?: boolean;
  personalizationFieldsUsed?: string[];
  personalizationNotice?: string | null;
  createdAtIso: string;
}
