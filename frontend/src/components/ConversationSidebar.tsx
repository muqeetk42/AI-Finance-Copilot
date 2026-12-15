"use client";

/**
 * Unified authenticated application sidebar & mobile drawer (Phase 6.3).
 *
 * Provides consistent navigation between Dashboard Overview, AI Chat, Financial Goals,
 * Financial Profile, Account Settings, persisted Conversation History (open, create,
 * rename, delete with confirmation), and account Log out.
 */

import React, { useEffect, useRef, useState } from "react";

import BrandMark from "@/components/BrandMark";
import type { AuthUser } from "@/types/auth";
import type { ConversationSummaryPayload } from "@/types/conversations";
import styles from "./ConversationSidebar.module.css";

export type WorkspacePrimaryView = "dashboard" | "chat";

interface ConversationSidebarProps {
  currentUser: AuthUser;
  activeView: WorkspacePrimaryView;
  conversations: readonly ConversationSummaryPayload[];
  activeConversationId: string | null;
  isLoading: boolean;
  isBusy: boolean;
  isLoggingOut: boolean;
  isMobileOpen: boolean;
  isPersonalizationEnabled: boolean;
  onCloseMobile: () => void;
  onSelectView: (view: WorkspacePrimaryView) => void;
  onOpenProfileTab: (tab: "profile" | "goals" | "account") => void;
  onNewConversation: () => void;
  onSelectConversation: (conversationId: string) => void;
  onRenameConversation: (conversationId: string, newTitle: string) => Promise<void>;
  onDeleteConversation: (conversationId: string) => Promise<void>;
  onLogout: () => void;
}

function formatConversationDate(isoDate: string): string {
  const parsed = new Date(isoDate);
  if (Number.isNaN(parsed.getTime())) {
    return "";
  }
  return parsed.toLocaleDateString(undefined, {
    month: "short",
    day: "numeric",
  });
}

