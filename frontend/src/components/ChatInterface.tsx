"use client";

/**
 * Primary chat UI component for Finance Copilot (Phase 2.3).
 *
 * Architectural notes:
 * - Conversation history stays strictly in local React state (`useState`) — no
 *   database or browser storage persistence is used in Phase 2.3.
 * - Clearly distinguishes live AI responses (`is_mock === false`) from offline
 *   mock replies (`is_mock === true`) and surfaces truncation warnings explicitly.
 * - Preserves the minimal Phase 1 layout while updating labels for experimental AI use.
 */

import React, { FormEvent, useEffect, useRef, useState } from "react";

import { fetchBackendHealth, sendChatMessage } from "@/lib/api";
import type { ConversationMessage, HealthResponsePayload } from "@/types/chat";
import styles from "./ChatInterface.module.css";

/** Default experimental educational disclaimer shown persistently in the footer. */
const DEFAULT_FINANCIAL_DISCLAIMER =
  "Finance Copilot is an experimental financial education assistant. Responses are for general educational purposes only, do not constitute personalized financial, investment, tax, or legal advice, and any numerical estimates or calculations are not independently verified.";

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
    };
  }, []);

  useEffect(() => {
    feedBottomAnchorRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [conversationMessages, isSendingMessage]);

  /** Compute concise header badge text and styling reflecting live AI vs. mock mode. */
  function getHeaderBadgeInfo(): { label: string; isLiveAi: boolean } {
    if (!backendHealth) {
      return { label: "Experimental AI · Educational", isLiveAi: true };
    }
    if (backendHealth.llm_connected) {
      return { label: "Experimental AI · Live", isLiveAi: true };
    }
    if (backendHealth.llm_provider === "mock") {
      return { label: "Offline Mock Mode", isLiveAi: false };
    }
    return { label: "AI Configuration Needed", isLiveAi: false };
  }

  /**
   * Handle form submission: append the user's message locally, invoke `POST /chat`,
   * and render the AI/mock reply (including any truncation notice) or an error banner.
   */
  async function handleSendMessage(
    formEvent: FormEvent<HTMLFormElement>
  ): Promise<void> {
    formEvent.preventDefault();

    const trimmedInput = draftMessage.trim();
    if (!trimmedInput || isSendingMessage) {
      return;
    }

    // Clear prior errors before starting a new request cycle.
    setRequestErrorMessage(null);

    // Append the user's message immediately for responsive UX.
    const outgoingUserMessage: ConversationMessage = {
      id: `user-${Date.now()}`,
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
      // Send the prompt to FastAPI's `POST /chat` endpoint.
      const backendResponse = await sendChatMessage(trimmedInput);

      // Append the assistant message with explicit AI vs. mock and truncation metadata.
      const incomingAssistantMessage: ConversationMessage = {
        id: `assistant-${Date.now()}`,
        senderRole: "assistant",
        content: backendResponse.reply,
        isMockResponse: backendResponse.is_mock,
        modelName: backendResponse.model,
        wasTruncated: Boolean(backendResponse.was_truncated),
        truncationNotice: backendResponse.truncation_notice,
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
      // Restore the user's draft text on failure so they can retry without retyping.
      setDraftMessage(trimmedInput);

      const readableError =
        caughtError instanceof Error
          ? caughtError.message
          : "An unexpected error occurred while contacting the backend.";
      setRequestErrorMessage(readableError);
    } finally {
      setIsSendingMessage(false);
    }
  }

  const headerBadge = getHeaderBadgeInfo();

  return (
    <main className={styles.pageWrapper}>
      <section className={styles.chatCard} aria-label="Finance Copilot Chat">
        {/* Top Product Header */}
        <header className={styles.header}>
          <div className={styles.brandGroup}>
            <h1 className={styles.productTitle}>Finance Copilot</h1>
            <p className={styles.subtitle}>
              Experimental financial education assistant · calculations are not
              independently verified
            </p>
          </div>
          <span
            className={`${styles.phaseBadge} ${
              headerBadge.isLiveAi ? styles.aiStatusBadge : styles.mockStatusBadge
            }`}
          >
            {headerBadge.label}
          </span>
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
                Ask an educational question about budgeting, savings, loans,
                investing, taxation concepts, or retirement planning. This is an
                experimental AI assistant—any numerical estimates are illustrative
                and not independently verified.
              </p>
            </div>
          ) : (
            conversationMessages.map((messageItem) => {
              const isUser = messageItem.senderRole === "user";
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
                    {!isUser && messageItem.isMockResponse === false && (
                      <span className={styles.aiTag}>AI Response</span>
                    )}
                    {!isUser && messageItem.wasTruncated && (
                      <span className={styles.truncatedTag}>Truncated</span>
                    )}
                  </div>
                  <div
                    className={`${styles.messageBubble} ${
                      isUser ? styles.userBubble : styles.assistantBubble
                    }`}
                  >
                    {messageItem.content}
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
              Generating educational response…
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
              placeholder="Ask a question about budgeting, savings, loans, or investing…"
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
