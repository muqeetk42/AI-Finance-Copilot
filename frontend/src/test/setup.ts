import "@testing-library/jest-dom/vitest";
import { cleanup } from "@testing-library/react";
import { afterEach, vi } from "vitest";

import { setInMemoryCsrfToken } from "@/lib/auth";

afterEach(() => {
  cleanup();
  setInMemoryCsrfToken(null);
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  vi.useRealTimers();

  // Clear browser storage and cookies cleanly between tests even when sharing one worker.
  if (typeof window !== "undefined") {
    try {
      window.localStorage.clear();
      window.sessionStorage.clear();
    } catch {
      // Ignore restricted storage environments.
    }
  }
  if (typeof document !== "undefined" && document.cookie) {
    for (const rawCookie of document.cookie.split(";")) {
      const name = rawCookie.split("=")[0]?.trim();
      if (name) {
        document.cookie = `${name}=; expires=Thu, 01 Jan 1970 00:00:00 GMT; path=/`;
      }
    }
  }
});

if (typeof Element !== "undefined" && !Element.prototype.scrollIntoView) {
  Element.prototype.scrollIntoView = vi.fn();
}
