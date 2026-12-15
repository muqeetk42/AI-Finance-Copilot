/**
 * Pure presentation helpers for Finance Copilot's Financial Dashboard (Phase 6.3).
 *
 * Guarantees:
 * - Formats all monetary figures strictly from backend exact fixed-point strings
 *   without converting monetary strings through IEEE-754 binary floats.
 * - Keeps unknown fields clearly labeled ("Not provided") rather than inventing 0s.
 * - Uses explicit text + status indicators so color is never the sole status carrier.
 */

import type {
  CashFlowStatus,
  DashboardOverviewPayload,
  DashboardGoalItemPayload,
  GoalProgressStatus,
} from "../types/dashboard";
import { formatMonetaryAmount } from "./formatting.ts";

const FIELD_READABLE_LABELS: Record<string, string> = {
  monthly_income: "monthly income",
  monthly_essential_expenses: "essential expenses",
  monthly_other_expenses: "other expenses",
  monthly_debt_payments: "debt payments",
};

/** Format an exact dashboard amount using the profile/goal currency without altering precision. */
export function formatDashboardAmount(
  rawAmount: string | null | undefined,
  currency: string | null | undefined,
  emptyLabel: string = "Not provided"
): string {
  if (rawAmount === null || rawAmount === undefined || !rawAmount.trim()) {
    return emptyLabel;
  }
  return formatMonetaryAmount(rawAmount, currency ? currency.trim().toUpperCase() : null);
}

/** Return an accessible status badge label + icon glyph for cash-flow posture. */
export function getCashFlowBadge(status: CashFlowStatus): {
  label: string;
  glyph: string;
  tone: "gold" | "danger" | "neutral";
} {
  switch (status) {
    case "surplus":
      return { label: "Positive Surplus", glyph: "▲", tone: "gold" };
    case "deficit":
      return { label: "Monthly Deficit", glyph: "▼", tone: "danger" };
    case "balanced":
      return { label: "Balanced Cash Flow", glyph: "●", tone: "neutral" };
    case "incomplete":
    default:
      return { label: "Incomplete Inputs", glyph: "◐", tone: "neutral" };
  }
}

/** Convert backend snake_case missing-field names into concise human-readable descriptions. */
export function formatMissingFieldList(fieldKeys: readonly string[]): string {
  if (!fieldKeys || fieldKeys.length === 0) {
    return "";
  }
  return fieldKeys
    .map((key) => FIELD_READABLE_LABELS[key] ?? key.replace(/_/g, " "))
    .join(", ");
}

/** Format an accessible summary string describing the monthly cash-flow snapshot chart. */
export function describeCashFlowSnapshot(
  overview: DashboardOverviewPayload,
  currency: string | null
): string {
  const incomeLabel = formatDashboardAmount(overview.monthly_income, currency);
  const outgoingsLabel =
    overview.outgoings_status === "complete"
      ? formatDashboardAmount(overview.total_monthly_outgoings, currency)
      : overview.outgoings_status === "partial"
        ? `${formatDashboardAmount(overview.known_monthly_outgoings_subtotal, currency)} (partial)`
        : "Not provided";
  const netLabel =
    overview.cash_flow_status === "incomplete"
      ? "Incomplete"
      : formatDashboardAmount(overview.monthly_surplus_or_deficit, currency);
  return `Single-point snapshot: Income ${incomeLabel}; Outgoings ${outgoingsLabel}; Net cash flow ${netLabel}.`;
}

/** Return status label, icon glyph, and percentage display for a saved financial goal. */
export function getGoalProgressPresentation(goal: DashboardGoalItemPayload): {
  statusLabel: string;
  glyph: string;
  tone: "gold" | "neutral";
  percentText: string;
  barWidthPercent: number;
} {
  const statusMap: Record<
    GoalProgressStatus,
    { statusLabel: string; glyph: string; tone: "gold" | "neutral" }
  > = {
    unknown: { statusLabel: "Saved amount unknown", glyph: "◐", tone: "neutral" },
    not_started: { statusLabel: "0% started", glyph: "○", tone: "neutral" },
    in_progress: { statusLabel: "In progress", glyph: "◐", tone: "gold" },
    achieved: { statusLabel: "Target reached", glyph: "★", tone: "gold" },
    exceeded: { statusLabel: "Above target", glyph: "▲", tone: "gold" },
  };
  const info = statusMap[goal.progress_status] ?? statusMap.unknown;
  const percentText =
    goal.progress_percent === null ? "Unknown" : `${goal.progress_percent.toFixed(1)}%`;
  const barWidthPercent =
    goal.bar_fill_percent === null
      ? 0
      : Math.max(0, Math.min(100, goal.bar_fill_percent));
  return {
    ...info,
    percentText,
    barWidthPercent,
  };
}
