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
import SafeFormattedText from "@/components/SafeFormattedText";
import { fetchBackendHealth, sendChatMessage } from "@/lib/api";
import {
  buildContextHistoryPayload,
  DEFAULT_MAX_CONTEXT_CHARS,
  DEFAULT_MAX_HISTORY_TURNS,
  parsePositiveIntConfig,
  shouldCommitAsyncResponse,
} from "@/lib/conversation";
import { resolveUnambiguousCurrency } from "@/lib/formatting";
import type { ConversationMessage, HealthResponsePayload } from "@/types/chat";
import styles from "./ChatInterface.module.css";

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

export default function ChatInterface(): React.JSX.Element {
  // Local-only React state holding the ordered list of user and assistant turns.
  const [conversationMessages, setConversationMessages] = useState<
    ConversationMessage[]
  >([]);

  // Controlled text value for the message input field.
  const [draftMessage, setDraftMessage] = useState<string>("");

  // Tracks whether a `POST /chat` request is currently in flight.
  const [isSendingMessage, setIsSendingMessage] = useState<boolean>(false);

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
  // from leaking into a freshly reset conversation after clicking "New Chat".
  const conversationSessionIdRef = useRef<number>(0);

  // Holds the AbortController for the currently active `POST /chat` request.
  const activeAbortControllerRef = useRef<AbortController | null>(null);

  // Reference used to keep the newest message scrolled into view smoothly.
  const feedBottomAnchorRef = useRef<HTMLDivElement | null>(null);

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

  /** Compute concise header badge text and styling reflecting live AI + tool mode. */
  function getHeaderBadgeInfo(): { label: string; isLiveAi: boolean } {
    if (!backendHealth) {
      return { label: "Experimental AI · Educational", isLiveAi: true };
    }
    if (backendHealth.llm_connected) {
      return {
        label: backendHealth.financial_tools_enabled
          ? "Experimental AI · Live + Calculators"
          : "Experimental AI · Live",
        isLiveAi: true,
      };
    }
    if (backendHealth.llm_provider === "mock") {
      return { label: "Offline Mock Mode", isLiveAi: false };
    }
    return { label: "AI Configuration Needed", isLiveAi: false };
  }

  /**
   * Reset the current conversation cleanly and invalidate any in-flight request
   * so its eventual response or abort error can never appear in the fresh session.
   */
  function handleNewChat(): void {
    conversationSessionIdRef.current += 1;

    if (activeAbortControllerRef.current) {
      activeAbortControllerRef.current.abort();
      activeAbortControllerRef.current = null;
    }

    setConversationMessages([]);
    setDraftMessage("");
    setRequestErrorMessage(null);
    setIsSendingMessage(false);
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
    if (!trimmedInput || isSendingMessage) {
      return;
    }

    // Build chronological prior context BEFORE appending the current prompt so
    // the latest user message is never duplicated inside `history`.
    const outgoingHistory = buildContextHistoryPayload(
      conversationMessages,
      trimmedInput,
      MAX_HISTORY_TURNS,
      MAX_CONTEXT_CHARS
    );

    // Resolve unambiguous currency from the user's messages (never assuming USD/INR).
    const priorUserTexts = conversationMessages
      .filter((msg) => msg.senderRole === "user")
      .map((msg) => msg.content);
    const resolvedDisplayCurrency = resolveUnambiguousCurrency(
      trimmedInput,
      priorUserTexts
    );

    setRequestErrorMessage(null);
    const requestSessionId = conversationSessionIdRef.current;
    const requestAbortController = new AbortController();
    activeAbortControllerRef.current = requestAbortController;

    const outgoingUserMessageId = `user-${Date.now()}`;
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

      const incomingAssistantMessage: ConversationMessage = {
        id: `assistant-${Date.now()}`,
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
        displayCurrency: resolvedDisplayCurrency,
        inferenceRequestCount: backendResponse.inference_request_count,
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
              calculators separated from AI explanations
            </p>
          </div>
          <div className={styles.headerActions}>
            <span
              className={`${styles.phaseBadge} ${
                headerBadge.isLiveAi
                  ? styles.aiStatusBadge
                  : styles.mockStatusBadge
              }`}
            >
              {headerBadge.label}
            </span>
            <button
              type="button"
              className={styles.newChatButton}
              onClick={handleNewChat}
              disabled={!canResetChat}
            >
              New Chat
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
              const isDeterministicFallback =
                messageItem.explanationStatus === "deterministic_fallback";
              const isFailedTurn = messageItem.explanationStatus === "failed";
              const isAiExplanation =
                !isUser &&
                messageItem.isMockResponse === false &&
                !isDeterministicFallback &&
                !isFailedTurn;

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
                    {isAiExplanation && (
                      <span className={styles.aiTag}>AI Explanation</span>
                    )}
                    {!isUser && isDeterministicFallback && (
                      <span className={styles.fallbackTag}>
                        Deterministic Summary
                      </span>
                    )}
                    {!isUser && isFailedTurn && (
                      <span className={styles.failedTag}>
                        Calculation Failed
                      </span>
                    )}
                    {!isUser && calculations.length > 0 && (
                      <span className={styles.calcCountTag}>
                        {calculations.length === 1
                          ? "1 Calculator Result"
                          : `${calculations.length} Calculator Results`}
                      </span>
                    )}
                    {!isUser && messageItem.wasTruncated && (
                      <span className={styles.truncatedTag}>Truncated</span>
                    )}
                  </div>

                  {/* Structured Deterministic Financial Calculation Card(s) */}
                  {!isUser && calculations.length > 0 && (
                    <div className={styles.calculationCardsStack}>
                      {calculations.map((calcItem) => (
                        <CalculationCard
                          key={calcItem.tool_call_id}
                          calculation={calcItem}
                          currency={messageItem.displayCurrency ?? null}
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
                            <strong>{failedItem.tool_name}:</strong>{" "}
                            {failedItem.error?.message ||
                              "Calculation could not be completed."}
                          </li>
                        ))}
                      </ul>
                    </div>
                  )}

                  {/* Assistant Explanation, Deterministic Fallback, or Failure Notice */}
                  <div
                    className={`${styles.messageBubble} ${
                      isUser ? styles.userBubble : styles.assistantBubble
                    }`}
                  >
                    {!isUser && messageItem.explanationNotice && (
                      <div className={styles.explanationNotice} role="note">
                        {messageItem.explanationNotice}
                      </div>
                    )}

                    {isUser ? (
                      messageItem.content
                    ) : (
                      <SafeFormattedText text={messageItem.content} />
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
