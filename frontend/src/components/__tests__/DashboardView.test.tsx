import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import React from "react";
import { describe, expect, it, vi } from "vitest";

import DashboardView from "@/components/DashboardView";
import type { DashboardSummaryPayload } from "@/types/dashboard";

function buildBaseDashboard(
  overrides: Partial<DashboardSummaryPayload> = {}
): DashboardSummaryPayload {
  return {
    profile: {
      user_id: "u-1",
      preferred_currency: "USD",
      country_or_jurisdiction: "United States",
      monthly_income: "7000.00",
      monthly_essential_expenses: "2500.00",
      monthly_other_expenses: "500.00",
      monthly_debt_payments: "400.00",
      existing_liquid_savings: "12000.00",
      risk_preference: "moderate",
      personalization_enabled: true,
      personalization_consent_at: "2026-12-15T00:00:00Z",
      onboarding_status: "completed",
      has_profile_data: true,
      data_use_disclosure: "Disclosure text",
      created_at: "2026-12-15T00:00:00Z",
      updated_at: "2026-12-15T00:00:00Z",
    },
    currency: "USD",
    minor_unit_decimals: 2,
    overview: {
      monthly_income: "7000.00",
      monthly_essential_expenses: "2500.00",
      monthly_other_expenses: "500.00",
      monthly_debt_payments: "400.00",
      existing_liquid_savings: "12000.00",
      outgoings_status: "complete",
      missing_outgoing_fields: [],
      total_monthly_outgoings: "3400.00",
      known_monthly_outgoings_subtotal: "3400.00",
      cash_flow_status: "surplus",
      missing_cash_flow_fields: [],
      monthly_surplus_or_deficit: "3600.00",
      visualization: {
        income_bar_percent: 100,
        outgoings_bar_percent: 48.6,
        surplus_or_deficit_bar_percent: 51.4,
        essential_share_percent: 73.5,
        other_share_percent: 14.7,
        debt_share_percent: 11.8,
        is_single_point_snapshot: true,
      },
    },
    goals: [],
    goals_summary: {
      total_count: 0,
      active_count: 0,
      completed_count: 0,
      currencies_present: [],
      has_multiple_currencies: false,
      has_currency_mismatch_with_profile: false,
    },
    recent_conversations: [],
    total_conversation_count: 0,
    ...overrides,
  };
}

function buildCallbacks() {
  return {
    onRetryLoad: vi.fn(),
    onOpenProfile: vi.fn(),
    onAddGoal: vi.fn(),
    onEditGoal: vi.fn(),
    onDeleteGoal: vi.fn(async () => {}),
    onSkipOnboarding: vi.fn(),
    onOpenChat: vi.fn(),
    onNewConversation: vi.fn(),
    onSelectConversation: vi.fn(),
    onOpenMobileMenu: vi.fn(),
  };
}

