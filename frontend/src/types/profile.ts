/**
 * TypeScript contracts for Phase 6.2 financial profiles, onboarding state, and goals.
 * Synchronized with `backend/app/schemas/profile.py`.
 */

export type RiskPreference = "conservative" | "moderate" | "growth";
export type OnboardingStatus = "not_started" | "completed" | "skipped";
export type GoalCategory =
  | "emergency_fund"
  | "education"
  | "home_purchase"
  | "retirement"
  | "debt_payoff"
  | "travel"
  | "major_purchase"
  | "other";
export type GoalStatus = "active" | "paused" | "completed" | "archived";

export interface FinancialProfilePayload {
  user_id: string;
  preferred_currency: string | null;
  country_or_jurisdiction: string | null;
  monthly_income: string | null;
  monthly_essential_expenses: string | null;
  monthly_other_expenses: string | null;
  monthly_debt_payments: string | null;
  existing_liquid_savings: string | null;
  risk_preference: RiskPreference | null;
  personalization_enabled: boolean;
  personalization_consent_at: string | null;
  onboarding_status: OnboardingStatus;
  has_profile_data: boolean;
  data_use_disclosure: string;
  created_at: string | null;
  updated_at: string | null;
}

export interface FinancialProfileUpdatePayload {
  preferred_currency?: string | null;
  country_or_jurisdiction?: string | null;
  monthly_income?: string | null;
  monthly_essential_expenses?: string | null;
  monthly_other_expenses?: string | null;
  monthly_debt_payments?: string | null;
  existing_liquid_savings?: string | null;
  risk_preference?: RiskPreference | null;
  personalization_enabled?: boolean;
  onboarding_status?: OnboardingStatus;
}

export interface FinancialGoalPayload {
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
}

export interface FinancialGoalCreatePayload {
  name: string;
  category: GoalCategory;
  target_amount: string;
  currency: string;
  current_saved_amount: string | null;
  target_date: string | null;
  status?: GoalStatus;
}

export interface FinancialGoalUpdatePayload {
  name?: string;
  category?: GoalCategory;
  target_amount?: string;
  currency?: string;
  current_saved_amount?: string | null;
  target_date?: string | null;
  status?: GoalStatus;
}

export interface FinancialGoalListResponse {
  goals: FinancialGoalPayload[];
}
