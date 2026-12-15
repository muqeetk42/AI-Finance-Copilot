"use client";

/**
 * Primary chat UI component for Finance Copilot (Phase 3.4B).
 *
 * Architectural notes:
 * - Conversation history stays strictly in local React state (`useState`) — no
 *   localStorage, cookies, or database persistence is used.
 * - Renders structured `CalculationCard` components directly from backend
 *   `calculations` (exact Decimal strings, never scraped from AI prose), keeping
 *   deterministic calculator results visually distinct from AI explanations.
 * - Handles conceptual replies, missing-parameter clarifications, successful
 *   calculations, deterministic fallbacks on Round-2 failures/truncation, partial
 *   and total tool failures, and provider errors cleanly.
 * - Renders inline `**bold**` markers safely via `<SafeFormattedText />` without
 *   `dangerouslySetInnerHTML`.
 * - Preserves "New Chat" reset with AbortController and session-ID race guard.
 */

import React, { FormEvent, useEffect, useRef, useState } from "react";

import CalculationCard from "@/components/CalculationCard";
import KnowledgeSources from "@/components/KnowledgeSources";
import SafeFormattedText from "@/components/SafeFormattedText";
import {
  AuthenticationRequiredError,
  fetchBackendHealth,
  sendChatMessage,
} from "@/lib/api";
import { shouldResetAccountChatState } from "@/lib/auth";
import {
  buildContextHistoryPayload,
  DEFAULT_MAX_CONTEXT_CHARS,
  DEFAULT_MAX_HISTORY_TURNS,
  parsePositiveIntConfig,
  shouldCommitAsyncResponse,
} from "@/lib/conversation";
import { formatCalculatorDisplayName } from "@/lib/formatting";
import type { AuthUser } from "@/types/auth";
import type { ConversationMessage, HealthResponsePayload } from "@/types/chat";
import styles from "./ChatInterface.module.css";

interface ChatInterfaceProps {
  currentUser: AuthUser;
  onLogout: () => Promise<void>;
  onSessionExpired: () => void;
}

/** Default experimental educational disclaimer shown persistently in the footer. */
const DEFAULT_FINANCIAL_DISCLAIMER =
  "Finance Copilot is an experimental financial education assistant. Responses are for general educational purposes only, do not constitute personalized financial, investment, tax, or legal advice, and any numerical estimates or calculations are not independently verified.";

// Configurable client-side context limits matching backend defaults.
const MAX_HISTORY_TURNS = parsePositiveIntConfig(
  process.env.NEXT_PUBLIC_MAX_HISTORY_TURNS,
  DEFAULT_MAX_HISTORY_TURNS,
  0
);
const MAX_CONTEXT_CHARS = parsePositiveIntConfig(
  process.env.NEXT_PUBLIC_MAX_CONTEXT_CHARS,
  DEFAULT_MAX_CONTEXT_CHARS,
  500
);