describe("DashboardView component", () => {
  it("renders loading and error retry states honestly", async () => {
    const callbacks = buildCallbacks();
    const { rerender } = render(
      <DashboardView
        dashboard={null}
        isLoading={true}
        errorMessage={null}
        isUpdatingOnboarding={false}
        {...callbacks}
      />
    );
    expect(screen.getByText(/Loading Financial Dashboard/i)).toBeInTheDocument();

    rerender(
      <DashboardView
        dashboard={null}
        isLoading={false}
        errorMessage="Backend connection failed."
        isUpdatingOnboarding={false}
        {...callbacks}
      />
    );
    expect(screen.getByRole("alert")).toHaveTextContent("Backend connection failed.");
    await userEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(callbacks.onRetryLoad).toHaveBeenCalledTimes(1);
  });

  it("renders empty and incomplete profiles without fabricating zero values", () => {
    const callbacks = buildCallbacks();
    const incompleteDash = buildBaseDashboard({
      currency: null,
      profile: {
        ...buildBaseDashboard().profile,
        preferred_currency: null,
        monthly_income: "5000.00",
        monthly_essential_expenses: null,
        monthly_other_expenses: null,
        monthly_debt_payments: null,
        existing_liquid_savings: null,
        has_profile_data: false,
        onboarding_status: "not_started",
      },
      overview: {
        monthly_income: "5000.00",
        monthly_essential_expenses: null,
        monthly_other_expenses: null,
        monthly_debt_payments: null,
        existing_liquid_savings: null,
        outgoings_status: "missing",
        missing_outgoing_fields: [
          "monthly_essential_expenses",
          "monthly_other_expenses",
          "monthly_debt_payments",
        ],
        total_monthly_outgoings: null,
        known_monthly_outgoings_subtotal: null,
        cash_flow_status: "incomplete",
        missing_cash_flow_fields: [
          "monthly_essential_expenses",
          "monthly_other_expenses",
          "monthly_debt_payments",
        ],
        monthly_surplus_or_deficit: null,
        visualization: {
          income_bar_percent: 100,
          outgoings_bar_percent: null,
          surplus_or_deficit_bar_percent: null,
          essential_share_percent: null,
          other_share_percent: null,
          debt_share_percent: null,
          is_single_point_snapshot: true,
        },
      },
    });

    render(
      <DashboardView
        dashboard={incompleteDash}
        isLoading={false}
        errorMessage={null}
        isUpdatingOnboarding={false}
        {...callbacks}
      />
    );

    expect(screen.getByText("No Financial Baseline Saved Yet")).toBeInTheDocument();
    expect(screen.getAllByText("Not provided").length).toBeGreaterThanOrEqual(3);
    expect(screen.getAllByText(/Incomplete/i).length).toBeGreaterThanOrEqual(2);
    expect(screen.getByRole("button", { name: "Skip for Now" })).toBeInTheDocument();
  });

  it("renders populated surplus, negative deficit, goal progress, and recent threads", async () => {
    const callbacks = buildCallbacks();
    const user = userEvent.setup();
    const dash = buildBaseDashboard({
      overview: {
        ...buildBaseDashboard().overview,
        cash_flow_status: "deficit",
        monthly_surplus_or_deficit: "-250.00",
      },
      goals: [
        {
          id: "goal-1",
          user_id: "u-1",
          name: "Emergency Buffer",
          category: "emergency_fund",
          target_amount: "15000.00",
          currency: "USD",
          current_saved_amount: "4500.00",
          target_date: "2027-06-01",
          status: "active",
          created_at: "2026-12-15T00:00:00Z",
          updated_at: "2026-12-15T00:00:00Z",
          remaining_amount: "10500.00",
          surplus_above_target: null,
          progress_percent: 30.0,
          bar_fill_percent: 30.0,
          progress_status: "in_progress",
          currency_matches_profile: true,
        },
        {
          id: "goal-2",
          user_id: "u-1",
          name: "Tokyo Fund",
          category: "travel",
          target_amount: "100000",
          currency: "JPY",
          current_saved_amount: "120000",
          target_date: null,
          status: "completed",
          created_at: "2026-12-15T00:00:00Z",
          updated_at: "2026-12-15T00:00:00Z",
          remaining_amount: "0",
          surplus_above_target: "20000",
          progress_percent: 120.0,
          bar_fill_percent: 100.0,
          progress_status: "exceeded",
          currency_matches_profile: false,
        },
      ],
      goals_summary: {
        total_count: 2,
        active_count: 1,
        completed_count: 1,
        currencies_present: ["JPY", "USD"],
        has_multiple_currencies: true,
        has_currency_mismatch_with_profile: true,
      },
      recent_conversations: [
        {
          id: "conv-1",
          title: "Retirement Planning Q&A",
          message_count: 4,
          created_at: "2026-12-15T00:00:00Z",
          updated_at: "2026-12-15T01:00:00Z",
        },
      ],
      total_conversation_count: 1,
    });

    render(
      <DashboardView
        dashboard={dash}
        isLoading={false}
        errorMessage={null}
        isUpdatingOnboarding={false}
        {...callbacks}
      />
    );

    expect(screen.getAllByText(/USD -250.00/).length).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByText(/Monthly Deficit/).length).toBeGreaterThanOrEqual(1);
    expect(screen.getByText(/Multiple Currencies Present:/i)).toBeInTheDocument();
    expect(screen.getByText("Emergency Buffer")).toBeInTheDocument();
    expect(screen.getByText(/In progress \(30\.0%\)/)).toBeInTheDocument();
    expect(screen.getByText("Tokyo Fund")).toBeInTheDocument();
    expect(screen.getByText(/Above target \(120\.0%\)/)).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Reopen" }));
    expect(callbacks.onSelectConversation).toHaveBeenCalledWith("conv-1");
  });
});
