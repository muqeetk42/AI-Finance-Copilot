/**
 * Pure, framework-free Decimal formatting, unambiguous currency resolution, and
 * XSS-safe inline bold text tokenization for Finance Copilot (Phase 3.4B).
 *
 * Design Guarantees:
 * - Never converts monetary strings through JavaScript `Number` or `parseFloat`,
 *   preventing IEEE-754 floating-point precision loss on large or exact decimals.
 * - Never assumes USD, INR, EUR, or any currency when none is clearly stated or
 *   when multiple conflicting currencies appear.
 * - Parses balanced `**bold**` spans into plain React text tokens without ever
 *   interpreting HTML or using `dangerouslySetInnerHTML`.
 */

import type { CurrencyContextPayload } from "@/types/chat";

/** Canonical token produced by the safe inline bold parser. */
export interface SafeTextSegment {
  text: string;
  isBold: boolean;
}

/** Normalized display info derived strictly from backend-resolved CurrencyContext. */
export interface ResolvedCalculationCurrencyDisplay {
  /** Prefix passed to `formatMonetaryAmount` (e.g. `"USD"`, `"INR"`, `"CAD"`, `"JPY"`, `"KWD"`, `"$"`, `"¥"`, or `null`). */
  displayPrefix: string | null;
  /** Human-readable header label shown on CalculationCard. */
  headerLabel: string;
  /** Minor-unit decimal precision (`0`, `2`, or `3`). */
  minorUnitDecimals: number;
  /** Optional ambiguity note when symbol is shared (`$` or `¥`). */
  ambiguityNote: string | null;
}

/**
 * Expand simple integer/decimal scientific notation strings (e.g. `"1E+3"` -> `"1000"`)
 * using pure string arithmetic without ever converting through JavaScript `Number`.
 */
export function normalizeFixedPointString(raw: string): string {
  const trimmed = raw.trim();
  const sciMatch = /^([+-]?)(\d+)(?:\.(\d+))?[eE]([+-]?\d+)$/.exec(trimmed);
  if (!sciMatch) {
    return trimmed;
  }
  const sign = sciMatch[1] === "-" ? "-" : "";
  const intPart = sciMatch[2];
  const fracPart = sciMatch[3] || "";
  const exp = Number.parseInt(sciMatch[4], 10);
  if (!Number.isFinite(exp) || Math.abs(exp) > 40) {
    return trimmed;
  }
  const digits = intPart + fracPart;
  const decimalPos = intPart.length + exp;
  if (decimalPos >= digits.length) {
    return `${sign}${digits}${"0".repeat(decimalPos - digits.length)}`;
  }
  if (decimalPos <= 0) {
    return `${sign}0.${"0".repeat(-decimalPos)}${digits}`;
  }
  return `${sign}${digits.slice(0, decimalPos)}.${digits.slice(decimalPos)}`;
}

/**
 * Translate backend-owned `CurrencyContextPayload` into card display metadata
 * without ever guessing currency from conversation prose.
 */
export function resolveBackendCalculationCurrency(
  currencyContext: CurrencyContextPayload | null | undefined
): ResolvedCalculationCurrencyDisplay {
  if (!currencyContext || currencyContext.resolution_status === "unspecified") {
    return {
      displayPrefix: null,
      headerLabel: "Currency-neutral values",
      minorUnitDecimals: currencyContext?.minor_unit_decimals ?? 2,
      ambiguityNote: null,
    };
  }

  if (
    currencyContext.resolution_status === "resolved" &&
    currencyContext.code
  ) {
    const decimals = currencyContext.minor_unit_decimals;
    const precisionSuffix =
      decimals === 0
        ? " (0 decimals)"
        : decimals === 3
          ? " (3 decimals)"
          : "";
    return {
      displayPrefix: currencyContext.code,
      headerLabel: `Currency: ${currencyContext.code}${precisionSuffix}`,
      minorUnitDecimals: decimals,
      ambiguityNote: null,
    };
  }

  if (
    currencyContext.resolution_status === "ambiguous_symbol" &&
    currencyContext.display_label
  ) {
    return {
      displayPrefix: currencyContext.display_label,
      headerLabel: `Currency: ${currencyContext.display_label} (ambiguous symbol)`,
      minorUnitDecimals: currencyContext.minor_unit_decimals,
      ambiguityNote: currencyContext.ambiguity_note ?? null,
    };
  }

  return {
    displayPrefix: null,
    headerLabel: "Currency-neutral values",
    minorUnitDecimals: currencyContext.minor_unit_decimals ?? 2,
    ambiguityNote: currencyContext.ambiguity_note ?? null,
  };
}

/**
 * Format an exact decimal string or integer with thousands separators using pure
 * string manipulation (never converting through binary JavaScript `Number`).
 *
 * Examples:
 * - `"20698.26"` -> `"20,698.26"`
 * - `"470.05"` -> `"470.05"`
 * - `"1000000000000.05"` -> `"1,000,000,000,000.05"`
 * - `null` / `undefined` -> `"Not provided"`
 */
export function formatExactDecimal(
  rawValue: string | number | null | undefined
): string {
  if (rawValue === null || rawValue === undefined) {
    return "Not provided";
  }

  const trimmed = normalizeFixedPointString(String(rawValue));
  if (!trimmed) {
    return "Not provided";
  }

  // Validate strict decimal format (`optional sign + digits + optional .digits`).
  const decimalMatch = /^([+-]?)(\d+)(?:\.(\d+))?$/.exec(trimmed);
  if (!decimalMatch) {
    return trimmed;
  }

  const signPrefix = decimalMatch[1] === "-" ? "-" : "";
  const integerDigits = decimalMatch[2];
  const fractionalDigits = decimalMatch[3];

  // Insert thousands separators right-to-left using pure string grouping.
  const groupedInteger = integerDigits.replace(/\B(?=(\d{3})+(?!\d))/g, ",");

  if (fractionalDigits !== undefined) {
    return `${signPrefix}${groupedInteger}.${fractionalDigits}`;
  }
  return `${signPrefix}${groupedInteger}`;
}

