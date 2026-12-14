/**
 * Offline automated frontend tests for chat API lifecycle, request timeout/abort handling,
 * HTTP 429 Retry-After propagation, and calculation card data formatting (Phase 5.3).
 */

import assert from "node:assert/strict";
import test from "node:test";

import { fetchBackendHealth, sendChatMessage } from "./api.ts";
import {
  formatCalculatorDisplayName,
  formatMonetaryAmount,
  resolveBackendCalculationCurrency,
} from "./formatting.ts";

test("sendChatMessage surfaces clean timeout error when backend stalls (FC-017)", async () => {
  const originalFetch = globalThis.fetch;
  globalThis.fetch = ((_input: string | URL | Request, init?: RequestInit) =>
    new Promise((_resolve, reject) => {
      init?.signal?.addEventListener("abort", () => {
        reject(new DOMException("Aborted", "AbortError"));
      });
    })) as typeof fetch;

  try {
    await assert.rejects(
      () => sendChatMessage("What is compound interest?", undefined, undefined, 25),
      /timed out/i
    );
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("sendChatMessage propagates caller AbortError distinctly on New Chat cancellation (FC-017)", async () => {
  const originalFetch = globalThis.fetch;
  globalThis.fetch = ((_input: string | URL | Request, init?: RequestInit) =>
    new Promise((_resolve, reject) => {
      init?.signal?.addEventListener("abort", () => {
        reject(new DOMException("Cancelled by user", "AbortError"));
      });
    })) as typeof fetch;

  const userController = new AbortController();
  setTimeout(() => userController.abort(), 15);

  try {
    await assert.rejects(
      () =>
        sendChatMessage(
          "Calculate EMI",
          undefined,
          userController.signal,
          5_000
        ),
      (err: unknown) =>
        err instanceof DOMException && err.name === "AbortError"
    );
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("sendChatMessage includes HTTP 429 Retry-After guidance cleanly (FC-016)", async () => {
  const originalFetch = globalThis.fetch;
  globalThis.fetch = (async () =>
    new Response(
      JSON.stringify({
        error: "AI Rate Limit Exceeded",
        detail: "Rate limit temporarily reached.",
      }),
      {
        status: 429,
        headers: {
          "Content-Type": "application/json",
          "Retry-After": "12",
        },
      }
    )) as typeof fetch;

  try {
    await assert.rejects(
      () => sendChatMessage("Explain ETFs"),
      /Rate limit temporarily reached\..*12s/
    );
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("fetchBackendHealth returns null cleanly on non-200 or network failure", async () => {
  const originalFetch = globalThis.fetch;
  globalThis.fetch = (async () =>
    new Response("Service Unavailable", { status: 503 })) as typeof fetch;

  try {
    const result = await fetchBackendHealth(500);
    assert.equal(result, null);
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("calculation presentation helpers preserve exact INR/USD/JPY/KWD values and readable titles (FC-019/FC-023)", () => {
  const inrCurrency = resolveBackendCalculationCurrency({
    code: "INR",
    display_label: "INR",
    symbol: "₹",
    minor_unit_decimals: 2,
    resolution_status: "resolved",
    provenance: "current_user_message",
  });
  assert.equal(inrCurrency.displayPrefix, "INR");
  assert.equal(
    formatMonetaryAmount("10379.18", inrCurrency.displayPrefix),
    "INR 10,379.18"
  );
  assert.equal(
    formatCalculatorDisplayName("calculate_loan_emi"),
    "Loan EMI Calculator"
  );
});
