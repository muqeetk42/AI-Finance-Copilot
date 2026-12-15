import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import React from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import CalculationCard from "@/components/CalculationCard";
import ChatInterface from "@/components/ChatInterface";
import ConversationSidebar from "@/components/ConversationSidebar";
import SafeFormattedText from "@/components/SafeFormattedText";
import { setInMemoryCsrfToken } from "@/lib/auth";
import type { ChatCalculationItemPayload } from "@/types/chat";
import type { DashboardSummaryPayload } from "@/types/dashboard";

function buildDashboardFixture(userId: string): DashboardSummaryPayload {
  return {
    profile: {
      user_id: userId,
      preferred_currency: "USD",
      country_or_jurisdiction: null,
      monthly_income: "6000.00",
      monthly_essential_expenses: "2500.00",
      monthly_other_expenses: "500.00",
      monthly_debt_payments: "0.00",
      existing_liquid_savings: "4000.00",
      risk_preference: null,
      personalization_enabled: true,
      personalization_consent_at: "2026-12-15T00:00:00Z",
      onboarding_status: "completed",
      has_profile_data: true,
      data_use_disclosure: "Disclosure",
      created_at: "2026-12-15T00:00:00Z",
      updated_at: "2026-12-15T00:00:00Z",
    },
    currency: "USD",
    minor_unit_decimals: 2,
    overview: {
      monthly_income: "6000.00",
      monthly_essential_expenses: "2500.00",
      monthly_other_expenses: "500.00",
      monthly_debt_payments: "0.00",
      existing_liquid_savings: "4000.00",
      outgoings_status: "complete",
      missing_outgoing_fields: [],
      total_monthly_outgoings: "3000.00",
      known_monthly_outgoings_subtotal: "3000.00",
      cash_flow_status: "surplus",
      missing_cash_flow_fields: [],
      monthly_surplus_or_deficit: "3000.00",
      visualization: {
        income_bar_percent: 100,
        outgoings_bar_percent: 50,
        surplus_or_deficit_bar_percent: 50,
        essential_share_percent: 83.3,
        other_share_percent: 16.7,
        debt_share_percent: 0,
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
  };
}

describe("CalculationCard & SafeFormattedText", () => {
  it("renders exact KWD 3-decimal precision without binary float loss", () => {
    const kwdLoan: ChatCalculationItemPayload = {
      tool_name: "calculate_loan_emi",
      tool_call_id: "tc-kwd",
      status: "success",
      source: "deterministic_calculator",
      validated_inputs: {
        principal: "10000.000",
        nominal_annual_rate_percent: "6",
        duration_months: 24,
      },
      result: {
        monthly_payment: "443.206",
        total_interest: "636.944",
        total_repayment: "10636.944",
        effective_annual_rate_percent: "6.1678",
        rounded_installment_total_repayment: "10636.944",
        rounded_installment_total_interest: "636.944",
      },
      currency: {
        resolution_status: "resolved",
        provenance: "current_user_message",
        code: "KWD",
        display_label: "KWD",
        symbol: "KD",
        minor_unit_decimals: 3,
        ambiguity_note: null,
      },
      assumptions: ["Fixed monthly installment."],
      rounding_convention: "ROUND_HALF_UP to 0.001",
    };

    render(<CalculationCard calculation={kwdLoan} />);
    expect(screen.getByText("Loan EMI")).toBeInTheDocument();
    expect(screen.getByText("Currency: KWD (3 decimals)")).toBeInTheDocument();
    expect(screen.getByText("KWD 443.206")).toBeInTheDocument();
    expect(screen.getByText("KWD 10,000.000")).toBeInTheDocument();
  });

  it("renders bold, italic, and recognized inline [S#] citations safely", () => {
    const { container } = render(
      <SafeFormattedText
        text="**Broad diversification [S1]** and *lower single-stock risk [S2]* ignore [S99] & <img src=x>."
        recognizedCitationIds={["S1", "S2"]}
      />
    );

    const strongEl = container.querySelector("strong");
    const emEl = container.querySelector("em");
    expect(strongEl).toHaveTextContent("Broad diversification [S1]");
    expect(emEl).toHaveTextContent("lower single-stock risk [S2]");
    expect(container.querySelector("img")).toBeNull();
    expect(screen.getByText(/\[S99\] & <img src=x>/)).toBeInTheDocument();
  });
});

describe("ConversationSidebar interactions", () => {
  it("handles selecting and confirming deletion of a conversation", async () => {
    const onSelect = vi.fn();
    const onDelete = vi.fn(async () => {});
    const user = userEvent.setup();

    render(
      <ConversationSidebar
        currentUser={{ id: "u-1", email: "a@example.com", display_name: "Alice", created_at: "2026-12-15T00:00:00Z" }}
        activeView="chat"
        conversations={[
          {
            id: "conv-a",
            title: "Emergency Plan",
            message_count: 2,
            created_at: "2026-12-15T00:00:00Z",
            updated_at: "2026-12-15T00:00:00Z",
          },
        ]}
        activeConversationId="conv-a"
        isLoading={false}
        isBusy={false}
        isLoggingOut={false}
        isMobileOpen={false}
        isPersonalizationEnabled={false}
        onCloseMobile={vi.fn()}
        onSelectView={vi.fn()}
        onOpenProfileTab={vi.fn()}
        onNewConversation={vi.fn()}
        onSelectConversation={onSelect}
        onRenameConversation={vi.fn(async () => {})}
        onDeleteConversation={onDelete}
        onLogout={vi.fn()}
      />
    );

    await user.click(screen.getByText("Emergency Plan"));
    expect(onSelect).toHaveBeenCalledWith("conv-a");

    await user.click(screen.getByRole("button", { name: "Delete conversation Emergency Plan" }));
    expect(screen.getByText(/Delete .*Emergency Plan/i)).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Confirm" }));
    await waitFor(() => {
      expect(onDelete).toHaveBeenCalledWith("conv-a");
    });
  });
});

describe("ChatInterface full workspace integration", () => {
  beforeEach(() => {
    setInMemoryCsrfToken("csrf-chat-test");
  });

  it("displays personalization notices, handles errors, switches to dashboard, and clears state on account switch", async () => {
    let activeUserKey = "user-a";
    let failNextMessage = false;

    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith("/health")) {
        return new Response(
          JSON.stringify({
            status: "ok",
            llm_provider: "mock",
            llm_connected: false,
            intelligent_routing_enabled: true,
            financial_tools_enabled: true,
            knowledge_retrieval_enabled: true,
            knowledge_retrieval_policy: "development_preview",
          }),
          { status: 200, headers: { "Content-Type": "application/json" } }
        );
      }
      if (url.endsWith("/dashboard")) {
        return new Response(JSON.stringify(buildDashboardFixture(activeUserKey)), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        });
      }
      if (url.endsWith("/conversations") && (!init?.method || init.method === "GET")) {
        return new Response(
          JSON.stringify({
            conversations:
              activeUserKey === "user-a"
                ? [
                    {
                      id: "conv-a1",
                      title: "Alice Existing Thread",
                      message_count: 2,
                      created_at: "2026-12-15T00:00:00Z",
                      updated_at: "2026-12-15T00:00:00Z",
                    },
                  ]
                : [],
          }),
          { status: 200, headers: { "Content-Type": "application/json" } }
        );
      }
      if (url.endsWith("/conversations") && init?.method === "POST") {
        return new Response(
          JSON.stringify({
            id: "conv-new",
            title: "New Chat",
            message_count: 0,
            created_at: "2026-12-15T00:00:00Z",
            updated_at: "2026-12-15T00:00:00Z",
          }),
          { status: 201, headers: { "Content-Type": "application/json" } }
        );
      }
      if (url.includes("/messages") && init?.method === "POST") {
        if (failNextMessage) {
          failNextMessage = false;
          return new Response(
            JSON.stringify({ detail: "Rate limit exceeded." }),
            { status: 429, headers: { "Content-Type": "application/json", "Retry-After": "10" } }
          );
        }
        return new Response(
          JSON.stringify({
            reply: "Your emergency fund target is USD 15,000.00.",
            conversation_id: "conv-new",
            message_id: "msg-1",
            is_mock: false,
            disclaimer: "Educational notice",
            timestamp: "2026-12-15T00:00:00Z",
            provider: "mock",
            calculations: [],
            personalization_used: true,
            personalization_fields_used: ["monthly_essential_expenses", "existing_liquid_savings"],
            personalization_notice: "Used saved USD 2,500.00 essential expenses and USD 4,000.00 savings.",
          }),
          { status: 200, headers: { "Content-Type": "application/json" } }
        );
      }
      return new Response("{}", { status: 404 });
    });
    vi.stubGlobal("fetch", fetchMock);

    const user = userEvent.setup();
    const { rerender } = render(
      <ChatInterface
        currentUser={{ id: "user-a", email: "alice@example.com", display_name: "Alice", created_at: "2026-12-15T00:00:00Z" }}
        onLogout={vi.fn(async () => {})}
        onSessionExpired={vi.fn()}
      />
    );

    await waitFor(() => {
      expect(screen.getByText("Alice Existing Thread")).toBeInTheDocument();
    });

    // Trigger an HTTP 429 request error cleanly.
    failNextMessage = true;
    const composer = screen.getByLabelText("Ask a financial question");
    await user.type(composer, "My emergency fund?");
    await user.click(screen.getByRole("button", { name: "Send" }));

    await waitFor(() => {
      expect(screen.getByRole("alert")).toHaveTextContent(/Suggested retry wait: ~10s/i);
    });

    // Send successfully and verify personalization banner renders cleanly.
    await user.click(screen.getByRole("button", { name: "Send" }));
    await waitFor(() => {
      expect(screen.getByText(/Saved Profile Context Used:/i)).toBeInTheDocument();
      expect(screen.getByText(/Your emergency fund target is USD 15,000.00\./)).toBeInTheDocument();
    });

    // Switch seamlessly to Financial Dashboard via unified navigation.
    const dashboardButtons = screen.getAllByRole("button", { name: /^Dashboard$/i });
    await user.click(dashboardButtons[0]);
    await waitFor(() => {
      expect(screen.getByText("Financial Overview")).toBeInTheDocument();
      expect(screen.getAllByText("USD 6,000.00").length).toBeGreaterThanOrEqual(1);
    });

    // Simulate account switch to User B -> User A state must clear completely!
    activeUserKey = "user-b";
    rerender(
      <ChatInterface
        currentUser={{ id: "user-b", email: "bob@example.com", display_name: "Bob", created_at: "2026-12-15T00:00:00Z" }}
        onLogout={vi.fn(async () => {})}
        onSessionExpired={vi.fn()}
      />
    );

    await waitFor(() => {
      expect(screen.queryByText("Alice Existing Thread")).not.toBeInTheDocument();
      expect(screen.getByText("Welcome to Finance Copilot")).toBeInTheDocument();
    });
  });
});
