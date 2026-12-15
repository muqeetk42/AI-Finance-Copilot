/**
 * TypeScript contracts for the Phase 6.3 deterministic Financial Dashboard (`GET /dashboard`).
 * Synchronized with `backend/app/schemas/dashboard.py`.
 */

import type { ConversationSummaryPayload } from "./conversations";
import type { FinancialProfilePayload, GoalCategory, GoalStatus } from "./profile";

export type OutgoingsStatus = "complete" | "partial" | "missing";
export type CashFlowStatus = "surplus" | "balanced" | "deficit" | "incomplete";
export type GoalProgressStatus =
  | "unknown"
  | "not_started"
  | "in_progress"
  | "achieved"
  | "exceeded";

export interface DashboardCashFlowVisualizationPayload {
  income_bar_percent: number | null;
  outgoings_bar_percent: number | null;
  surplus_or_deficit_bar_percent: number | null;
  essential_share_percent: number | null;
  other_share_percent: number | null;
  debt_share_percent: number | null;
  is_single_point_snapshot: true;
}

export interface DashboardOverviewPayload {
  monthly_income: string | null;
  monthly_essential_expenses: string | null;
  monthly_other_expenses: string | null;
  monthly_debt_payments: string | null;
  existing_liquid_savings: string | null;

  outgoings_status: OutgoingsStatus;
  missing_outgoing_fields: string[];
  total_monthly_outgoings: string | null;
  known_monthly_outgoings_subtotal: string | null;

  cash_flow_status: CashFlowStatus;
  missing_cash_flow_fields: string[];
  monthly_surplus_or_deficit: string | null;

  visualization: DashboardCashFlowVisualizationPayload;
}

export interface DashboardGoalItemPayload {
  id: string;
  user_id: string;
  name: string;
  category: GoalCategory;
  target_amount: string;
  currency: string;
  current_saved_amount: string | null;
  target_date: string | null;
  status: GoalStatus;
  created_at: string;
  updated_at: string;

  remaining_amount: string | null;
  surplus_above_target: string | null;
  progress_percent: number | null;
  bar_fill_percent: number | null;
  progress_status: GoalProgressStatus;
  currency_matches_profile: boolean | null;
}

export interface DashboardGoalsSummaryPayload {
  total_count: number;
  active_count: number;
  completed_count: number;
  currencies_present: string[];
  has_multiple_currencies: boolean;
  has_currency_mismatch_with_profile: boolean;
}

export interface DashboardSummaryPayload {
  profile: FinancialProfilePayload;
  currency: string | null;
  minor_unit_decimals: number;
  overview: DashboardOverviewPayload;
  goals: DashboardGoalItemPayload[];
  goals_summary: DashboardGoalsSummaryPayload;
  recent_conversations: ConversationSummaryPayload[];
  total_conversation_count: number;
}
