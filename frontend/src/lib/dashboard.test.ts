/**
 * Pure unit tests for Phase 6.3 dashboard formatting and status helpers.
 */

import assert from "node:assert/strict";
import test from "node:test";

import {
  describeCashFlowSnapshot,
  formatDashboardAmount,
  formatMissingFieldList,
  getCashFlowBadge,
  getGoalProgressPresentation,
} from "./dashboard.ts";
import type {
  DashboardGoalItemPayload,
  DashboardOverviewPayload,
} from "../types/dashboard.ts";

test("formatDashboardAmount preserves exact large strings and never coerces unknown to zero", () => {
  assert.equal(formatDashboardAmount(null, "USD"), "Not provided");
  assert.equal(formatDashboardAmount("", "USD"), "Not provided");
  assert.equal(formatDashboardAmount("0.00", "USD"), "USD 0.00");
  assert.equal(
    formatDashboardAmount("749999999999.875", "KWD"),
    "KWD 749,999,999,999.875"
  );
  assert.equal(formatDashboardAmount("-2000.00", "USD"), "USD -2,000.00");
});

test("getCashFlowBadge, formatMissingFieldList, and describeCashFlowSnapshot surface honest labels", () => {
  assert.deepEqual(getCashFlowBadge("deficit"), {
    label: "Monthly Deficit",
    glyph: "▼",
    tone: "danger",
  });
  assert.equal(
    formatMissingFieldList(["monthly_other_expenses", "monthly_debt_payments"]),
    "other expenses, debt payments"
  );

  const partialOverview: DashboardOverviewPayload = {
    monthly_income: "6000.00",
    monthly_essential_expenses: "2500.00",
    monthly_other_expenses: null,
    monthly_debt_payments: null,
    existing_liquid_savings: null,
    outgoings_status: "partial",
    missing_outgoing_fields: ["monthly_other_expenses", "monthly_debt_payments"],
    total_monthly_outgoings: null,
    known_monthly_outgoings_subtotal: "2500.00",
    cash_flow_status: "incomplete",
    missing_cash_flow_fields: ["monthly_other_expenses", "monthly_debt_payments"],
    monthly_surplus_or_deficit: null,
    visualization: {
      income_bar_percent: 100,
      outgoings_bar_percent: 41.7,
      surplus_or_deficit_bar_percent: null,
      essential_share_percent: 100,
      other_share_percent: null,
      debt_share_percent: null,
      is_single_point_snapshot: true,
    },
  };
  const description = describeCashFlowSnapshot(partialOverview, "USD");
  assert.ok(description.includes("USD 6,000.00"));
  assert.ok(description.includes("USD 2,500.00 (partial)"));
  assert.ok(description.includes("Incomplete"));
});

test("getGoalProgressPresentation handles unknown saved amount and goals exceeding target cleanly", () => {
  const baseGoal: DashboardGoalItemPayload = {
    id: "g-1",
    user_id: "u-1",
    name: "Reserve",
    category: "emergency_fund",
    target_amount: "10000.00",
    currency: "USD",
    current_saved_amount: null,
    target_date: null,
    status: "active",
    created_at: "2026-12-15T00:00:00Z",
    updated_at: "2026-12-15T00:00:00Z",
    remaining_amount: null,
    surplus_above_target: null,
    progress_percent: null,
    bar_fill_percent: null,
    progress_status: "unknown",
    currency_matches_profile: true,
  };

  assert.deepEqual(getGoalProgressPresentation(baseGoal), {
    statusLabel: "Saved amount unknown",
    glyph: "◐",
    tone: "neutral",
    percentText: "Unknown",
    barWidthPercent: 0,
  });

  const exceeded = getGoalProgressPresentation({
    ...baseGoal,
    current_saved_amount: "12500.00",
    progress_percent: 125.0,
    bar_fill_percent: 100.0,
    progress_status: "exceeded",
  });
  assert.equal(exceeded.statusLabel, "Above target");
  assert.equal(exceeded.percentText, "125.0%");
  assert.equal(exceeded.barWidthPercent, 100);
});
