"use client";

/**
 * Unified authenticated Finance Copilot workspace (Phase 6.3).
 *
 * Responsibilities:
 * - Coordinates the unified Charcoal-Black & Champagne-Gold navigation sidebar,
 *   deterministic PostgreSQL-backed `DashboardView`, persistent `AI Chat`, and
 *   accessible `ProfileGoalsModal` (Profile, Goals, Account Settings).
 * - Preserves deterministic `CalculationCard` components, backend-validated
 *   `KnowledgeSources` citations (`**bold**`, `*italic*`, `[S#]`), safety notices,
 *   and explicit personalization disclosures across reloads and restarts.
 * - Keeps all private data in React state (zero `localStorage` usage), prevents stale
 *   or deleted conversation resurrection across concurrent requests, and clears all
 *   cached state + aborts in-flight requests on logout or account switch.
 */

import React, { FormEvent, useCallback, useEffect, useRef, useState } from "react";

import BrandMark from "@/components/BrandMark";
import CalculationCard from "@/components/CalculationCard";
import ConversationSidebar, {
  type WorkspacePrimaryView,
} from "@/components/ConversationSidebar";
import DashboardView from "@/components/DashboardView";
import KnowledgeSources from "@/components/KnowledgeSources";
import ProfileGoalsModal from "@/components/ProfileGoalsModal";
import SafeFormattedText from "@/components/SafeFormattedText";
import {
  AuthenticationRequiredError,
  createConversation,
  deleteConversation,
  deleteFinancialGoal,
  fetchBackendHealth,
  fetchConversationDetail,
  fetchConversations,
  fetchDashboardSummary,
  renameConversation,
  sendConversationMessage,
  updateFinancialProfile,
} from "@/lib/api";
import { shouldResetAccountChatState } from "@/lib/auth";
import { shouldCommitAsyncResponse } from "@/lib/conversation";
import {
  generateClientRequestId,
  mapChatResponseToAssistantMessage,
  mapPersistedMessagesToConversationMessages,
  sortConversationsByUpdated,
} from "@/lib/conversations";
import { formatCalculatorDisplayName } from "@/lib/formatting";
import type { AuthUser } from "@/types/auth";
import type { ConversationMessage, HealthResponsePayload } from "@/types/chat";
import type { ConversationSummaryPayload } from "@/types/conversations";
import type {
  DashboardGoalItemPayload,
  DashboardSummaryPayload,
} from "@/types/dashboard";
import type { FinancialGoalPayload, FinancialProfilePayload } from "@/types/profile";
import styles from "./ChatInterface.module.css";

interface ChatInterfaceProps {
  currentUser: AuthUser;
  onLogout: () => Promise<void>;
  onAccountDeleted?: () => void;
  onSessionExpired: () => void;
}

const DEFAULT_FINANCIAL_DISCLAIMER =
  "Finance Copilot is an experimental financial education assistant. Responses are for general educational purposes only, do not constitute personalized financial, investment, tax, or legal advice, and any numerical estimates or calculations are not independently verified.";

const STARTER_PROMPT_SUGGESTIONS: readonly string[] = [
  "Calculate EMI for $15,000 at 8% over 36 months",
  "How big should my emergency fund be?",
  "Explain diversification.",
];

