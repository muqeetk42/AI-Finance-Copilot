/**
 * Offline unit tests for exact Decimal formatting, unambiguous currency resolution,
 * and XSS-safe inline bold text parsing (Phase 3.4B).
 */

import assert from "node:assert/strict";
import test from "node:test";

import {
  formatExactDecimal,
  formatExactPercent,
  formatMonetaryAmount,
  parseSafeInlineBoldSegments,
  resolveUnambiguousCurrency,
} from "./formatting.ts";

test("formatExactDecimal preserves exact precision without binary float loss", () => {
  assert.equal(formatExactDecimal("470.05"), "470.05");
  assert.equal(formatExactDecimal("20698.26"), "20,698.26");
  assert.equal(formatExactDecimal("1921.64"), "1,921.64");
  assert.equal(formatExactDecimal("1000000000000.05"), "1,000,000,000,000.05");
  // Verify precision beyond IEEE-754 MAX_SAFE_INTEGER (9,007,199,254,740,991) stays exact!
  assert.equal(
    formatExactDecimal("9007199254740993.45"),
    "9,007,199,254,740,993.45"
  );
  assert.equal(formatExactDecimal("-1500.50"), "-1,500.50");
  assert.equal(formatExactDecimal(36), "36");
  assert.equal(formatExactDecimal(null), "Not provided");
  assert.equal(formatExactDecimal(undefined), "Not provided");
  assert.equal(formatExactPercent("8.3000"), "8.3000%");
});

test("resolveUnambiguousCurrency never assumes a currency and handles conflicts cleanly", () => {
  // No currency mentioned -> null (currency-neutral)
  assert.equal(
    resolveUnambiguousCurrency("Loan of 15000 at 8% for 36 months"),
    null
  );

  // Single unambiguous currency in latest message
  assert.equal(
    resolveUnambiguousCurrency("EMI on a $15,000 loan at 8% for 36 months"),
    "$"
  );
  assert.equal(
    resolveUnambiguousCurrency("EMI on ₹5 lakh at 9% for 60 months"),
    "₹"
  );
  assert.equal(
    resolveUnambiguousCurrency("Invest EUR 2,000 at 5% for 4 years"),
    "€"
  );
  assert.equal(
    resolveUnambiguousCurrency("Save CAD 12,000 over 12 months"),
    "CAD"
  );

  // Follow-up inherits unanimous single prior currency
  assert.equal(
    resolveUnambiguousCurrency(
      "What if the interest rate increases to 10%, with everything else unchanged?",
      ["What is the EMI on a $15,000 loan at 8% for 36 months?"]
    ),
    "$"
  );

  // Conflicting currencies in same prompt or across history -> null (currency-neutral)
  assert.equal(
    resolveUnambiguousCurrency("Compare $5,000 with ₹10,000 at 6%"),
    null
  );
  assert.equal(
    resolveUnambiguousCurrency("What if rate is 10%?", [
      "Loan of $15,000",
      "Savings of €5,000",
    ]),
    null
  );
});

test("formatMonetaryAmount renders currency-neutral values cleanly when currency is null", () => {
  assert.equal(formatMonetaryAmount("470.05", null), "470.05");
  assert.equal(formatMonetaryAmount("1921.64", null), "1,921.64");
  assert.equal(formatMonetaryAmount("470.05", "$"), "$470.05");
  assert.equal(formatMonetaryAmount("15000.00", "₹"), "₹15,000.00");
  assert.equal(formatMonetaryAmount("470.05", "CAD"), "CAD 470.05");
  assert.equal(formatMonetaryAmount("-250.00", "$"), "-$250.00");
});

test("parseSafeInlineBoldSegments resolves balanced bold safely without interpreting HTML", () => {
  assert.deepEqual(
    parseSafeInlineBoldSegments("Future value is **$20,698.26** after 60 months."),
    [
      { text: "Future value is ", isBold: false },
      { text: "$20,698.26", isBold: true },
      { text: " after 60 months.", isBold: false },
    ]
  );

  // Unmatched bold markers remain literal text
  assert.deepEqual(
    parseSafeInlineBoldSegments("Keep **unmatched marker safe."),
    [{ text: "Keep **unmatched marker safe.", isBold: false }]
  );

  // Untrusted HTML/script tags stay plain text tokens (React escapes them natively)
  const xssSegments = parseSafeInlineBoldSegments(
    "**<script>alert('xss')</script>** and <img src=x onerror=alert(1)>"
  );
  assert.deepEqual(xssSegments, [
    { text: "<script>alert('xss')</script>", isBold: true },
    { text: " and <img src=x onerror=alert(1)>", isBold: false },
  ]);
});
