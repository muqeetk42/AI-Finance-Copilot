/**
 * Pure validation, currency precision, and formatting helpers for Phase 6.2 profiles and goals.
 * Synchronized with backend 11-currency minor-unit policy (`backend/app/finance/currency.py`).
 */

import type { GoalCategory, GoalStatus, RiskPreference } from "../types/profile";

export interface SupportedCurrencyOption {
  code: string;
  label: string;
  symbol: string;
  minorUnitDecimals: number;
}

export const SUPPORTED_CURRENCY_OPTIONS: readonly SupportedCurrencyOption[] = [
  { code: "USD", label: "USD — US Dollar", symbol: "US$", minorUnitDecimals: 2 },
  { code: "INR", label: "INR — Indian Rupee", symbol: "₹", minorUnitDecimals: 2 },
  { code: "EUR", label: "EUR — Euro", symbol: "€", minorUnitDecimals: 2 },
  { code: "GBP", label: "GBP — British Pound", symbol: "£", minorUnitDecimals: 2 },
  { code: "CAD", label: "CAD — Canadian Dollar", symbol: "CA$", minorUnitDecimals: 2 },
  { code: "AUD", label: "AUD — Australian Dollar", symbol: "A$", minorUnitDecimals: 2 },
  { code: "JPY", label: "JPY — Japanese Yen", symbol: "JP¥", minorUnitDecimals: 0 },
  { code: "CNY", label: "CNY — Chinese Yuan", symbol: "CN¥", minorUnitDecimals: 2 },
  { code: "KRW", label: "KRW — South Korean Won", symbol: "₩", minorUnitDecimals: 0 },
  { code: "KWD", label: "KWD — Kuwaiti Dinar", symbol: "KD", minorUnitDecimals: 3 },
  { code: "BHD", label: "BHD — Bahraini Dinar", symbol: "BD", minorUnitDecimals: 3 },
];

export const RISK_PREFERENCE_OPTIONS: ReadonlyArray<{
  value: RiskPreference;
  label: string;
}> = [
  { value: "conservative", label: "Conservative (capital preservation focus)" },
  { value: "moderate", label: "Moderate (balanced stability and growth)" },
  { value: "growth", label: "Growth (higher long-term volatility tolerance)" },
];

export const GOAL_CATEGORY_OPTIONS: ReadonlyArray<{
  value: GoalCategory;
  label: string;
}> = [
  { value: "emergency_fund", label: "Emergency Fund" },
  { value: "education", label: "Education" },
  { value: "home_purchase", label: "Home Purchase" },
  { value: "retirement", label: "Retirement" },
  { value: "debt_payoff", label: "Debt Payoff" },
  { value: "travel", label: "Travel" },
  { value: "major_purchase", label: "Major Purchase" },
  { value: "other", label: "Other Goal" },
];

export const GOAL_STATUS_OPTIONS: ReadonlyArray<{
  value: GoalStatus;
  label: string;
}> = [
  { value: "active", label: "Active" },
  { value: "paused", label: "Paused" },
  { value: "completed", label: "Completed" },
  { value: "archived", label: "Archived" },
];

const CURRENCY_DECIMALS_MAP: Record<string, number> = Object.fromEntries(
  SUPPORTED_CURRENCY_OPTIONS.map((item) => [item.code, item.minorUnitDecimals])
);

const MAX_MONETARY_BOUND = 1_000_000_000_000;

/** Return minor-unit decimals (0, 2, or 3) for a supported ISO code, defaulting to 2. */
export function getCurrencyMinorUnitDecimals(currencyCode: string | null | undefined): number {
  if (!currencyCode) {
    return 2;
  }
  const normalized = currencyCode.trim().toUpperCase();
  return CURRENCY_DECIMALS_MAP[normalized] ?? 2;
}

/**
 * Validate an optional or required monetary string without coercing blank inputs to `"0"`.
 * Empty/whitespace strings remain `null` (unknown) when not required.
 */
export function validateMonetaryFieldInput(
  rawInput: string,
  fieldLabel: string,
  minorUnitDecimals: number,
  options: { required?: boolean; positiveOnly?: boolean } = {}
): { value: string | null; error: string | null } {
  const cleaned = rawInput.trim().replace(/,/g, "");
  if (!cleaned) {
    if (options.required) {
      return { value: null, error: `${fieldLabel} is required.` };
    }
    return { value: null, error: null };
  }

  if (!/^\d+(?:\.\d+)?$/.test(cleaned)) {
    return {
      value: null,
      error: `${fieldLabel} must be a non-negative plain decimal number (no symbols or scientific notation).`,
    };
  }

  const parts = cleaned.split(".");
  const fractionPart = parts[1] ?? "";
  // Count significant non-zero fractional digits against the active currency's minor units.
  const trimmedFraction = fractionPart.replace(/0+$/, "");
  if (trimmedFraction.length > minorUnitDecimals) {
    const unitLabel = minorUnitDecimals === 1 ? "decimal place" : "decimal places";
    return {
      value: null,
      error: `${fieldLabel} supports at most ${minorUnitDecimals} ${unitLabel} for the selected currency.`,
    };
  }

  const numericMagnitude = Number(cleaned);
  if (!Number.isFinite(numericMagnitude) || numericMagnitude > MAX_MONETARY_BOUND) {
    return {
      value: null,
      error: `${fieldLabel} must not exceed 1,000,000,000,000.`,
    };
  }

  if (options.positiveOnly && numericMagnitude <= 0) {
    return {
      value: null,
      error: `${fieldLabel} must be greater than zero.`,
    };
  }

  return { value: cleaned, error: null };
}

/** Check for obvious accidental entry of payment card numbers or government IDs in text fields. */
export function containsRestrictedIdentifierText(rawInput: string): boolean {
  const cleaned = rawInput.trim();
  if (!cleaned) {
    return false;
  }
  if (/(?:\d[ -]*?){13,19}/.test(cleaned)) {
    return true;
  }
  if (/\b\d{3}-\d{2}-\d{4}\b/.test(cleaned) || /\b\d{4}[\s-]\d{4}[\s-]\d{4}\b/.test(cleaned)) {
    return true;
  }
  if (/\b(?:iban|routing\s*number|account\s*number|card\s*number|cvv|cvc|ssn|aadhaar|passport)\b/i.test(cleaned)) {
    return true;
  }
  return false;
}

/** Human-readable label for a goal category code. */
export function formatGoalCategoryLabel(category: GoalCategory): string {
  return GOAL_CATEGORY_OPTIONS.find((item) => item.value === category)?.label ?? category;
}
