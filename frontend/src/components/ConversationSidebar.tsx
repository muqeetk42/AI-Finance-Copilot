"use client";

/**
 * Responsive persistent conversation sidebar (desktop dock + mobile slide-over drawer).
 * Supports listing, opening, creating, renaming, and deleting user-owned conversations.
 */

import React, { useEffect, useState } from "react";

import type { ConversationSummaryPayload } from "@/types/conversations";
import styles from "./ConversationSidebar.module.css";

interface ConversationSidebarProps {
  conversations: readonly ConversationSummaryPayload[];
  activeConversationId: string | null;
  isLoading: boolean;
  isBusy: boolean;
  isMobileOpen: boolean;
  onCloseMobile: () => void;
  onNewConversation: () => void;
  onSelectConversation: (conversationId: string) => void;
  onRenameConversation: (conversationId: string, newTitle: string) => Promise<void>;
  onDeleteConversation: (conversationId: string) => Promise<void>;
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
  conversations,
  activeConversationId,
  isLoading,
  isBusy,
  isMobileOpen,
  onCloseMobile,
  onNewConversation,
  onSelectConversation,
  onRenameConversation,
  onDeleteConversation,
}: ConversationSidebarProps): React.JSX.Element {
  const [renamingId, setRenamingId] = useState<string | null>(null);
  const [renameDraft, setRenameDraft] = useState<string>("");
  const [confirmDeleteId, setConfirmDeleteId] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [pendingActionId, setPendingActionId] = useState<string | null>(null);

  useEffect(() => {
    if (!isMobileOpen) {
      return;
    }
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
        aria-label="Saved Conversations"
        className={`${styles.sidebar} ${
          isMobileOpen ? styles.sidebarMobileOpen : ""
        }`}
      >
        <div className={styles.sidebarHeader}>
          <h2 className={styles.sidebarTitle}>Conversations</h2>
          <div className={styles.sidebarHeaderButtons}>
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
            <button
              type="button"
              className={styles.mobileCloseButton}
              onClick={onCloseMobile}
              aria-label="Close conversation history drawer"
            >
              Close
            </button>
          </div>
        </div>

        {actionError && (
          <div className={styles.sidebarError} role="alert">
            <span>{actionError}</span>
            <button
              type="button"
              className={styles.inlineDismiss}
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
              No saved conversations yet. Send a message to save your first thread.
            </p>
          ) : (
            <ul className={styles.listReset}>
              {conversations.map((conv) => {
                const isActive = conv.id === activeConversationId;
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
                          aria-current={isActive ? "page" : undefined}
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
      </aside>
    </>
  );
}
