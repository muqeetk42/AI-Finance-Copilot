"use client";

/**
 * Shared accessible Registration and Sign-In form for Finance Copilot (Phase 6.1).
 *
 * Security & UX notes:
 * - Uses HttpOnly cookie sessions established by FastAPI (`credentials: "include"`).
 * - Never writes passwords, session tokens, or account PII to `localStorage`.
 * - Supports strong multi-word passphrases (10-128 chars) without arbitrary symbol rules.
 */

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import React, { FormEvent, useEffect, useState } from "react";

import {
  fetchCurrentSession,
  loginAccount,
  registerAccount,
} from "@/lib/api";
import {
  validateLoginFields,
  validateRegistrationFields,
} from "@/lib/auth";
import styles from "./AuthForm.module.css";

interface AuthFormProps {
  mode: "login" | "register";
}

function PasswordVisibilityIcon({ visible }: { visible: boolean }): React.JSX.Element {
  if (visible) {
    return (
      <svg
        width="18"
        height="18"
        viewBox="0 0 24 24"
        fill="none"
        stroke="currentColor"
        strokeWidth="1.8"
        strokeLinecap="round"
        strokeLinejoin="round"
        aria-hidden="true"
      >
        <path d="M17.94 17.94A10.94 10.94 0 0 1 12 20C7 20 2.73 16.89 1 12c.74-2.1 2.02-3.95 3.67-5.34" />
        <path d="M9.9 4.24A10.94 10.94 0 0 1 12 4c5 0 9.27 3.11 11 8a11.05 11.05 0 0 1-2.16 3.5" />
        <path d="M14.12 14.12a3 3 0 1 1-4.24-4.24" />
        <line x1="1" y1="1" x2="23" y2="23" />
      </svg>
    );
  }
  return (
    <svg
      width="18"
      height="18"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.8"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <path d="M1 12s4-8 11-8 11 8 11 8-4 8-11 8-11-8-11-8z" />
      <circle cx="12" cy="12" r="3" />
    </svg>
  );
}