const ChatMessageItem = React.memo(function ChatMessageItem({
  messageItem,
}: {
  messageItem: ConversationMessage;
}): React.JSX.Element {
  const isUser = messageItem.senderRole === "user";
  const calculations = messageItem.calculations ?? [];
  const failedToolCalls = messageItem.failedToolCalls ?? [];
  const knowledgeCitations = messageItem.knowledgeCitations ?? [];
  const retrievedEvidenceSources = messageItem.retrievedEvidenceSources ?? [];
  const recognizedCitationIds =
    (messageItem.citedSourceIds && messageItem.citedSourceIds.length > 0
      ? messageItem.citedSourceIds
      : messageItem.retrievedSourceIds) ?? [];

  const isDeterministicFallback =
    messageItem.explanationStatus === "deterministic_fallback";
  const isClarification =
    messageItem.explanationStatus === "clarification_required";
  const isUnsupported = messageItem.explanationStatus === "unsupported_request";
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
    knowledgeCitations.length > 0 || retrievedEvidenceSources.length > 0;

  return (
    <div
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
          <span className={styles.groundedTag}>Grounded AI Explanation</span>
        )}
        {isAiExplanation && <span className={styles.aiTag}>AI Explanation</span>}
        {!isUser && isCombinedTurn && (
          <span className={styles.combinedTag}>Combined Response</span>
        )}
        {!isUser && isDeterministicFallback && (
          <span className={styles.fallbackTag}>Deterministic Summary</span>
        )}
        {!isUser && isEvidenceOnlyFallback && (
          <span className={styles.fallbackTag}>Evidence-Only Fallback</span>
        )}
        {!isUser && isClarification && (
          <span className={styles.clarificationTag}>Clarification Needed</span>
        )}
        {!isUser && isUnsupported && (
          <span className={styles.unsupportedTag}>Unsupported Capability</span>
        )}
        {!isUser && isInsufficientEvidence && (
          <span className={styles.limitationTag}>Knowledge Limitation</span>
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
        {!isUser && messageItem.personalizationUsed && (
          <span className={styles.personalizedTag}>★ Personalized</span>
        )}
        {!isUser && messageItem.containsUnreviewedPreviewEvidence && (
          <span className={styles.previewTag}>Dev Preview · Unreviewed</span>
        )}
        {!isUser && messageItem.containsHistoricalEvidence && (
          <span className={styles.historicalTag}>Historical Reference</span>
        )}
        {!isUser && messageItem.wasTruncated && (
          <span className={styles.truncatedTag}>Truncated</span>
        )}
      </div>

      {!isUser && calculations.length > 0 && (
        <div className={styles.calculationCardsStack}>
          {calculations.map((calcItem) => (
            <CalculationCard key={calcItem.tool_call_id} calculation={calcItem} />
          ))}
        </div>
      )}

      {!isUser && failedToolCalls.length > 0 && (
        <div className={styles.toolFailureBox} role="note">
          <p className={styles.toolFailureTitle}>
            Calculator issue ({failedToolCalls.length})
          </p>
          <ul className={styles.toolFailureList}>
            {failedToolCalls.map((failedItem) => (
              <li key={failedItem.tool_call_id}>
                <strong>{formatCalculatorDisplayName(failedItem.tool_name)}:</strong>{" "}
                {failedItem.error?.message || "Calculation could not be completed."}
              </li>
            ))}
          </ul>
        </div>
      )}

      <div
        className={`${styles.messageBubble} ${
          isUser ? styles.userBubble : styles.assistantBubble
        }`}
      >
        {!isUser &&
          messageItem.personalizationUsed &&
          messageItem.personalizationNotice && (
            <div className={styles.personalizationBanner} role="note">
              <strong>Saved Profile Context Used:</strong>{" "}
              {messageItem.personalizationNotice}
            </div>
          )}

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
            <strong>Evidence-Only Fallback:</strong> AI synthesis was unavailable
            or failed citation validation. Showing verbatim backend-retrieved
            reference excerpts below.
          </div>
        )}

        {!isUser && messageItem.explanationNotice && (
          <div className={styles.explanationNotice} role="note">
            {messageItem.explanationNotice}
          </div>
        )}

        {isUser ? (
          messageItem.content
        ) : isCombinedTurn && messageItem.knowledgeExplanationText ? (
          <div className={styles.combinedSections}>
            {calculations.length === 0 && messageItem.calculationSummaryText && (
              <div className={styles.combinedSectionBox}>
                <p className={styles.combinedSectionLabel}>Calculation Subtask</p>
                <SafeFormattedText text={messageItem.calculationSummaryText} />
              </div>
            )}
            <div className={styles.combinedSectionBox}>
              <p className={styles.combinedSectionLabel}>Knowledge Explanation</p>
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
          citationValidationStatus={messageItem.citationValidationStatus ?? null}
          groundingVerificationStatus={
            messageItem.groundingVerificationStatus ?? null
          }
        />
      )}
    </div>
  );
});

