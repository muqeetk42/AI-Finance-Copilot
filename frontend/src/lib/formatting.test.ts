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
  normalizeFixedPointString,
  parseSafeInlineBoldSegments,
  resolveBackendCalculationCurrency,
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

test("resolveBackendCalculationCurrency renders INR, USD, CAD, 0dp JPY/KRW, 3dp KWD/BHD, ambiguous and neutral cleanly", () => {
  // 2-decimal ISO currencies
  const usd = resolveBackendCalculationCurrency({
    code: "USD",
    display_label: "USD",
    symbol: "US$",
    minor_unit_decimals: 2,
    resolution_status: "resolved",
    provenance: "current_user_message",
  });
  assert.equal(usd.displayPrefix, "USD");
  assert.equal(usd.headerLabel, "Currency: USD");
  assert.equal(formatMonetaryAmount("14444.88", usd.displayPrefix), "USD 14,444.88");

  const inr = resolveBackendCalculationCurrency({
    code: "INR",
    display_label: "INR",
    symbol: "₹",
    minor_unit_decimals: 2,
    resolution_status: "resolved",
    provenance: "current_user_message",
  });
  assert.equal(formatMonetaryAmount("12561.57", inr.displayPrefix), "INR 12,561.57");

  const cad = resolveBackendCalculationCurrency({
    code: "CAD",
    display_label: "CAD",
    symbol: "CA$",
    minor_unit_decimals: 2,
    resolution_status: "resolved",
    provenance: "current_user_message",
  });
  assert.equal(formatMonetaryAmount("10000.00", cad.displayPrefix), "CAD 10,000.00");

  // 0-decimal currencies (JPY, KRW)
  const jpy = resolveBackendCalculationCurrency({
    code: "JPY",
    display_label: "JPY",
    symbol: "JP¥",
    minor_unit_decimals: 0,
    resolution_status: "resolved",
    provenance: "current_user_message",
  });
  assert.equal(jpy.headerLabel, "Currency: JPY (0 decimals)");
  assert.equal(formatMonetaryAmount("100000", jpy.displayPrefix), "JPY 100,000");

  const krw = resolveBackendCalculationCurrency({
    code: "KRW",
    display_label: "KRW",
    symbol: "₩",
    minor_unit_decimals: 0,
    resolution_status: "resolved",
    provenance: "current_user_message",
  });
  assert.equal(krw.headerLabel, "Currency: KRW (0 decimals)");
  assert.equal(formatMonetaryAmount("500000", krw.displayPrefix), "KRW 500,000");

  // 3-decimal currencies (KWD, BHD)
  const kwd = resolveBackendCalculationCurrency({
    code: "KWD",
    display_label: "KWD",
    symbol: "KD",
    minor_unit_decimals: 3,
    resolution_status: "resolved",
    provenance: "current_user_message",
  });
  assert.equal(kwd.headerLabel, "Currency: KWD (3 decimals)");
  assert.equal(formatMonetaryAmount("10.631", kwd.displayPrefix), "KWD 10.631");

  const bhd = resolveBackendCalculationCurrency({
    code: "BHD",
    display_label: "BHD",
    symbol: "BD",
    minor_unit_decimals: 3,
    resolution_status: "resolved",
    provenance: "current_user_message",
  });
  assert.equal(bhd.headerLabel, "Currency: BHD (3 decimals)");
  assert.equal(formatMonetaryAmount("2500.500", bhd.displayPrefix), "BHD 2,500.500");

  // Ambiguous `$` and `¥` preserve symbol without claiming USD/JPY
  const ambDollar = resolveBackendCalculationCurrency({
    code: null,
    display_label: "$",
    symbol: "$",
    minor_unit_decimals: 2,
    resolution_status: "ambiguous_symbol",
    provenance: "current_user_message",
    ambiguity_note: "Dollar symbol is shared.",
  });
  assert.equal(ambDollar.displayPrefix, "$");
  assert.equal(ambDollar.headerLabel, "Currency: $ (ambiguous symbol)");
  assert.equal(formatMonetaryAmount("14444.88", ambDollar.displayPrefix), "$14,444.88");

  const ambYen = resolveBackendCalculationCurrency({
    code: null,
    display_label: "¥",
    symbol: "¥",
    minor_unit_decimals: 2,
    resolution_status: "ambiguous_symbol",
    provenance: "current_user_message",
    ambiguity_note: "Yen/Yuan symbol is shared.",
  });
  assert.equal(formatMonetaryAmount("500000.00", ambYen.displayPrefix), "¥500,000.00");

  // Unspecified currency remains currency-neutral
  const neutral = resolveBackendCalculationCurrency({
    code: null,
    display_label: null,
    symbol: null,
    minor_unit_decimals: 2,
    resolution_status: "unspecified",
    provenance: "none",
  });
  assert.equal(neutral.displayPrefix, null);
  assert.equal(neutral.headerLabel, "Currency-neutral values");
  assert.equal(formatMonetaryAmount("1000000000000.05", neutral.displayPrefix), "1,000,000,000,000.05");
});

test("normalizeFixedPointString expands scientific notation safely without float conversion", () => {
  assert.equal(normalizeFixedPointString("1E+3"), "1000");
  assert.equal(formatExactDecimal("1E+3"), "1,000");
  assert.equal(normalizeFixedPointString("1.25e+6"), "1250000");
  assert.equal(formatExactDecimal("1.25e+6"), "1,250,000");
});