export default function ChatInterface({
  currentUser,
  onLogout,
  onSessionExpired,
}: ChatInterfaceProps): React.JSX.Element {
  // Local-only React state holding the ordered list of user and assistant turns.
  const [conversationMessages, setConversationMessages] = useState<
    ConversationMessage[]
  >([]);

  // Controlled text value for the message input field.
  const [draftMessage, setDraftMessage] = useState<string>("");

  // Tracks whether a `POST /chat` request is currently in flight.
  const [isSendingMessage, setIsSendingMessage] = useState<boolean>(false);

  // Tracks logout submission so double-clicks never trigger concurrent revocations.
  const [isLoggingOut, setIsLoggingOut] = useState<boolean>(false);

  // Holds any human-readable network, validation, or AI provider error message.
  const [requestErrorMessage, setRequestErrorMessage] = useState<string | null>(
    null
  );

  // Updates dynamically if the backend returns an updated disclaimer string.
  const [activeDisclaimer, setActiveDisclaimer] = useState<string>(
    DEFAULT_FINANCIAL_DISCLAIMER
  );

  // Tracks lightweight backend readiness metadata from `GET /health` for the header badge.
  const [backendHealth, setBackendHealth] =
    useState<HealthResponsePayload | null>(null);

  // Monotonically increasing session counter preventing stale in-flight replies
  // from leaking into a freshly reset conversation after clicking "New Chat" or switching accounts.
  const conversationSessionIdRef = useRef<number>(0);

  // Track active server-authenticated user ID to guarantee state wipe + abort on account changes.
  const previousUserIdRef = useRef<string | null>(currentUser.id);

  // Monotonically increasing per-message sequence preventing same-millisecond key collisions (FC-017).
  const messageSequenceRef = useRef<number>(0);

  // Synchronous submission lock preventing duplicate POST /chat calls before React re-renders (FC-017).
  const isSubmittingRef = useRef<boolean>(false);

  // Holds the AbortController for the currently active `POST /chat` request.
  const activeAbortControllerRef = useRef<AbortController | null>(null);

  // Reference used to keep the newest message scrolled into view smoothly.
  const feedBottomAnchorRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    if (shouldResetAccountChatState(previousUserIdRef.current, currentUser.id)) {
      conversationSessionIdRef.current += 1;
      isSubmittingRef.current = false;
      activeAbortControllerRef.current?.abort();
      activeAbortControllerRef.current = null;
      setConversationMessages([]);
      setDraftMessage("");
      setRequestErrorMessage(null);
      setIsSendingMessage(false);
    }
    previousUserIdRef.current = currentUser.id;
  }, [currentUser.id]);

  useEffect(() => {
    let isMounted = true;
    fetchBackendHealth().then((healthData) => {
      if (isMounted && healthData) {
        setBackendHealth(healthData);
      }
    });
    return () => {
      isMounted = false;
      activeAbortControllerRef.current?.abort();
    };
  }, []);

  useEffect(() => {
    feedBottomAnchorRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [conversationMessages, isSendingMessage]);

  /** Compute concise header badge text and styling reflecting live AI, routing, and RAG mode. */
  function getHeaderBadgeInfo(): {
    label: string;
    variant: "live" | "preview" | "mock";
  } {
    if (!backendHealth) {
      return { label: "Experimental AI · Educational", variant: "live" };
    }
    if (backendHealth.llm_provider === "mock") {
      return { label: "Offline Mock Mode", variant: "mock" };
    }
    if (!backendHealth.llm_connected) {
      return { label: "AI Configuration Needed", variant: "mock" };
    }
    if (backendHealth.intelligent_routing_enabled) {
      if (backendHealth.knowledge_retrieval_enabled) {
        if (backendHealth.knowledge_retrieval_policy === "development_preview") {
          return {
            label: "Experimental AI · Dev Preview (Unreviewed RAG)",
            variant: "preview",
          };
        }
        return {
          label: "Experimental AI · Routing + Strict RAG",
          variant: "live",
        };
      }
      return {
        label: backendHealth.financial_tools_enabled
          ? "Experimental AI · Routing + Calculators"
          : "Experimental AI · Routing",
        variant: "live",
      };
    }
    return {
      label: backendHealth.financial_tools_enabled
        ? "Experimental AI · Live + Calculators"
        : "Experimental AI · Live",
      variant: "live",
    };
  }

  /**
   * Reset the current conversation cleanly and invalidate any in-flight request
   * so its eventual response or abort error can never appear in the fresh session.
   */
  function handleNewChat(): void {
    conversationSessionIdRef.current += 1;
    isSubmittingRef.current = false;

    if (activeAbortControllerRef.current) {
      activeAbortControllerRef.current.abort();
      activeAbortControllerRef.current = null;
    }

    setConversationMessages([]);
    setDraftMessage("");
    setRequestErrorMessage(null);
    setIsSendingMessage(false);
  }

  /** Abort in-flight work, wipe client chat state, and revoke the server session. */
  async function handleSignOutClick(): Promise<void> {
    if (isLoggingOut) {
      return;
    }
    setIsLoggingOut(true);
    handleNewChat();
    try {
      await onLogout();
    } finally {
      setIsLoggingOut(false);
    }
  }

  /**
   * Handle form submission: capture bounded prior history before appending the new
   * user turn, call `POST /chat`, and commit the reply only if the session is unchanged.
   */
  async function handleSendMessage(
    formEvent: FormEvent<HTMLFormElement>
  ): Promise<void> {
    formEvent.preventDefault();

    const trimmedInput = draftMessage.trim();
    if (!trimmedInput || isSendingMessage || isSubmittingRef.current) {
      return;
    }
    isSubmittingRef.current = true;

    // Build chronological prior context BEFORE appending the current prompt so
    // the latest user message is never duplicated inside `history`.
    const outgoingHistory = buildContextHistoryPayload(
      conversationMessages,
      trimmedInput,
      MAX_HISTORY_TURNS,
      MAX_CONTEXT_CHARS
    );

    setRequestErrorMessage(null);
    const requestSessionId = conversationSessionIdRef.current;
    const requestAbortController = new AbortController();
    activeAbortControllerRef.current = requestAbortController;

    messageSequenceRef.current += 1;
    const outgoingUserMessageId = `user-${requestSessionId}-${messageSequenceRef.current}`;
    const outgoingUserMessage: ConversationMessage = {
      id: outgoingUserMessageId,
      senderRole: "user",
      content: trimmedInput,
      createdAtIso: new Date().toISOString(),
    };

    setConversationMessages((previousMessages) => [
      ...previousMessages,
      outgoingUserMessage,
    ]);
    setDraftMessage("");
    setIsSendingMessage(true);

    try {
      const backendResponse = await sendChatMessage(
        trimmedInput,
        outgoingHistory,
        requestAbortController.signal
      );

      // Discard stale responses if the user clicked "New Chat" while awaiting the reply.
      if (
        !shouldCommitAsyncResponse(
          requestSessionId,
          conversationSessionIdRef.current
        )
      ) {
        return;
      }

      messageSequenceRef.current += 1;
      const incomingAssistantMessage: ConversationMessage = {
        id: `assistant-${requestSessionId}-${messageSequenceRef.current}`,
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
        retrievedEvidenceSources:
          backendResponse.retrieved_evidence_sources ?? [],
        retrievedSourceIds: backendResponse.retrieved_source_ids ?? [],
        citedSourceIds: backendResponse.cited_source_ids ?? [],
        citationValidationStatus:
          backendResponse.citation_validation_status ?? null,
        knowledgeNotices: backendResponse.knowledge_notices ?? [],
        containsUnreviewedPreviewEvidence: Boolean(
          backendResponse.contains_unreviewed_preview_evidence
        ),
        containsHistoricalEvidence: Boolean(
          backendResponse.contains_historical_evidence
        ),
        sourcesHumanApproved: Boolean(backendResponse.sources_human_approved),
        groundingVerificationStatus:
          backendResponse.grounding_verification_status ?? null,
        groundingVerificationIssues:
          backendResponse.grounding_verification_issues ?? [],
        calculatorVerificationStatus:
          backendResponse.calculator_verification_status ?? null,
        calculatorVerificationIssues:
          backendResponse.calculator_verification_issues ?? [],
        approvedForProductionUse: Boolean(
          backendResponse.approved_for_production_use
        ),
        missingInformationFields:
          backendResponse.missing_information_fields ?? [],
        clarificationReason: backendResponse.clarification_reason ?? null,
        knowledgeLimitationReason:
          backendResponse.knowledge_limitation_reason ?? null,
        isEvidenceOnlyFallback: Boolean(
          backendResponse.is_evidence_only_fallback
        ),
        calculationSummaryText:
          backendResponse.calculation_summary_text ?? null,
        knowledgeExplanationText:
          backendResponse.knowledge_explanation_text ?? null,
        createdAtIso: backendResponse.timestamp,
      };

      setConversationMessages((previousMessages) => [
        ...previousMessages,
        incomingAssistantMessage,
      ]);

      if (backendResponse.disclaimer) {
        setActiveDisclaimer(backendResponse.disclaimer);
      }
    } catch (caughtError: unknown) {
      if (
        !shouldCommitAsyncResponse(
          requestSessionId,
          conversationSessionIdRef.current
        ) ||
        (caughtError instanceof DOMException &&
          caughtError.name === "AbortError")
      ) {
        return;
      }

      if (caughtError instanceof AuthenticationRequiredError) {
        handleNewChat();
        onSessionExpired();
        return;
      }

      // Remove the failed user message so failed turns never contaminate future history,
      // and restore the draft text into the input bar so the user can retry cleanly.
      setConversationMessages((previousMessages) =>
        previousMessages.filter(
          (messageItem) => messageItem.id !== outgoingUserMessageId
        )
      );
      setDraftMessage(trimmedInput);

      const readableError =
        caughtError instanceof Error
          ? caughtError.message
          : "An unexpected error occurred while contacting the backend.";
      setRequestErrorMessage(readableError);
    } finally {
      if (activeAbortControllerRef.current === requestAbortController) {
        activeAbortControllerRef.current = null;
      }
      if (
        shouldCommitAsyncResponse(
          requestSessionId,
          conversationSessionIdRef.current
        )
      ) {
        isSubmittingRef.current = false;
        setIsSendingMessage(false);
      }
    }
  }

  const headerBadge = getHeaderBadgeInfo();
  const canResetChat =
    conversationMessages.length > 0 ||
    draftMessage.length > 0 ||
    requestErrorMessage !== null ||
    isSendingMessage;

  return (
    <main className={styles.pageWrapper}>
      <section className={styles.chatCard} aria-label="Finance Copilot Chat">
        {/* Top Product Header with Status Badge and New Chat Reset Button */}
        <header className={styles.header}>
          <div className={styles.brandGroup}>
            <h1 className={styles.productTitle}>Finance Copilot</h1>
            <p className={styles.subtitle}>
              Experimental financial education assistant · deterministic
              calculators &amp; cited official sources separated from AI prose
            </p>
          </div>
          <div className={styles.headerActions}>
            <span
              className={styles.userIdentityBadge}
              title={`Signed in as ${currentUser.display_name} (${currentUser.email})`}
            >
              Signed in: {currentUser.display_name}
            </span>
            <span
              className={`${styles.phaseBadge} ${
                headerBadge.variant === "live"
                  ? styles.aiStatusBadge
                  : headerBadge.variant === "preview"
                    ? styles.previewStatusBadge
                    : styles.mockStatusBadge
              }`}
            >
              {headerBadge.label}
            </span>
            <button
              type="button"
              className={styles.newChatButton}
              onClick={handleNewChat}
              disabled={!canResetChat || isLoggingOut}
            >
              New Chat
            </button>
            <button
              type="button"
              className={styles.logoutButton}
              onClick={() => void handleSignOutClick()}
              disabled={isLoggingOut}
            >
              {isLoggingOut ? "Signing out…" : "Log out"}
            </button>
          </div>
        </header>

        {/* Scrollable Conversation History */}
        <div
          className={styles.messageFeed}
          role="log"
          aria-live="polite"
          aria-busy={isSendingMessage}
        >
          {conversationMessages.length === 0 ? (
            <div className={styles.emptyState}>
              <p className={styles.emptyStateTitle}>
                Welcome to Finance Copilot
              </p>
              <p className={styles.emptyStateDescription}>
                Ask an educational question or calculate compound interest,
                recurring investments (SIP), loan EMI, emergency fund targets,
                or monthly savings goals—and feel free to ask follow-up
                questions to adjust assumptions. Deterministic calculator
                results are displayed separately from AI explanations.
              </p>
            </div>
          ) : (
            conversationMessages.map((messageItem) => {
              const isUser = messageItem.senderRole === "user";
              const calculations = messageItem.calculations ?? [];
              const failedToolCalls = messageItem.failedToolCalls ?? [];
              const knowledgeCitations = messageItem.knowledgeCitations ?? [];
              const retrievedEvidenceSources =
                messageItem.retrievedEvidenceSources ?? [];
              const recognizedCitationIds =
                (messageItem.citedSourceIds &&
                messageItem.citedSourceIds.length > 0
                  ? messageItem.citedSourceIds
                  : messageItem.retrievedSourceIds) ?? [];

              const isDeterministicFallback =
                messageItem.explanationStatus === "deterministic_fallback";
              const isClarification =
                messageItem.explanationStatus === "clarification_required";
              const isUnsupported =
                messageItem.explanationStatus === "unsupported_request";
              const isInsufficientEvidence =
                messageItem.explanationStatus === "insufficient_evidence";
              const isEvidenceOnlyFallback =
                messageItem.explanationStatus === "evidence_only_fallback" ||
                messageItem.isEvidenceOnlyFallback === true;
              const isFailedTurn = messageItem.explanationStatus === "failed";
              const isCombinedTurn = messageItem.queryRoute === "combined";
              const isGroundedAi =
                !isUser &&
                messageItem.isMockResponse === false &&
                messageItem.explanationStatus === "ai_generated" &&
                (messageItem.queryRoute === "knowledge_retrieval" ||
                  (isCombinedTurn && knowledgeCitations.length > 0));
              const isAiExplanation =
                !isUser &&
                messageItem.isMockResponse === false &&
                !isDeterministicFallback &&
                !isClarification &&
                !isUnsupported &&
                !isInsufficientEvidence &&
                !isEvidenceOnlyFallback &&
                !isFailedTurn &&
                !isGroundedAi;

              const hasKnowledgeSourcesToShow =
                knowledgeCitations.length > 0 ||
                retrievedEvidenceSources.length > 0;

              return (
                <div
                  key={messageItem.id}
                  className={`${styles.messageRow} ${
                    isUser ? styles.userRow : styles.assistantRow
                  }`}
                >
                  <div className={styles.messageMeta}>
                    <span>{isUser ? "You" : "Finance Copilot"}</span>
                    {!isUser && messageItem.isMockResponse === true && (
                      <span className={styles.mockTag}>Mock Response</span>
                    )}
                    {isGroundedAi && (
                      <span className={styles.groundedTag}>
                        Grounded AI Explanation
                      </span>
                    )}
                    {isAiExplanation && (
                      <span className={styles.aiTag}>AI Explanation</span>
                    )}
                    {!isUser && isCombinedTurn && (
                      <span className={styles.combinedTag}>
                        Combined Response
                      </span>
                    )}
                    {!isUser && isDeterministicFallback && (
                      <span className={styles.fallbackTag}>
                        Deterministic Summary
                      </span>
                    )}
                    {!isUser && isEvidenceOnlyFallback && (
                      <span className={styles.fallbackTag}>
                        Evidence-Only Fallback
                      </span>
                    )}
                    {!isUser && isClarification && (
                      <span className={styles.clarificationTag}>
                        Clarification Needed
                      </span>
                    )}
                    {!isUser && isUnsupported && (
                      <span className={styles.unsupportedTag}>
                        Unsupported Capability
                      </span>
                    )}
                    {!isUser && isInsufficientEvidence && (
                      <span className={styles.limitationTag}>
                        Knowledge Limitation
                      </span>
                    )}
                    {!isUser && isFailedTurn && (
                      <span className={styles.failedTag}>Request Issue</span>
                    )}
                    {!isUser && calculations.length > 0 && (
                      <span className={styles.calcCountTag}>
                        {calculations.length === 1
                          ? "1 Calculator Result"
                          : `${calculations.length} Calculator Results`}
                      </span>
                    )}
                    {!isUser && knowledgeCitations.length > 0 && (
                      <span className={styles.citationCountTag}>
                        {knowledgeCitations.length === 1
                          ? "1 Cited Source"
                          : `${knowledgeCitations.length} Cited Sources`}
                      </span>
                    )}
                    {!isUser &&
                      messageItem.containsUnreviewedPreviewEvidence && (
                        <span className={styles.previewTag}>
                          Dev Preview · Unreviewed
                        </span>
                      )}
                    {!isUser && messageItem.containsHistoricalEvidence && (
                      <span className={styles.historicalTag}>
                        Historical Reference
                      </span>
                    )}
                    {!isUser && messageItem.wasTruncated && (
                      <span className={styles.truncatedTag}>Truncated</span>
                    )}
                  </div>

                  {/* Structured Deterministic Financial Calculation Card(s) — Always Separate from Knowledge Prose */}
                  {!isUser && calculations.length > 0 && (
                    <div className={styles.calculationCardsStack}>
                      {calculations.map((calcItem) => (
                        <CalculationCard
                          key={calcItem.tool_call_id}
                          calculation={calcItem}
                        />
                      ))}
                    </div>
                  )}

                  {/* Partial or Complete Tool Failure Details */}
                  {!isUser && failedToolCalls.length > 0 && (
                    <div className={styles.toolFailureBox} role="note">
                      <p className={styles.toolFailureTitle}>
                        Calculator issue ({failedToolCalls.length})
                      </p>
                      <ul className={styles.toolFailureList}>
                        {failedToolCalls.map((failedItem) => (
                          <li key={failedItem.tool_call_id}>
                            <strong>
                              {formatCalculatorDisplayName(failedItem.tool_name)}:
                            </strong>{" "}
                            {failedItem.error?.message ||
                              "Calculation could not be completed."}
                          </li>
                        ))}
                      </ul>
                    </div>
                  )}

                  {/* Assistant Explanation, Clarification, Limitation, or Combined Prose */}
                  <div
                    className={`${styles.messageBubble} ${
                      isUser ? styles.userBubble : styles.assistantBubble
                    }`}
                  >
                    {!isUser && isClarification && (
                      <div className={styles.clarificationBanner} role="note">
                        <strong>Clarification Required (0 AI calls):</strong>{" "}
                        {messageItem.missingInformationFields &&
                        messageItem.missingInformationFields.length > 0
                          ? `Missing required details: ${messageItem.missingInformationFields
                              .map((field) => field.replace(/_/g, " "))
                              .join(", ")}.`
                          : "Please provide the requested details before proceeding."}
                      </div>
                    )}

                    {!isUser && isUnsupported && (
                      <div className={styles.unsupportedBanner} role="note">
                        <strong>Capability Boundary (0 AI calls):</strong>{" "}
                        {messageItem.knowledgeLimitationReason ||
                          "This request is outside Finance Copilot's currently supported capabilities."}
                      </div>
                    )}

                    {!isUser && isInsufficientEvidence && (
                      <div className={styles.limitationBanner} role="note">
                        <strong>Knowledge Governance Abstention:</strong>{" "}
                        {messageItem.knowledgeLimitationReason ||
                          "No eligible authoritative evidence matched active governance filters; no ungrounded AI answer was generated."}
                      </div>
                    )}

                    {!isUser && isEvidenceOnlyFallback && (
                      <div className={styles.fallbackBanner} role="note">
                        <strong>Evidence-Only Fallback:</strong> AI synthesis
                        was unavailable or failed citation validation. Showing
                        verbatim backend-retrieved reference excerpts below.
                      </div>
                    )}

                    {!isUser && messageItem.explanationNotice && (
                      <div className={styles.explanationNotice} role="note">
                        {messageItem.explanationNotice}
                      </div>
                    )}

                    {isUser ? (
                      messageItem.content
                    ) : isCombinedTurn &&
                      messageItem.knowledgeExplanationText ? (
                      <div className={styles.combinedSections}>
                        {calculations.length === 0 &&
                          messageItem.calculationSummaryText && (
                            <div className={styles.combinedSectionBox}>
                              <p className={styles.combinedSectionLabel}>
                                Calculation Subtask
                              </p>
                              <SafeFormattedText
                                text={messageItem.calculationSummaryText}
                              />
                            </div>
                          )}
                        <div className={styles.combinedSectionBox}>
                          <p className={styles.combinedSectionLabel}>
                            Knowledge Explanation
                          </p>
                          <SafeFormattedText
                            text={messageItem.knowledgeExplanationText}
                            recognizedCitationIds={recognizedCitationIds}
                          />
                        </div>
                      </div>
                    ) : (
                      <SafeFormattedText
                        text={messageItem.content}
                        recognizedCitationIds={recognizedCitationIds}
                      />
                    )}

                    {/* Show deterministic fallback summary beneath a truncated AI reply */}
                    {!isUser &&
                      !isDeterministicFallback &&
                      messageItem.wasTruncated &&
                      messageItem.deterministicSummary && (
                        <div className={styles.deterministicFallbackBlock}>
                          <p className={styles.deterministicFallbackLabel}>
                            Complete Deterministic Calculator Summary (No AI)
                          </p>
                          <div className={styles.deterministicFallbackBody}>
                            {messageItem.deterministicSummary}
                          </div>
                        </div>
                      )}

                    {!isUser && messageItem.wasTruncated && (
                      <div className={styles.truncationNotice} role="note">
                        {messageItem.truncationNotice ||
                          "This response reached the maximum length limit and may be incomplete."}
                      </div>
                    )}
                  </div>

                  {/* Backend-Validated Knowledge Source Citations (Strictly Separate from Calculation Cards) */}
                  {!isUser && hasKnowledgeSourcesToShow && (
                    <KnowledgeSources
                      knowledgeCitations={knowledgeCitations}
                      retrievedEvidenceSources={retrievedEvidenceSources}
                      retrievalPolicy={messageItem.retrievalPolicy ?? null}
                      containsUnreviewedPreviewEvidence={Boolean(
                        messageItem.containsUnreviewedPreviewEvidence
                      )}
                      containsHistoricalEvidence={Boolean(
                        messageItem.containsHistoricalEvidence
                      )}
                      isEvidenceOnlyFallback={isEvidenceOnlyFallback}
                      citationValidationStatus={
                        messageItem.citationValidationStatus ?? null
                      }
                      groundingVerificationStatus={
                        messageItem.groundingVerificationStatus ?? null
                      }
                    />
                  )}
                </div>
              );
            })
          )}

          {/* Explicit Loading State */}
          {isSendingMessage && (
            <div className={styles.loadingBubble} role="status">
              Computing &amp; generating educational response…
            </div>
          )}

          <div ref={feedBottomAnchorRef} />
        </div>

        {/* Explicit Error State */}
        {requestErrorMessage && (
          <div className={styles.errorBanner} role="alert">
            <span>{requestErrorMessage}</span>
            <button
              type="button"
              className={styles.dismissButton}
              onClick={() => setRequestErrorMessage(null)}
            >
              Dismiss
            </button>
          </div>
        )}

        {/* Message Input Bar + Persistent Financial Disclaimer */}
        <footer className={styles.composerSection}>
          <form className={styles.inputForm} onSubmit={handleSendMessage}>
            <input
              type="text"
              name="message"
              aria-label="Ask a financial question"
              className={styles.messageInput}
              placeholder="Ask a financial question or follow up on our conversation…"
              value={draftMessage}
              onChange={(changeEvent) =>
                setDraftMessage(changeEvent.target.value)
              }
              disabled={isSendingMessage}
              maxLength={2000}
              autoComplete="off"
            />
            <button
              type="submit"
              className={styles.sendButton}
              disabled={isSendingMessage || draftMessage.trim().length === 0}
            >
              {isSendingMessage ? "Sending…" : "Send"}
            </button>
          </form>

          <p className={styles.disclaimerText}>{activeDisclaimer}</p>
        </footer>
      </section>
    </main>
  );
}
