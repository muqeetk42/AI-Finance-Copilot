import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import React from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import ProfileGoalsModal from "@/components/ProfileGoalsModal";
import { setInMemoryCsrfToken } from "@/lib/auth";
import type { FinancialGoalPayload, FinancialProfilePayload } from "@/types/profile";

function buildProfile(
  overrides: Partial<FinancialProfilePayload> = {}
): FinancialProfilePayload {
  return {
    user_id: "user-1",
    preferred_currency: "USD",
    country_or_jurisdiction: "United States",
    monthly_income: "6000.00",
    monthly_essential_expenses: "2200.00",
    monthly_other_expenses: "400.00",
    monthly_debt_payments: "300.00",
    existing_liquid_savings: "9000.00",
    risk_preference: "moderate",
    personalization_enabled: false,
    personalization_consent_at: null,
    onboarding_status: "completed",
    has_profile_data: true,
    data_use_disclosure: "Local PostgreSQL storage; minimal non-PII may be sent to Groq.",
    created_at: "2026-12-15T00:00:00Z",
    updated_at: "2026-12-15T00:00:00Z",
    ...overrides,
  };
}

function buildGoal(
  overrides: Partial<FinancialGoalPayload> = {}
): FinancialGoalPayload {
  return {
    id: "goal-1",
    user_id: "user-1",
    name: "Emergency Buffer",
    category: "emergency_fund",
    target_amount: "15000.00",
    currency: "USD",
    current_saved_amount: "5000.00",
    target_date: "2027-12-31",
    status: "active",
    created_at: "2026-12-15T00:00:00Z",
    updated_at: "2026-12-15T00:00:00Z",
    ...overrides,
  };
}