export default function ChatInterface({
  currentUser,
  onLogout,
  onAccountDeleted,
  onSessionExpired,
}: ChatInterfaceProps): React.JSX.Element {
  // Primary workspace route state (`"chat"` keeps chat-first launch; `"dashboard"` shows Financial Dashboard).
  const [activeView, setActiveView] = useState<WorkspacePrimaryView>("chat");

  // Persisted conversation list & active thread state (strictly React memory, synced with PostgreSQL).
  const [conversations, setConversations] = useState<ConversationSummaryPayload[]>([]);
  const [activeConversationId, setActiveConversationId] = useState<string | null>(null);
  const [conversationMessages, setConversationMessages] = useState<ConversationMessage[]>([]);
  const [hasMoreMessages, setHasMoreMessages] = useState<boolean>(false);
  const [nextBeforeSequence, setNextBeforeSequence] = useState<number | null>(null);
  const [isLoadingConversations, setIsLoadingConversations] = useState<boolean>(true);
  const [isLoadingMessages, setIsLoadingMessages] = useState<boolean>(false);

  // Persisted dashboard, profile & goals state (strictly React memory).
  const [dashboardSummary, setDashboardSummary] =
    useState<DashboardSummaryPayload | null>(null);
  const [isLoadingDashboard, setIsLoadingDashboard] = useState<boolean>(true);
  const [dashboardErrorMessage, setDashboardErrorMessage] = useState<string | null>(null);
  const [profile, setProfile] = useState<FinancialProfilePayload | null>(null);
  const [goals, setGoals] = useState<FinancialGoalPayload[]>([]);
  const [isProfileModalOpen, setIsProfileModalOpen] = useState<boolean>(false);
  const [profileModalTab, setProfileModalTab] = useState<
    "profile" | "goals" | "account"
  >("profile");
  const [editingModalGoalId, setEditingModalGoalId] = useState<string | null>(null);
  const [isUpdatingOnboarding, setIsUpdatingOnboarding] = useState<boolean>(false);

  // Responsive sidebar drawer state & composer controls.
  const [isMobileSidebarOpen, setIsMobileSidebarOpen] = useState<boolean>(false);
  const [draftMessage, setDraftMessage] = useState<string>("");
  const [isSendingMessage, setIsSendingMessage] = useState<boolean>(false);
  const [isLoggingOut, setIsLoggingOut] = useState<boolean>(false);
  const [requestErrorMessage, setRequestErrorMessage] = useState<string | null>(null);
  const [activeDisclaimer, setActiveDisclaimer] = useState<string>(
    DEFAULT_FINANCIAL_DISCLAIMER
  );
  const [backendHealth, setBackendHealth] = useState<HealthResponsePayload | null>(null);

  // Concurrency guards preventing cross-conversation or cross-account leakage.
  const conversationSessionIdRef = useRef<number>(0);
  const previousUserIdRef = useRef<string | null>(currentUser.id);
  const deletedConversationIdsRef = useRef<Set<string>>(new Set());
  const messageSequenceRef = useRef<number>(0);
  const isSubmittingRef = useRef<boolean>(false);
  const activeAbortControllerRef = useRef<AbortController | null>(null);
  const workspaceAbortControllerRef = useRef<AbortController | null>(null);
  const composerInputRef = useRef<HTMLInputElement | null>(null);
  const feedBottomAnchorRef = useRef<HTMLDivElement | null>(null);

  const resetAllWorkspaceState = useCallback((): void => {
    conversationSessionIdRef.current += 1;
    deletedConversationIdsRef.current.clear();
    isSubmittingRef.current = false;
    activeAbortControllerRef.current?.abort();
    activeAbortControllerRef.current = null;
    workspaceAbortControllerRef.current?.abort();
    workspaceAbortControllerRef.current = null;

    setActiveView("chat");
    setConversations([]);
    setActiveConversationId(null);
    setConversationMessages([]);
    setHasMoreMessages(false);
    setNextBeforeSequence(null);
    setDashboardSummary(null);
    setDashboardErrorMessage(null);
    setIsLoadingDashboard(false);
    setProfile(null);
    setGoals([]);
    setIsProfileModalOpen(false);
    setEditingModalGoalId(null);
    setIsMobileSidebarOpen(false);
    setDraftMessage("");
    setRequestErrorMessage(null);
    setIsSendingMessage(false);
    setIsLoadingMessages(false);
  }, []);

  // Wipe and abort immediately whenever the authenticated account changes.
  useEffect(() => {
    if (shouldResetAccountChatState(previousUserIdRef.current, currentUser.id)) {
      resetAllWorkspaceState();
    }
    previousUserIdRef.current = currentUser.id;
  }, [currentUser.id, resetAllWorkspaceState]);

  const filterDeletedConversations = useCallback(
    (items: readonly ConversationSummaryPayload[]): ConversationSummaryPayload[] => {
      if (deletedConversationIdsRef.current.size === 0) {
        return [...items];
      }
      return items.filter((item) => !deletedConversationIdsRef.current.has(item.id));
    },
    []
  );

  const refreshDashboardSummary = useCallback(
    async (signal?: AbortSignal): Promise<void> => {
      setIsLoadingDashboard(true);
      setDashboardErrorMessage(null);
      try {
        const summary = await fetchDashboardSummary(signal);
        if (signal?.aborted) {
          return;
        }
        setDashboardSummary(summary);
        setProfile(summary.profile);
        setGoals(summary.goals);
      } catch (caughtError: unknown) {
        if (
          signal?.aborted ||
          (caughtError instanceof DOMException && caughtError.name === "AbortError")
        ) {
          return;
        }
        if (caughtError instanceof AuthenticationRequiredError) {
          resetAllWorkspaceState();
          onSessionExpired();
          return;
        }
        setDashboardErrorMessage(
          caughtError instanceof Error
            ? caughtError.message
            : "Unable to load your financial dashboard summary."
        );
      } finally {
        if (!signal?.aborted) {
          setIsLoadingDashboard(false);
        }
      }
    },
    [onSessionExpired, resetAllWorkspaceState]
  );

  // Initial load for signed-in user: health, full dashboard summary (profile + goals + recent chats), conversation list.
  useEffect(() => {
    let isMounted = true;
    const workspaceController = new AbortController();
    workspaceAbortControllerRef.current = workspaceController;
    setIsLoadingConversations(true);
    setIsLoadingDashboard(true);
    setDashboardErrorMessage(null);

    async function loadInitialWorkspace(): Promise<void> {
      try {
        const [healthData, convList, summaryData] = await Promise.all([
          fetchBackendHealth(),
          fetchConversations(workspaceController.signal),
          fetchDashboardSummary(workspaceController.signal),
        ]);
        if (!isMounted || workspaceController.signal.aborted) {
          return;
        }
        if (healthData) {
          setBackendHealth(healthData);
        }
        setConversations(sortConversationsByUpdated(filterDeletedConversations(convList)));
        setDashboardSummary(summaryData);
        setProfile(summaryData.profile);
        setGoals(summaryData.goals);
      } catch (caughtError: unknown) {
        if (
          !isMounted ||
          workspaceController.signal.aborted ||
          (caughtError instanceof DOMException && caughtError.name === "AbortError")
        ) {
          return;
        }
        if (caughtError instanceof AuthenticationRequiredError) {
          resetAllWorkspaceState();
          onSessionExpired();
          return;
        }
        const message =
          caughtError instanceof Error
            ? caughtError.message
            : "Unable to load your saved conversations and financial dashboard.";
        setRequestErrorMessage(message);
        setDashboardErrorMessage(message);
      } finally {
        if (isMounted && !workspaceController.signal.aborted) {
          setIsLoadingConversations(false);
          setIsLoadingDashboard(false);
        }
      }
    }

    void loadInitialWorkspace();
    return () => {
      isMounted = false;
      workspaceController.abort();
      activeAbortControllerRef.current?.abort();
    };
  }, [currentUser.id, filterDeletedConversations, onSessionExpired, resetAllWorkspaceState]);

  useEffect(() => {
    if (activeView === "chat" && !isLoadingMessages) {
      feedBottomAnchorRef.current?.scrollIntoView({ behavior: "smooth" });
    }
  }, [activeView, conversationMessages, isSendingMessage, isLoadingMessages]);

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

  /** Start a blank draft conversation cleanly and focus AI Chat. */
  function handleNewChat(): void {
    conversationSessionIdRef.current += 1;
    isSubmittingRef.current = false;
    activeAbortControllerRef.current?.abort();
    activeAbortControllerRef.current = null;

    setActiveView("chat");
    setActiveConversationId(null);
    setConversationMessages([]);
    setHasMoreMessages(false);
    setNextBeforeSequence(null);
    setDraftMessage("");
    setRequestErrorMessage(null);
    setIsSendingMessage(false);
    setIsLoadingMessages(false);
  }

  /** Open an existing PostgreSQL-persisted conversation in AI Chat and restore rich cards. */
  async function handleSelectConversation(conversationId: string): Promise<void> {
    if (deletedConversationIdsRef.current.has(conversationId)) {
      return;
    }
    setActiveView("chat");
    if (conversationId === activeConversationId && conversationMessages.length > 0) {
      return;
    }
    conversationSessionIdRef.current += 1;
    isSubmittingRef.current = false;
    activeAbortControllerRef.current?.abort();

    const loadSessionId = conversationSessionIdRef.current;
    const loadController = new AbortController();
    activeAbortControllerRef.current = loadController;

    setActiveConversationId(conversationId);
    setConversationMessages([]);
    setHasMoreMessages(false);
    setNextBeforeSequence(null);
    setRequestErrorMessage(null);
    setIsSendingMessage(false);
    setIsLoadingMessages(true);

    try {
      const detail = await fetchConversationDetail(
        conversationId,
        loadController.signal
      );
      if (
        !shouldCommitAsyncResponse(loadSessionId, conversationSessionIdRef.current) ||
        deletedConversationIdsRef.current.has(conversationId)
      ) {
        return;
      }
      setConversationMessages(
        mapPersistedMessagesToConversationMessages(detail.messages)
      );
      setHasMoreMessages(detail.has_more);
      setNextBeforeSequence(detail.next_before_sequence);
    } catch (caughtError: unknown) {
      if (
        !shouldCommitAsyncResponse(loadSessionId, conversationSessionIdRef.current) ||
        (caughtError instanceof DOMException && caughtError.name === "AbortError")
      ) {
        return;
      }
      if (caughtError instanceof AuthenticationRequiredError) {
        resetAllWorkspaceState();
        onSessionExpired();
        return;
      }
      setRequestErrorMessage(
        caughtError instanceof Error
          ? caughtError.message
          : "Unable to load selected conversation."
      );
    } finally {
      if (activeAbortControllerRef.current === loadController) {
        activeAbortControllerRef.current = null;
      }
      if (shouldCommitAsyncResponse(loadSessionId, conversationSessionIdRef.current)) {
        setIsLoadingMessages(false);
      }
    }
  }

  /** Load older messages using bounded sequence pagination. */
  async function handleLoadEarlierMessages(): Promise<void> {
    if (!activeConversationId || nextBeforeSequence === null || isLoadingMessages) {
      return;
    }
    const targetConvId = activeConversationId;
    const loadSessionId = conversationSessionIdRef.current;
    const controller = new AbortController();
    activeAbortControllerRef.current = controller;
    setIsLoadingMessages(true);
    try {
      const detail = await fetchConversationDetail(
        targetConvId,
        controller.signal,
        50,
        nextBeforeSequence
      );
      if (!shouldCommitAsyncResponse(loadSessionId, conversationSessionIdRef.current)) {
        return;
      }
      const olderMessages = mapPersistedMessagesToConversationMessages(detail.messages);
      setConversationMessages((prev) => [...olderMessages, ...prev]);
      setHasMoreMessages(detail.has_more);
      setNextBeforeSequence(detail.next_before_sequence);
    } catch (caughtError: unknown) {
      if (caughtError instanceof AuthenticationRequiredError) {
        resetAllWorkspaceState();
        onSessionExpired();
        return;
      }
      if (!(caughtError instanceof DOMException && caughtError.name === "AbortError")) {
        setRequestErrorMessage(
          caughtError instanceof Error
            ? caughtError.message
            : "Could not load earlier messages."
        );
      }
    } finally {
      if (activeAbortControllerRef.current === controller) {
        activeAbortControllerRef.current = null;
      }
      if (shouldCommitAsyncResponse(loadSessionId, conversationSessionIdRef.current)) {
        setIsLoadingMessages(false);
      }
    }
  }

  async function handleRenameConversation(
    conversationId: string,
    newTitle: string
  ): Promise<void> {
    try {
      const updated = await renameConversation(conversationId, newTitle);
      setConversations((prev) =>
        sortConversationsByUpdated(
          prev.map((item) => (item.id === updated.id ? updated : item))
        )
      );
      void refreshDashboardSummary(workspaceAbortControllerRef.current?.signal);
    } catch (caughtError: unknown) {
      if (caughtError instanceof AuthenticationRequiredError) {
        resetAllWorkspaceState();
        onSessionExpired();
        return;
      }
      throw caughtError;
    }
  }

  async function handleDeleteConversation(conversationId: string): Promise<void> {
    try {
      deletedConversationIdsRef.current.add(conversationId);
      if (activeConversationId === conversationId) {
        conversationSessionIdRef.current += 1;
        isSubmittingRef.current = false;
        activeAbortControllerRef.current?.abort();
        activeAbortControllerRef.current = null;
        setActiveConversationId(null);
        setConversationMessages([]);
        setHasMoreMessages(false);
        setNextBeforeSequence(null);
        setRequestErrorMessage(null);
        setIsSendingMessage(false);
        setIsLoadingMessages(false);
      }
      await deleteConversation(conversationId);
      setConversations((prev) => prev.filter((item) => item.id !== conversationId));
      void refreshDashboardSummary(workspaceAbortControllerRef.current?.signal);
    } catch (caughtError: unknown) {
      deletedConversationIdsRef.current.delete(conversationId);
      if (caughtError instanceof AuthenticationRequiredError) {
        resetAllWorkspaceState();
        onSessionExpired();
        return;
      }
      throw caughtError;
    }
  }

  async function handleDeleteDashboardGoal(
    goal: DashboardGoalItemPayload
  ): Promise<void> {
    try {
      await deleteFinancialGoal(goal.id);
      setGoals((prev) => prev.filter((item) => item.id !== goal.id));
      await refreshDashboardSummary(workspaceAbortControllerRef.current?.signal);
    } catch (caughtError: unknown) {
      if (caughtError instanceof AuthenticationRequiredError) {
        resetAllWorkspaceState();
        onSessionExpired();
        return;
      }
      throw caughtError;
    }
  }

  async function handleSkipOnboarding(): Promise<void> {
    if (isUpdatingOnboarding) {
      return;
    }
    setIsUpdatingOnboarding(true);
    try {
      const updated = await updateFinancialProfile({ onboarding_status: "skipped" });
      setProfile(updated);
      void refreshDashboardSummary(workspaceAbortControllerRef.current?.signal);
    } catch (caughtError: unknown) {
      if (caughtError instanceof AuthenticationRequiredError) {
        resetAllWorkspaceState();
        onSessionExpired();
        return;
      }
      setRequestErrorMessage(
        caughtError instanceof Error
          ? caughtError.message
          : "Could not update onboarding status."
      );
    } finally {
      setIsUpdatingOnboarding(false);
    }
  }

  async function handleSignOutClick(): Promise<void> {
    if (isLoggingOut) {
      return;
    }
    setIsLoggingOut(true);
    resetAllWorkspaceState();
    try {
      await onLogout();
    } finally {
      setIsLoggingOut(false);
    }
  }

  function handleOpenModalTab(
    tab: "profile" | "goals" | "account",
    goalId: string | null = null
  ): void {
    setProfileModalTab(tab);
    setEditingModalGoalId(goalId);
    setIsProfileModalOpen(true);
  }

  function handleSwitchView(nextView: WorkspacePrimaryView): void {
    if (nextView === activeView) {
      return;
    }
    if (isSendingMessage || isLoadingMessages) {
      conversationSessionIdRef.current += 1;
      isSubmittingRef.current = false;
      activeAbortControllerRef.current?.abort();
      activeAbortControllerRef.current = null;
      setIsSendingMessage(false);
      setIsLoadingMessages(false);
    }
    setActiveView(nextView);
    if (nextView === "dashboard") {
      void refreshDashboardSummary(workspaceAbortControllerRef.current?.signal);
    }
  }

  async function handleSendMessage(
    formEvent: FormEvent<HTMLFormElement>
  ): Promise<void> {
    formEvent.preventDefault();

    const trimmedInput = draftMessage.trim();
    if (!trimmedInput || isSendingMessage || isSubmittingRef.current) {
      return;
    }
    isSubmittingRef.current = true;

    setRequestErrorMessage(null);
    const requestSessionId = conversationSessionIdRef.current;
    const requestAbortController = new AbortController();
    activeAbortControllerRef.current = requestAbortController;
    const clientRequestId = generateClientRequestId();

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
      let targetConversationId = activeConversationId;
      if (targetConversationId === null) {
        const createdThread = await createConversation(
          undefined,
          requestAbortController.signal
        );
        if (!shouldCommitAsyncResponse(requestSessionId, conversationSessionIdRef.current)) {
          return;
        }
        targetConversationId = createdThread.id;
        setActiveConversationId(createdThread.id);
        setConversations((prev) =>
          sortConversationsByUpdated(filterDeletedConversations([createdThread, ...prev]))
        );
      }

      if (deletedConversationIdsRef.current.has(targetConversationId)) {
        return;
      }

      const backendResponse = await sendConversationMessage(
        targetConversationId,
        trimmedInput,
        clientRequestId,
        requestAbortController.signal
      );

      if (
        !shouldCommitAsyncResponse(requestSessionId, conversationSessionIdRef.current) ||
        deletedConversationIdsRef.current.has(targetConversationId)
      ) {
        return;
      }

      messageSequenceRef.current += 1;
      const incomingAssistantMessage = mapChatResponseToAssistantMessage(
        backendResponse,
        `assistant-${requestSessionId}-${messageSequenceRef.current}`
      );

      setConversationMessages((previousMessages) => [
        ...previousMessages,
        incomingAssistantMessage,
      ]);

      if (backendResponse.disclaimer) {
        setActiveDisclaimer(backendResponse.disclaimer);
      }

      // Sync sidebar summary (auto-title & count) and dashboard recent threads silently.
      fetchConversations(workspaceAbortControllerRef.current?.signal)
        .then((refreshed) => {
          if (shouldCommitAsyncResponse(requestSessionId, conversationSessionIdRef.current)) {
            setConversations(sortConversationsByUpdated(filterDeletedConversations(refreshed)));
          }
        })
        .catch(() => {
          // Ignore secondary sidebar sync errors; message turn is already persisted.
        });
      void refreshDashboardSummary(workspaceAbortControllerRef.current?.signal);
    } catch (caughtError: unknown) {
      if (
        !shouldCommitAsyncResponse(requestSessionId, conversationSessionIdRef.current) ||
        (caughtError instanceof DOMException && caughtError.name === "AbortError")
      ) {
        return;
      }

      if (caughtError instanceof AuthenticationRequiredError) {
        resetAllWorkspaceState();
        onSessionExpired();
        return;
      }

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
      if (shouldCommitAsyncResponse(requestSessionId, conversationSessionIdRef.current)) {
        isSubmittingRef.current = false;
        setIsSendingMessage(false);
      }
    }
  }

  const headerBadge = getHeaderBadgeInfo();
  const canResetChat =
    activeConversationId !== null ||
    conversationMessages.length > 0 ||
    draftMessage.length > 0 ||
    requestErrorMessage !== null ||
    isSendingMessage;

  const showChatOnboardingBanner =
    activeView === "chat" &&
    !isLoadingConversations &&
    profile !== null &&
    profile.onboarding_status === "not_started" &&
    !isProfileModalOpen;

  return (
    <main className={styles.workspaceWrapper}>
      <ConversationSidebar
        currentUser={currentUser}
        activeView={activeView}
        conversations={conversations}
        activeConversationId={activeConversationId}
        isLoading={isLoadingConversations}
        isBusy={isSendingMessage || isLoggingOut}
        isLoggingOut={isLoggingOut}
        isMobileOpen={isMobileSidebarOpen}
        isPersonalizationEnabled={Boolean(profile?.personalization_enabled)}
        onCloseMobile={() => setIsMobileSidebarOpen(false)}
        onSelectView={handleSwitchView}
        onOpenProfileTab={(tab) => handleOpenModalTab(tab, null)}
        onNewConversation={handleNewChat}
        onSelectConversation={(id) => void handleSelectConversation(id)}
        onRenameConversation={handleRenameConversation}
        onDeleteConversation={handleDeleteConversation}
        onLogout={() => void handleSignOutClick()}
      />

      {activeView === "dashboard" ? (
        <DashboardView
          dashboard={dashboardSummary}
          isLoading={isLoadingDashboard}
          errorMessage={dashboardErrorMessage}
          isUpdatingOnboarding={isUpdatingOnboarding}
          onRetryLoad={() =>
            void refreshDashboardSummary(workspaceAbortControllerRef.current?.signal)
          }
          onOpenProfile={() => handleOpenModalTab("profile", null)}
          onAddGoal={() => handleOpenModalTab("goals", null)}
          onEditGoal={(goalId) => handleOpenModalTab("goals", goalId)}
          onDeleteGoal={handleDeleteDashboardGoal}
          onSkipOnboarding={() => void handleSkipOnboarding()}
          onOpenChat={() => handleSwitchView("chat")}
          onNewConversation={handleNewChat}
          onSelectConversation={(id) => void handleSelectConversation(id)}
          onOpenMobileMenu={() => setIsMobileSidebarOpen(true)}
        />
      ) : (
        <section className={styles.chatCard} aria-label="Finance Copilot Chat">
          <header className={styles.header}>
            <div className={styles.headerTopRow}>
              <div className={styles.brandGroup}>
                <div className={styles.brandTitleRow}>
                  <button
                    type="button"
                    className={styles.mobileHistoryButton}
                    onClick={() => setIsMobileSidebarOpen(true)}
                    aria-label="Open navigation and saved conversation history"
                  >
                    Menu ({conversations.length})
                  </button>
                  <BrandMark size={24} />
                  <h1 className={styles.productTitle}>Finance Copilot</h1>
                </div>
                <p className={styles.subtitle}>
                  Experimental financial education assistant · deterministic
                  calculators, citations &amp; optional saved personalization
                </p>
              </div>
              <div className={styles.headerActions}>
                <button
                  type="button"
                  className={styles.dashboardQuickBtn}
                  onClick={() => handleSwitchView("dashboard")}
                >
                  Dashboard
                </button>
                <button
                  type="button"
                  className={`${styles.profileButton} ${
                    profile?.personalization_enabled ? styles.profileButtonActive : ""
                  }`}
                  onClick={() => handleOpenModalTab("profile", null)}
                >
                  {profile?.personalization_enabled
                    ? "★ Profile · Personalized"
                    : "Profile & Goals"}
                </button>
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
              </div>
            </div>
          </header>

          {showChatOnboardingBanner && (
            <div
              className={styles.onboardingBanner}
              role="region"
              aria-label="Optional financial onboarding"
            >
              <div className={styles.onboardingText}>
                <strong>Optional Financial Setup:</strong> Save your preferred
                currency, expenses, or goals to personalize calculations (or skip and
                ask questions right away).
              </div>
              <div className={styles.onboardingActions}>
                <button
                  type="button"
                  className={styles.onboardingPrimaryBtn}
                  onClick={() => handleOpenModalTab("profile", null)}
                >
                  Set Up Profile &amp; Goals
                </button>
                <button
                  type="button"
                  className={styles.onboardingSkipBtn}
                  onClick={() => void handleSkipOnboarding()}
                  disabled={isUpdatingOnboarding}
                >
                  {isUpdatingOnboarding ? "Skipping…" : "Skip for Now"}
                </button>
              </div>
            </div>
          )}

          <div
            className={styles.messageFeed}
            role="log"
            aria-live="polite"
            aria-busy={isSendingMessage || isLoadingMessages}
          >
            {hasMoreMessages && !isLoadingMessages && (
              <div className={styles.loadEarlierRow}>
                <button
                  type="button"
                  className={styles.loadEarlierButton}
                  onClick={() => void handleLoadEarlierMessages()}
                >
                  Load earlier messages
                </button>
              </div>
            )}

            {isLoadingMessages && conversationMessages.length === 0 ? (
              <div className={styles.loadingBubble} role="status">
                Loading saved conversation history…
              </div>
            ) : conversationMessages.length === 0 ? (
              <div className={styles.emptyState}>
                <p className={styles.emptyStateTitle}>Welcome to Finance Copilot</p>
                <p className={styles.emptyStateDescription}>
                  Ask an educational question or calculate compound interest, recurring
                  investments (SIP), loan EMI, emergency fund targets, or savings
                  goals. Saved conversations and optional profile settings stay private
                  to your account.
                </p>
                <div className={styles.starterChipsRow}>
                  {STARTER_PROMPT_SUGGESTIONS.map((suggestion) => (
                    <button
                      key={suggestion}
                      type="button"
                      className={styles.starterChip}
                      onClick={() => {
                        setDraftMessage(suggestion);
                        composerInputRef.current?.focus();
                      }}
                    >
                      {suggestion}
                    </button>
                  ))}
                </div>
              </div>
            ) : (
              conversationMessages.map((messageItem) => (
                <ChatMessageItem key={messageItem.id} messageItem={messageItem} />
              ))
            )}

            {isSendingMessage && (
              <div className={styles.loadingBubble} role="status">
                Computing &amp; saving educational response…
              </div>
            )}

            <div ref={feedBottomAnchorRef} />
          </div>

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

          <footer className={styles.composerSection}>
            <form
              className={styles.inputForm}
              onSubmit={(e) => void handleSendMessage(e)}
            >
              <input
                ref={composerInputRef}
                type="text"
                name="message"
                aria-label="Ask a financial question"
                className={styles.messageInput}
                placeholder="Ask a financial question or follow up on your conversation…"
                value={draftMessage}
                onChange={(changeEvent) => setDraftMessage(changeEvent.target.value)}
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
      )}

      <ProfileGoalsModal
        isOpen={isProfileModalOpen}
        initialTab={profileModalTab}
        initialGoalId={editingModalGoalId}
        currentUser={currentUser}
        conversationCount={
          dashboardSummary?.total_conversation_count ?? conversations.length
        }
        profile={profile}
        goals={goals}
        onClose={() => {
          setIsProfileModalOpen(false);
          setEditingModalGoalId(null);
        }}
        onProfileUpdated={(updated) => {
          setProfile(updated);
          void refreshDashboardSummary(workspaceAbortControllerRef.current?.signal);
        }}
        onGoalsUpdated={(updatedGoals) => {
          setGoals(updatedGoals);
          void refreshDashboardSummary(workspaceAbortControllerRef.current?.signal);
        }}
        onLogout={() => void handleSignOutClick()}
        onAccountDeleted={() => {
          resetAllWorkspaceState();
          if (onAccountDeleted) {
            onAccountDeleted();
          } else {
            onSessionExpired();
          }
        }}
        onSessionExpired={() => {
          resetAllWorkspaceState();
          onSessionExpired();
        }}
      />
    </main>
  );
}