export default function AuthForm({ mode }: AuthFormProps): React.JSX.Element {
  const router = useRouter();
  const searchParams = useSearchParams();
  const isRegister = mode === "register";

  const [displayName, setDisplayName] = useState<string>("");
  const [email, setEmail] = useState<string>("");
  const [password, setPassword] = useState<string>("");
  const [confirmPassword, setConfirmPassword] = useState<string>("");
  const [showPassword, setShowPassword] = useState<boolean>(false);
  const [showConfirmPassword, setShowConfirmPassword] = useState<boolean>(false);
  const [isSubmitting, setIsSubmitting] = useState<boolean>(false);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);

  const reasonParam = !isRegister ? searchParams.get("reason") : null;
  const expiredReason = reasonParam === "session_expired";
  const accountDeletedReason = reasonParam === "account_deleted";

  // Redirect cleanly to the chat view if a valid session cookie is already active.
  useEffect(() => {
    let isMounted = true;
    fetchCurrentSession()
      .then((activeUser) => {
        if (isMounted && activeUser !== null) {
          router.replace("/");
        }
      })
      .catch(() => {
        // Leave login/register usable if background session probe fails cleanly.
      });
    return () => {
      isMounted = false;
    };
  }, [router]);

  async function handleSubmit(formEvent: FormEvent<HTMLFormElement>): Promise<void> {
    formEvent.preventDefault();
    if (isSubmitting) {
      return;
    }

    const validationError = isRegister
      ? validateRegistrationFields({
          displayName,
          email,
          password,
          confirmPassword,
        })
      : validateLoginFields({ email, password });

    if (validationError) {
      setErrorMessage(validationError);
      return;
    }

    setErrorMessage(null);
    setIsSubmitting(true);

    try {
      if (isRegister) {
        await registerAccount({
          display_name: displayName.trim(),
          email: email.trim(),
          password,
        });
      } else {
        await loginAccount({
          email: email.trim(),
          password,
        });
      }
      // Wipe sensitive password values from React state prior to navigating.
      setPassword("");
      setConfirmPassword("");
      router.replace("/");
    } catch (caughtError: unknown) {
      const readableMessage =
        caughtError instanceof Error
          ? caughtError.message
          : "Authentication failed. Please check your details and try again.";
      setErrorMessage(readableMessage);
    } finally {
      setIsSubmitting(false);
    }
  }

  return (
    <main className={styles.pageContainer}>
      <section
        className={styles.authCard}
        aria-labelledby="auth-page-heading"
      >
        <header className={styles.cardHeader}>
          <h1 id="auth-page-heading" className={styles.title}>
            {isRegister ? "Create your account" : "Sign in to Finance Copilot"}
          </h1>
        </header>

        {expiredReason && !errorMessage && (
          <div className={styles.infoBanner} role="status">
            Your session expired or was signed out. Please sign in again to continue.
          </div>
        )}

        {accountDeletedReason && !errorMessage && (
          <div className={styles.infoBanner} role="status">
            Your account and stored Finance Copilot data have been permanently deleted.
          </div>
        )}

        {errorMessage && (
          <div className={styles.errorBanner} role="alert">
            {errorMessage}
          </div>
        )}

        <form className={styles.form} onSubmit={handleSubmit} noValidate>
          {isRegister && (
            <div className={styles.fieldGroup}>
              <label htmlFor="auth-display-name" className={styles.label}>
                Full Name
              </label>
              <input
                id="auth-display-name"
                name="display_name"
                type="text"
                autoComplete="name"
                required
                maxLength={80}
                value={displayName}
                onChange={(event) => setDisplayName(event.target.value)}
                disabled={isSubmitting}
                className={styles.input}
                placeholder="e.g., Alex Morgan"
              />
            </div>
          )}

          <div className={styles.fieldGroup}>
            <label htmlFor="auth-email" className={styles.label}>
              Email Address
            </label>
            <input
              id="auth-email"
              name="email"
              type="email"
              autoComplete="email"
              required
              maxLength={320}
              value={email}
              onChange={(event) => setEmail(event.target.value)}
              disabled={isSubmitting}
              className={styles.input}
              placeholder="you@example.com"
            />
          </div>

          <div className={styles.fieldGroup}>
            <label htmlFor="auth-password" className={styles.label}>
              Password
            </label>
            <div className={styles.passwordRow}>
              <input
                id="auth-password"
                name="password"
                type={showPassword ? "text" : "password"}
                autoComplete={isRegister ? "new-password" : "current-password"}
                required
                maxLength={128}
                value={password}
                onChange={(event) => setPassword(event.target.value)}
                disabled={isSubmitting}
                className={`${styles.input} ${styles.passwordInput}`}
                placeholder={
                  isRegister
                    ? "At least 10 characters or a passphrase"
                    : "Enter your password"
                }
              />
              <button
                type="button"
                className={styles.toggleVisibilityButton}
                onClick={() => setShowPassword((prev) => !prev)}
                aria-pressed={showPassword}
                aria-label={showPassword ? "Hide password" : "Show password"}
                title={showPassword ? "Hide password" : "Show password"}
                disabled={isSubmitting}
              >
                <PasswordVisibilityIcon visible={showPassword} />
              </button>
            </div>
            {isRegister && (
              <p className={styles.helperText}>
                Minimum 10 characters. Multi-word passphrases with spaces are supported.
              </p>
            )}
          </div>

          {isRegister && (
            <div className={styles.fieldGroup}>
              <label htmlFor="auth-confirm-password" className={styles.label}>
                Confirm Password
              </label>
              <div className={styles.passwordRow}>
                <input
                  id="auth-confirm-password"
                  name="confirm_password"
                  type={showConfirmPassword ? "text" : "password"}
                  autoComplete="new-password"
                  required
                  maxLength={128}
                  value={confirmPassword}
                  onChange={(event) => setConfirmPassword(event.target.value)}
                  disabled={isSubmitting}
                  className={`${styles.input} ${styles.passwordInput}`}
                  placeholder="Re-enter your password"
                />
                <button
                  type="button"
                  className={styles.toggleVisibilityButton}
                  onClick={() => setShowConfirmPassword((prev) => !prev)}
                  aria-pressed={showConfirmPassword}
                  aria-label={
                    showConfirmPassword
                      ? "Hide confirm password"
                      : "Show confirm password"
                  }
                  title={
                    showConfirmPassword
                      ? "Hide confirm password"
                      : "Show confirm password"
                  }
                  disabled={isSubmitting}
                >
                  <PasswordVisibilityIcon visible={showConfirmPassword} />
                </button>
              </div>
            </div>
          )}

          <button
            type="submit"
            className={styles.submitButton}
            disabled={isSubmitting}
          >
            {isSubmitting
              ? isRegister
                ? "Creating account…"
                : "Signing in…"
              : isRegister
                ? "Create Account"
                : "Sign In"}
          </button>
        </form>

        <footer className={styles.cardFooter}>
          {isRegister ? (
            <p className={styles.switchText}>
              Already have an account?{" "}
              <Link href="/login" className={styles.switchLink}>
                Sign in
              </Link>
            </p>
          ) : (
            <p className={styles.switchText}>
              New to Finance Copilot?{" "}
              <Link href="/register" className={styles.switchLink}>
                Create an account
              </Link>
            </p>
          )}
        </footer>
      </section>
    </main>
  );
}
