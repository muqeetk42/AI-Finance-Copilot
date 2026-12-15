"use client";

/**
 * Session-aware authentication gate protecting the main chat interface (Phase 6.1).
 *
 * Responsibilities:
 * - Resolves the active session solely from `GET /auth/me` (HttpOnly cookie verified on backend).
 * - Redirects unauthenticated visitors to `/login` before rendering protected chat UI.
 * - Remounts `ChatInterface` keyed by `currentUser.id` and handles logout + expired sessions
 *   so prior account conversation state can never bleed across account switches.
 */

import Link from "next/link";
import { useRouter } from "next/navigation";
import React, { useCallback, useEffect, useState } from "react";

import ChatInterface from "@/components/ChatInterface";
import { fetchCurrentSession, logoutAccount } from "@/lib/api";
import { setInMemoryCsrfToken } from "@/lib/auth";
import type { AuthUser } from "@/types/auth";
import styles from "./AuthenticatedChatShell.module.css";

interface ShellState {
  status: "checking" | "authenticated" | "redirecting" | "error";
  user: AuthUser | null;
  errorMessage: string | null;
}

export default function AuthenticatedChatShell(): React.JSX.Element {
  const router = useRouter();
  const [shellState, setShellState] = useState<ShellState>({
    status: "checking",
    user: null,
    errorMessage: null,
  });

  const verifySession = useCallback(async (): Promise<void> => {
    setShellState({ status: "checking", user: null, errorMessage: null });
    try {
      const authenticatedUser = await fetchCurrentSession();
      if (authenticatedUser === null) {
        setShellState({ status: "redirecting", user: null, errorMessage: null });
        router.replace("/login");
        return;
      }
      setShellState({
        status: "authenticated",
        user: authenticatedUser,
        errorMessage: null,
      });
    } catch (caughtError: unknown) {
      const readableError =
        caughtError instanceof Error
          ? caughtError.message
          : "Unable to verify your session right now.";
      setShellState({
        status: "error",
        user: null,
        errorMessage: readableError,
      });
    }
  }, [router]);

  useEffect(() => {
    void verifySession();
  }, [verifySession]);

  const handleLogout = useCallback(async (): Promise<void> => {
    try {
      await logoutAccount();
    } finally {
      setInMemoryCsrfToken(null);
      setShellState({ status: "redirecting", user: null, errorMessage: null });
      router.replace("/login");
    }
  }, [router]);

  const handleSessionExpired = useCallback((): void => {
    setInMemoryCsrfToken(null);
    setShellState({ status: "redirecting", user: null, errorMessage: null });
    router.replace("/login?reason=session_expired");
  }, [router]);

  const handleAccountDeleted = useCallback((): void => {
    setInMemoryCsrfToken(null);
    setShellState({ status: "redirecting", user: null, errorMessage: null });
    router.replace("/login?reason=account_deleted");
  }, [router]);

  if (shellState.status === "checking" || shellState.status === "redirecting") {
    return (
      <main className={styles.statusWrapper}>
        <section className={styles.statusCard} role="status" aria-live="polite">
          <h1 className={styles.statusTitle}>Finance Copilot</h1>
          <p className={styles.statusBody}>
            {shellState.status === "redirecting"
              ? "Redirecting to sign in…"
              : "Verifying your authenticated session…"}
          </p>
        </section>
      </main>
    );
  }

  if (shellState.status === "error" || shellState.user === null) {
    return (
      <main className={styles.statusWrapper}>
        <section className={styles.statusCard} role="alert">
          <h1 className={styles.statusTitle}>Connection Unavailable</h1>
          <p className={styles.statusBody}>
            {shellState.errorMessage ||
              "Unable to verify your authentication status with the backend."}
          </p>
          <div className={styles.statusActions}>
            <button
              type="button"
              className={styles.primaryButton}
              onClick={() => void verifySession()}
            >
              Retry Connection
            </button>
            <Link href="/login" className={styles.secondaryLink}>
              Go to Sign In
            </Link>
          </div>
        </section>
      </main>
    );
  }

  return (
    <ChatInterface
      key={shellState.user.id}
      currentUser={shellState.user}
      onLogout={handleLogout}
      onAccountDeleted={handleAccountDeleted}
      onSessionExpired={handleSessionExpired}
    />
  );
}
