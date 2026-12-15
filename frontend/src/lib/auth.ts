/**
 * Pure authentication validation helpers, in-memory CSRF state, and account-switch guards.
 *
 * Security invariants:
 * - Never writes passwords, session tokens, or sensitive user account data to `localStorage`
 *   or `sessionStorage`.
 * - Holds the non-HttpOnly double-submit CSRF token only in process memory (with cookie fallback).
 */

export const MIN_PASSWORD_LENGTH = 10;
export const MAX_PASSWORD_LENGTH = 128;
export const MAX_DISPLAY_NAME_LENGTH = 80;
export const CSRF_COOKIE_NAME = "fc_csrf";

const EMAIL_SYNTAX_REGEX = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;

let inMemoryCsrfToken: string | null = null;

/** Store or clear the active CSRF partner token strictly in memory (never localStorage). */
export function setInMemoryCsrfToken(token: string | null): void {
  const normalized = token ? token.trim() : "";
  inMemoryCsrfToken = normalized.length > 0 ? normalized : null;
}

/** Retrieve the currently held in-memory CSRF partner token. */
export function getInMemoryCsrfToken(): string | null {
  return inMemoryCsrfToken;
}

/** Extract a named cookie value cleanly from a `document.cookie` string. */
export function parseCsrfCookie(
  cookieHeader: string,
  cookieName: string = CSRF_COOKIE_NAME
): string | null {
  if (!cookieHeader) {
    return null;
  }
  const segments = cookieHeader.split(";");
  for (const segment of segments) {
    const trimmed = segment.trim();
    const eqIndex = trimmed.indexOf("=");
    if (eqIndex <= 0) {
      continue;
    }
    const name = trimmed.slice(0, eqIndex).trim();
    if (name === cookieName) {
      const rawValue = trimmed.slice(eqIndex + 1).trim();
      if (!rawValue) {
        return null;
      }
      try {
        return decodeURIComponent(rawValue);
      } catch {
        return rawValue;
      }
    }
  }
  return null;
}

/** Resolve the CSRF token sent via `X-CSRF-Token`, preferring memory then cookie fallback. */
export function resolveActiveCsrfToken(
  cookieHeader?: string,
  cookieName: string = CSRF_COOKIE_NAME
): string | null {
  if (inMemoryCsrfToken) {
    return inMemoryCsrfToken;
  }
  if (cookieHeader !== undefined) {
    return parseCsrfCookie(cookieHeader, cookieName);
  }
  if (typeof document !== "undefined") {
    return parseCsrfCookie(document.cookie, cookieName);
  }
  return null;
}

/** Validate registration inputs client-side while permitting multi-word passphrases. */
export function validateRegistrationFields(input: {
  displayName: string;
  email: string;
  password: string;
  confirmPassword: string;
}): string | null {
  const cleanedName = input.displayName.trim();
  if (!cleanedName) {
    return "Please enter your name.";
  }
  if (cleanedName.length > MAX_DISPLAY_NAME_LENGTH) {
    return `Name cannot exceed ${MAX_DISPLAY_NAME_LENGTH} characters.`;
  }

  const cleanedEmail = input.email.trim();
  if (!cleanedEmail || !EMAIL_SYNTAX_REGEX.test(cleanedEmail) || cleanedEmail.length > 320) {
    return "Please enter a valid email address.";
  }

  if (!input.password || !input.password.trim()) {
    return "Please choose a password or passphrase.";
  }
  if (input.password.length < MIN_PASSWORD_LENGTH) {
    return `Password must be at least ${MIN_PASSWORD_LENGTH} characters long (spaces/passphrases allowed).`;
  }
  if (input.password.length > MAX_PASSWORD_LENGTH) {
    return `Password cannot exceed ${MAX_PASSWORD_LENGTH} characters.`;
  }
  if (input.password !== input.confirmPassword) {
    return "Passwords do not match.";
  }
  return null;
}

/** Validate sign-in credentials before dispatching a network request. */
export function validateLoginFields(input: {
  email: string;
  password: string;
}): string | null {
  const cleanedEmail = input.email.trim();
  if (!cleanedEmail || !EMAIL_SYNTAX_REGEX.test(cleanedEmail)) {
    return "Please enter a valid email address.";
  }
  if (!input.password || !input.password.trim()) {
    return "Please enter your password.";
  }
  return null;
}

/** Return true whenever the signed-in account changed so prior chat state is wiped. */
export function shouldResetAccountChatState(
  previousUserId: string | null,
  nextUserId: string | null
): boolean {
  if (previousUserId === null) {
    return false;
  }
  return previousUserId !== nextUserId;
}
