"use client";

/**
 * Primary chat UI component for Finance Copilot (Phase 1).
 *
 * Architectural notes:
 * - Conversation history is stored strictly in local React state (`useState`) —
 *   no browser storage, cookies, or database persistence is used in Phase 1.
 * - Network calls are delegated to `sendChatMessage` in `@/lib/api`.
 * - Assistant replies clearly display a `Mock Response` label whenever `is_mock`
 *   is true so placeholder output is never mistaken for financial advice.
 */

import React, { FormEvent, useEffect, useRef, useState } from "react";

import { sendChatMessage } from "@/lib/api";
import type { ConversationMessage } from "@/types/chat";
import styles from "./ChatInterface.module.css";

/** Default educational disclaimer displayed before and alongside backend responses. */
const DEFAULT_FINANCIAL_DISCLAIMER =
  "Finance Copilot provides general financial information for educational purposes only and does not constitute personalized financial, investment, tax, or legal advice.";

export default function ChatInterface(): React.JSX.Element {
  // Local-only React state holding the ordered list of user and assistant turns.
  const [conversationMessages, setConversationMessages] = useState<
    ConversationMessage[]
  >([]);

  // Controlled text value for the message input field.
  const [draftMessage, setDraftMessage] = useState<string>("");

  // Tracks whether a `POST /chat` request is currently in flight.
  const [isSendingMessage, setIsSendingMessage] = useState<boolean>(false);

  // Holds any human-readable network or validation error message.
  const [requestErrorMessage, setRequestErrorMessage] = useState<string | null>(
    null
  );

  // Updates dynamically if the backend provides an updated disclaimer string.
  const [activeDisclaimer, setActiveDisclaimer] = useState<string>(
    DEFAULT_FINANCIAL_DISCLAIMER
  );

  // Reference used to keep the newest message scrolled into view smoothly.
  const feedBottomAnchorRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    feedBottomAnchorRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [conversationMessages, isSendingMessage]);

  /**
   * Handle form submission: append the user's message locally, send it to the
   * FastAPI `/chat` endpoint, and render either the mock response or an error banner.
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

    // Construct and append the user's message immediately for responsive UX.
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

      // Append the clearly labeled mock response returned by the backend service.
      const incomingAssistantMessage: ConversationMessage = {
        id: `assistant-${Date.now()}`,
        senderRole: "assistant",
        content: backendResponse.reply,
        isMockResponse: backendResponse.is_mock,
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
      // Restore the user's text to the input box if sending failed so they don't lose work.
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

  return (
    <main className={styles.pageWrapper}>
      <section className={styles.chatCard} aria-label="Finance Copilot Chat">
        {/* Top Product Header */}
        <header className={styles.header}>
          <div className={styles.brandGroup}>
            <h1 className={styles.productTitle}>Finance Copilot</h1>
            <p className={styles.subtitle}>
              Educational personal finance, budgeting, savings &amp; planning assistant
            </p>
          </div>
          <span className={styles.phaseBadge}>Phase 1 · Mock Pipeline</span>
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
                Send a test question below (for example, &ldquo;How should I start
                a monthly budget?&rdquo;) to verify the frontend-to-backend
                pipeline. Responses in Phase 1 are clearly labeled mock replies.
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
                    {!isUser && messageItem.isMockResponse && (
                      <span className={styles.mockTag}>Mock Response</span>
                    )}
                  </div>
                  <div
                    className={`${styles.messageBubble} ${
                      isUser ? styles.userBubble : styles.assistantBubble
                    }`}
                  >
                    {messageItem.content}
                  </div>
                </div>
              );
            })
          )}

          {/* Explicit Loading State */}
          {isSendingMessage && (
            <div className={styles.loadingBubble} role="status">
              Waiting for Finance Copilot backend response…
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