/**
 * Format an exact percentage value from a backend Decimal string without float drift.
 */
export function formatExactPercent(
  rawValue: string | number | null | undefined
): string {
  const formatted = formatExactDecimal(rawValue);
  return formatted === "Not provided" ? formatted : `${formatted}%`;
}

/** Single-character prefix currency symbols formatted directly against the number. */
const PREFIX_CURRENCY_SYMBOLS = new Set<string>(["$", "€", "£", "₹", "¥", "₩"]);

/**
 * Extract all distinct explicit currency indicators mentioned in a user text string.
 * Normalizes synonymous symbol/code pairs (e.g., `$` and `USD` both map to `$`).
 */
export function extractExplicitCurrenciesFromText(text: string): Set<string> {
  const detected = new Set<string>();
  if (!text) {
    return detected;
  }

  // Detect unambiguous currency symbols adjacent to numbers or standalone symbols.
  if (/(?:^|[\s(])\$|\$\d/.test(text) || /\bUSD\b/i.test(text)) {
    detected.add("$");
  }
  if (/₹|\bINR\b|\bRs\.?\s*\d/i.test(text)) {
    detected.add("₹");
  }
  if (/€|\bEUR\b/i.test(text)) {
    detected.add("€");
  }
  if (/£|\bGBP\b/i.test(text)) {
    detected.add("£");
  }
  if (/¥|\bJPY\b/i.test(text)) {
    detected.add("¥");
  }
  if (/\bCAD\b/i.test(text)) {
    detected.add("CAD");
  }
  if (/\bAUD\b/i.test(text)) {
    detected.add("AUD");
  }

  return detected;
}

/**
 * Determine an unambiguous display currency for a calculation card, or return `null`
 * (currency-neutral) whenever no currency was specified or multiple currencies conflict.
 *
 * Rules:
 * 1. Inspect the triggering user prompt first. If it names 2+ different currencies,
 *    return `null` immediately (ambiguous).
 * 2. If the triggering prompt names exactly 1 currency, return that currency.
 * 3. If the triggering prompt omits currency (e.g., a follow-up like "What if the
 *    rate increases to 10%?"), inspect prior user turns in the same conversation:
 *    return a currency ONLY if all explicit currencies mentioned across prior user
 *    turns unanimously agree on 1 single currency. Otherwise return `null`.
 */
export function resolveUnambiguousCurrency(
  latestUserMessage: string,
  priorUserMessages: readonly string[] = []
): string | null {
  const latestCurrencies = extractExplicitCurrenciesFromText(latestUserMessage);
  if (latestCurrencies.size > 1) {
    return null;
  }
  if (latestCurrencies.size === 1) {
    return Array.from(latestCurrencies)[0];
  }

  // Inherit from prior user messages in the current conversation only if unambiguous.
  const priorCurrencies = new Set<string>();
  for (const priorText of priorUserMessages) {
    for (const currency of extractExplicitCurrenciesFromText(priorText)) {
      priorCurrencies.add(currency);
    }
  }

  if (priorCurrencies.size === 1) {
    return Array.from(priorCurrencies)[0];
  }
  return null;
}

/**
 * Format an exact monetary string with an optional unambiguous currency marker.
 * Never assumes a currency when `currency` is `null` or empty.
 */
export function formatMonetaryAmount(
  rawValue: string | number | null | undefined,
  currency: string | null = null
): string {
  const formattedNumber = formatExactDecimal(rawValue);
  if (formattedNumber === "Not provided") {
    return formattedNumber;
  }
  if (!currency || !currency.trim()) {
    return formattedNumber;
  }

  const cleanedCurrency = currency.trim();
  if (PREFIX_CURRENCY_SYMBOLS.has(cleanedCurrency)) {
    if (formattedNumber.startsWith("-")) {
      return `-${cleanedCurrency}${formattedNumber.slice(1)}`;
    }
    return `${cleanedCurrency}${formattedNumber}`;
  }
  return `${cleanedCurrency} ${formattedNumber}`;
}

/**
 * Safely parse balanced `**bold**` markers into plain-text React segments without
 * interpreting HTML tags or requiring `dangerouslySetInnerHTML`.
 *
 * Any unmatched `**` sequences or HTML tags (such as `<script>`) remain literal
 * plain text that React escapes automatically.
 */
export function parseSafeInlineBoldSegments(
  rawText: string
): SafeTextSegment[] {
  if (!rawText) {
    return [];
  }

  const segments: SafeTextSegment[] = [];
  // Match non-empty balanced `**...**` spans on the same line (no nested asterisks).
  const boldPattern = /\*\*([^*\r\n]+?)\*\*/g;
  let lastIndex = 0;
  let match: RegExpExecArray | null = boldPattern.exec(rawText);

  while (match !== null) {
    if (match.index > lastIndex) {
      segments.push({
        text: rawText.slice(lastIndex, match.index),
        isBold: false,
      });
    }
    segments.push({
      text: match[1],
      isBold: true,
    });
    lastIndex = match.index + match[0].length;
    match = boldPattern.exec(rawText);
  }

  if (lastIndex < rawText.length) {
    segments.push({
      text: rawText.slice(lastIndex),
      isBold: false,
    });
  }

  return segments;
}