export default function ConversationSidebar({
  currentUser,
  activeView,
  conversations,
  activeConversationId,
  isLoading,
  isBusy,
  isLoggingOut,
  isMobileOpen,
  isPersonalizationEnabled,
  onCloseMobile,
  onSelectView,
  onOpenProfileTab,
  onNewConversation,
  onSelectConversation,
  onRenameConversation,
  onDeleteConversation,
  onLogout,
}: ConversationSidebarProps): React.JSX.Element {
  const [renamingId, setRenamingId] = useState<string | null>(null);
  const [renameDraft, setRenameDraft] = useState<string>("");
  const [confirmDeleteId, setConfirmDeleteId] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [pendingActionId, setPendingActionId] = useState<string | null>(null);
  const mobileCloseBtnRef = useRef<HTMLButtonElement | null>(null);

  useEffect(() => {
    if (!isMobileOpen) {
      return;
    }
    mobileCloseBtnRef.current?.focus();
    const onKeyDown = (event: KeyboardEvent): void => {
      if (event.key === "Escape") {
        onCloseMobile();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [isMobileOpen, onCloseMobile]);

  async function submitRename(conversationId: string): Promise<void> {
    const cleaned = renameDraft.trim();
    if (!cleaned) {
      setActionError("Conversation title cannot be empty.");
      return;
    }
    setActionError(null);
    setPendingActionId(conversationId);
    try {
      await onRenameConversation(conversationId, cleaned);
      setRenamingId(null);
      setRenameDraft("");
    } catch (caught: unknown) {
      setActionError(
        caught instanceof Error ? caught.message : "Could not rename conversation."
      );
    } finally {
      setPendingActionId(null);
    }
  }

  async function submitDelete(conversationId: string): Promise<void> {
    setActionError(null);
    setPendingActionId(conversationId);
    try {
      await onDeleteConversation(conversationId);
      setConfirmDeleteId(null);
    } catch (caught: unknown) {
      setActionError(
        caught instanceof Error ? caught.message : "Could not delete conversation."
      );
    } finally {
      setPendingActionId(null);
    }
  }

  return (
    <>
      {isMobileOpen && (
        <div
          className={styles.mobileBackdrop}
          onClick={onCloseMobile}
          aria-hidden="true"
        />
      )}

      <aside
        aria-label="Application Navigation and Conversations"
        className={`${styles.sidebar} ${
          isMobileOpen ? styles.sidebarMobileOpen : ""
        }`}
      >
        <div className={styles.brandHeader}>
          <div className={styles.brandIdentity}>
            <BrandMark size={28} />
            <div className={styles.brandTextWrap}>
              <span className={styles.brandName}>Finance Copilot</span>
              <span className={styles.brandEdition}>V1.0 Educational</span>
            </div>
          </div>
          <button
            ref={mobileCloseBtnRef}
            type="button"
            className={styles.mobileCloseButton}
            onClick={onCloseMobile}
            aria-label="Close navigation menu"
          >
            Close
          </button>
        </div>

        <nav className={styles.primaryNav} aria-label="Workspace Sections">
          <button
            type="button"
            className={`${styles.navButton} ${
              activeView === "dashboard" ? styles.navButtonActive : ""
            }`}
            aria-current={activeView === "dashboard" ? "page" : undefined}
            onClick={() => {
              onSelectView("dashboard");
              onCloseMobile();
            }}
          >
            <span className={styles.navIcon} aria-hidden="true">
              ◈
            </span>
            <span>Dashboard</span>
          </button>

          <button
            type="button"
            className={`${styles.navButton} ${
              activeView === "chat" ? styles.navButtonActive : ""
            }`}
            aria-current={activeView === "chat" ? "page" : undefined}
            onClick={() => {
              onSelectView("chat");
              onCloseMobile();
            }}
          >
            <span className={styles.navIcon} aria-hidden="true">
              ◆
            </span>
            <span>AI Chat</span>
          </button>

          <button
            type="button"
            className={styles.navButton}
            onClick={() => {
              onOpenProfileTab("goals");
              onCloseMobile();
            }}
          >
            <span className={styles.navIcon} aria-hidden="true">
              ◎
            </span>
            <span>Financial Goals</span>
          </button>

          <button
            type="button"
            className={styles.navButton}
            onClick={() => {
              onOpenProfileTab("profile");
              onCloseMobile();
            }}
          >
            <span className={styles.navIcon} aria-hidden="true">
              ▤
            </span>
            <span>Financial Profile</span>
            {isPersonalizationEnabled && (
              <span className={styles.navPill}>Personalized</span>
            )}
          </button>

          <button
            type="button"
            className={styles.navButton}
            onClick={() => {
              onOpenProfileTab("account");
              onCloseMobile();
            }}
          >
            <span className={styles.navIcon} aria-hidden="true">
              ⚙
            </span>
            <span>Account Settings</span>
          </button>
        </nav>

        <div className={styles.sidebarHeader}>
          <h2 className={styles.sidebarTitle}>Conversation History</h2>
          <button
            type="button"
            className={styles.newThreadButton}
            onClick={() => {
              onNewConversation();
              onCloseMobile();
            }}
            disabled={isBusy}
          >
            + New Chat
          </button>
        </div>

        {actionError && (
          <div className={styles.sidebarError} role="alert">
            <span>{actionError}</span>
            <button
              type="button"
              className={styles.inlineDismiss}
              aria-label="Dismiss conversation error"
              onClick={() => setActionError(null)}
            >
              ×
            </button>
          </div>
        )}

        <div className={styles.threadList}>
          {isLoading ? (
            <p className={styles.sidebarStatus} role="status">
              Loading saved chats…
            </p>
          ) : conversations.length === 0 ? (
            <p className={styles.sidebarEmpty}>
              No saved conversations yet. Start a message in AI Chat to save your first
              thread.
            </p>
          ) : (
            <ul className={styles.listReset}>
              {conversations.map((conv) => {
                const isActive =
                  activeView === "chat" && conv.id === activeConversationId;
                const isRenaming = renamingId === conv.id;
                const isDeletingConfirm = confirmDeleteId === conv.id;
                const isItemBusy = pendingActionId === conv.id;

                return (
                  <li
                    key={conv.id}
                    className={`${styles.threadItem} ${
                      isActive ? styles.threadItemActive : ""
                    }`}
                  >
                    {isRenaming ? (
                      <form
                        className={styles.renameForm}
                        onSubmit={(e) => {
                          e.preventDefault();
                          void submitRename(conv.id);
                        }}
                      >
                        <input
                          type="text"
                          aria-label="Conversation title"
                          className={styles.renameInput}
                          value={renameDraft}
                          onChange={(e) => setRenameDraft(e.target.value)}
                          maxLength={160}
                          autoFocus
                          disabled={isItemBusy}
                        />
                        <div className={styles.inlineActions}>
                          <button
                            type="submit"
                            className={styles.saveMiniButton}
                            disabled={isItemBusy || !renameDraft.trim()}
                          >
                            Save
                          </button>
                          <button
                            type="button"
                            className={styles.cancelMiniButton}
                            onClick={() => {
                              setRenamingId(null);
                              setRenameDraft("");
                              setActionError(null);
                            }}
                            disabled={isItemBusy}
                          >
                            Cancel
                          </button>
                        </div>
                      </form>
                    ) : isDeletingConfirm ? (
                      <div className={styles.deleteConfirmBox}>
                        <span className={styles.deletePrompt}>
                          Delete &ldquo;{conv.title}&rdquo;?
                        </span>
                        <div className={styles.inlineActions}>
                          <button
                            type="button"
                            className={styles.dangerMiniButton}
                            onClick={() => void submitDelete(conv.id)}
                            disabled={isItemBusy}
                          >
                            {isItemBusy ? "Deleting…" : "Confirm"}
                          </button>
                          <button
                            type="button"
                            className={styles.cancelMiniButton}
                            onClick={() => setConfirmDeleteId(null)}
                            disabled={isItemBusy}
                          >
                            Cancel
                          </button>
                        </div>
                      </div>
                    ) : (
                      <>
                        <button
                          type="button"
                          className={styles.threadSelectButton}
                          onClick={() => {
                            onSelectConversation(conv.id);
                            onCloseMobile();
                          }}
                          aria-current={isActive ? "true" : undefined}
                        >
                          <span className={styles.threadTitle}>{conv.title}</span>
                          <span className={styles.threadMeta}>
                            {conv.message_count === 1
                              ? "1 msg"
                              : `${conv.message_count} msgs`}{" "}
                            · {formatConversationDate(conv.updated_at)}
                          </span>
                        </button>
                        <div className={styles.threadRowControls}>
                          <button
                            type="button"
                            className={styles.iconActionButton}
                            onClick={() => {
                              setConfirmDeleteId(null);
                              setRenamingId(conv.id);
                              setRenameDraft(conv.title);
                            }}
                            disabled={isBusy}
                            aria-label={`Rename conversation ${conv.title}`}
                          >
                            Rename
                          </button>
                          <button
                            type="button"
                            className={styles.iconActionButton}
                            onClick={() => {
                              setRenamingId(null);
                              setConfirmDeleteId(conv.id);
                            }}
                            disabled={isBusy}
                            aria-label={`Delete conversation ${conv.title}`}
                          >
                            Delete
                          </button>
                        </div>
                      </>
                    )}
                  </li>
                );
              })}
            </ul>
          )}
        </div>

        <footer className={styles.accountFooter}>
          <div className={styles.accountUserMeta}>
            <span className={styles.accountName} title={currentUser.email}>
              {currentUser.display_name}
            </span>
            <span className={styles.accountEmail}>{currentUser.email}</span>
          </div>
          <button
            type="button"
            className={styles.sidebarLogoutButton}
            onClick={onLogout}
            disabled={isLoggingOut}
          >
            {isLoggingOut ? "Signing out…" : "Log out"}
          </button>
        </footer>
      </aside>
    </>
  );
}