describe("ProfileGoalsModal component", () => {
  beforeEach(() => {
    setInMemoryCsrfToken("csrf-modal-test");
  });

  it("updates profile with consent, clears profile, and renders privacy disclosures", async () => {
    const onProfileUpdated = vi.fn();
    const fetchMock = vi.fn(async (_input: RequestInfo | URL, init?: RequestInit) => {
      if (init?.method === "PUT") {
        const body = JSON.parse(String(init.body));
        return new Response(
          JSON.stringify(
            buildProfile({
              monthly_income: body.monthly_income,
              personalization_enabled: body.personalization_enabled,
            })
          ),
          { status: 200, headers: { "Content-Type": "application/json" } }
        );
      }
      if (init?.method === "DELETE") {
        return new Response(
          JSON.stringify(
            buildProfile({
              preferred_currency: null,
              monthly_income: null,
              personalization_enabled: false,
              has_profile_data: false,
            })
          ),
          { status: 200, headers: { "Content-Type": "application/json" } }
        );
      }
      return new Response("{}", { status: 404 });
    });
    vi.stubGlobal("fetch", fetchMock);

    const user = userEvent.setup();
    render(
      <ProfileGoalsModal
        isOpen={true}
        initialTab="profile"
        profile={buildProfile()}
        goals={[]}
        onClose={vi.fn()}
        onProfileUpdated={onProfileUpdated}
        onGoalsUpdated={vi.fn()}
        onSessionExpired={vi.fn()}
      />
    );

    expect(screen.getByText(/Privacy & External AI Notice/i)).toBeInTheDocument();

    const incomeInput = screen.getByLabelText("Monthly Income (Blank = Unknown)");
    await user.clear(incomeInput);
    await user.type(incomeInput, "7200.00");

    const consentCheckbox = screen.getByRole("checkbox");
    await user.click(consentCheckbox);
    await user.click(screen.getByRole("button", { name: "Save Profile" }));

    await waitFor(() => {
      expect(onProfileUpdated).toHaveBeenCalledTimes(1);
      expect(screen.getByRole("status")).toHaveTextContent(/enabled scoped personalization/i);
    });

    await user.click(screen.getByRole("button", { name: "Clear Profile" }));
    await waitFor(() => {
      expect(onProfileUpdated).toHaveBeenCalledTimes(2);
      expect(screen.getByRole("status")).toHaveTextContent(/Cleared all saved profile figures/i);
    });
  });

  it("manages financial goals and renders Account Settings tab with logout", async () => {
    const onGoalsUpdated = vi.fn();
    const onLogout = vi.fn();
    const existingGoal = buildGoal();

    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith("/goals") && init?.method === "POST") {
        const body = JSON.parse(String(init.body));
        return new Response(
          JSON.stringify(
            buildGoal({
              id: "goal-2",
              name: body.name,
              target_amount: body.target_amount,
              current_saved_amount: body.current_saved_amount,
            })
          ),
          { status: 201, headers: { "Content-Type": "application/json" } }
        );
      }
      if (url.includes("/goals/") && init?.method === "DELETE") {
        return new Response(null, { status: 204 });
      }
      return new Response("{}", { status: 404 });
    });
    vi.stubGlobal("fetch", fetchMock);

    const user = userEvent.setup();
    render(
      <ProfileGoalsModal
        isOpen={true}
        initialTab="goals"
        currentUser={{
          id: "user-1",
          email: "alice@example.com",
          display_name: "Alice Morgan",
          created_at: "2026-12-15T00:00:00Z",
        }}
        conversationCount={3}
        profile={buildProfile({ personalization_enabled: true })}
        goals={[existingGoal]}
        onClose={vi.fn()}
        onProfileUpdated={vi.fn()}
        onGoalsUpdated={onGoalsUpdated}
        onLogout={onLogout}
        onSessionExpired={vi.fn()}
      />
    );

    await user.type(screen.getByLabelText("Goal Name"), "Home Down Payment");
    await user.type(screen.getByLabelText("Target Amount"), "50000.00");
    await user.click(screen.getByRole("button", { name: "Add Goal" }));

    await waitFor(() => {
      expect(onGoalsUpdated).toHaveBeenCalledWith(
        expect.arrayContaining([expect.objectContaining({ name: "Home Down Payment" })])
      );
    });

    await user.click(screen.getByRole("tab", { name: "Account Settings" }));
    expect(screen.getByText("Alice Morgan")).toBeInTheDocument();
    expect(screen.getByText("alice@example.com")).toBeInTheDocument();
    expect(screen.getByText(/3 conversations/i)).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Log out" }));
    expect(onLogout).toHaveBeenCalledTimes(1);
  });

  it("preserves active Goals tab across parent goal refreshes and supports export and account deletion", async () => {
    const onAccountDeleted = vi.fn();
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith("/goals") && init?.method === "POST") {
        const body = JSON.parse(String(init.body));
        return new Response(
          JSON.stringify(
            buildGoal({
              id: "goal-new",
              name: body.name,
              target_amount: body.target_amount,
              current_saved_amount: body.current_saved_amount,
            })
          ),
          { status: 201, headers: { "Content-Type": "application/json" } }
        );
      }
      if (url.endsWith("/account/export") && init?.method === "GET") {
        return new Response(
          JSON.stringify({
            exported_at: "2026-12-15T18:00:00Z",
            privacy_notice: "Credential-free export.",
            retention_and_external_ai_notice: "Backups follow retention schedule.",
            account: {
              id: "user-1",
              email: "alice@example.com",
              display_name: "Alice Morgan",
              created_at: "2026-12-15T00:00:00Z",
            },
            financial_profile: buildProfile(),
            financial_goals: [buildGoal()],
            conversations: [],
          }),
          { status: 200, headers: { "Content-Type": "application/json" } }
        );
      }
      if (url.endsWith("/account/delete") && init?.method === "POST") {
        const body = JSON.parse(String(init.body));
        if (body.password !== "correct passphrase") {
          return new Response(
            JSON.stringify({ detail: "Current password verification failed." }),
            { status: 401, headers: { "Content-Type": "application/json" } }
          );
        }
        return new Response(
          JSON.stringify({
            deleted: true,
            message: "Account deleted.",
            backup_and_external_ai_notice: "Backups expire per retention policy.",
          }),
          { status: 200, headers: { "Content-Type": "application/json" } }
        );
      }
      return new Response("{}", { status: 404 });
    });
    vi.stubGlobal("fetch", fetchMock);

    // Stateful wrapper simulating ChatInterface updating `goals` prop after goal save.
    function StatefulModalHarness(): React.JSX.Element {
      const [goalsState, setGoalsState] = React.useState<FinancialGoalPayload[]>([buildGoal()]);
      return (
        <ProfileGoalsModal
          isOpen={true}
          initialTab="profile"
          currentUser={{
            id: "user-1",
            email: "alice@example.com",
            display_name: "Alice Morgan",
            created_at: "2026-12-15T00:00:00Z",
          }}
          conversationCount={2}
          profile={buildProfile()}
          goals={goalsState}
          onClose={vi.fn()}
          onProfileUpdated={vi.fn()}
          onGoalsUpdated={(updated) => setGoalsState(updated)}
          onAccountDeleted={onAccountDeleted}
          onSessionExpired={vi.fn()}
        />
      );
    }

    const user = userEvent.setup();
    render(<StatefulModalHarness />);

    // Switch from Profile -> Financial Goals, add a goal, and verify active tab DOES NOT reset!
    await user.click(screen.getByRole("tab", { name: /Financial Goals/i }));
    await user.type(screen.getByLabelText("Goal Name"), "Tuition Reserve");
    await user.type(screen.getByLabelText("Target Amount"), "12000.00");
    await user.click(screen.getByRole("button", { name: "Add Goal" }));

    await waitFor(() => {
      expect(screen.getByRole("tab", { name: /Financial Goals \(2\)/i })).toHaveAttribute(
        "aria-selected",
        "true"
      );
      expect(screen.getByRole("status")).toHaveTextContent(/Created goal "Tuition Reserve"/i);
    });

    // Switch to Account Settings: verify JSON export & reauthenticated account deletion.
    await user.click(screen.getByRole("tab", { name: "Account Settings" }));
    expect(screen.getByText(/Privacy & Data Handling Summary/i)).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Export My Data (JSON)" }));
    await waitFor(() => {
      expect(screen.getByRole("status")).toHaveTextContent(/Exported your profile/i);
    });

    await user.click(screen.getByRole("button", { name: "Delete Account…" }));
    await user.type(
      screen.getByLabelText("Current Password (Reauthentication Required)"),
      "wrong password"
    );
    await user.type(
      screen.getByLabelText("Type DELETE MY ACCOUNT to confirm"),
      "DELETE MY ACCOUNT"
    );
    await user.click(screen.getByRole("button", { name: "Confirm Permanent Deletion" }));

    await waitFor(() => {
      expect(screen.getByRole("alert")).toHaveTextContent(/Current password verification failed/i);
    });
    expect(onAccountDeleted).not.toHaveBeenCalled();

    const pwInput = screen.getByLabelText("Current Password (Reauthentication Required)");
    await user.clear(pwInput);
    await user.type(pwInput, "correct passphrase");
    await user.click(screen.getByRole("button", { name: "Confirm Permanent Deletion" }));

    await waitFor(() => {
      expect(onAccountDeleted).toHaveBeenCalledTimes(1);
    });
  });
});
