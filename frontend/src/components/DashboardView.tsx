"use client";

/**
 * Deterministic Financial Dashboard view backed by `GET /dashboard` (Phase 6.3).
 *
 * Strictly renders PostgreSQL-persisted profile values, goals, and recent conversations:
 * - Unknown (`null`) figures remain `"Not provided"` / `"Incomplete"` (never 0).
 * - Debt payments are displayed separately and never double-counted.
 * - General liquid savings are never auto-allocated to individual goal progress.
 * - Uses a lightweight accessible SVG visualization without large charting dependencies.
 */

import React, { useState } from "react";

import {
  describeCashFlowSnapshot,
  formatDashboardAmount,
  formatMissingFieldList,
  getCashFlowBadge,
  getGoalProgressPresentation,
} from "@/lib/dashboard";
import { formatGoalCategoryLabel } from "@/lib/profile";
import type { ConversationSummaryPayload } from "@/types/conversations";
import type {
  DashboardGoalItemPayload,
  DashboardSummaryPayload,
} from "@/types/dashboard";
import styles from "./DashboardView.module.css";

interface DashboardViewProps {
  dashboard: DashboardSummaryPayload | null;
  isLoading: boolean;
  errorMessage: string | null;
  isUpdatingOnboarding: boolean;
  onRetryLoad: () => void;
  onOpenProfile: () => void;
  onAddGoal: () => void;
  onEditGoal: (goalId: string) => void;
  onDeleteGoal: (goal: DashboardGoalItemPayload) => Promise<void>;
  onSkipOnboarding: () => void;
  onOpenChat: () => void;
  onNewConversation: () => void;
  onSelectConversation: (conversationId: string) => void;
  onOpenMobileMenu: () => void;
}

function formatShortDate(isoValue: string): string {
  const parsed = new Date(isoValue);
  if (Number.isNaN(parsed.getTime())) {
    return "";
  }
  return parsed.toLocaleDateString(undefined, {
    month: "short",
    day: "numeric",
    year: "numeric",
  });
}

export default function DashboardView({
  dashboard,
  isLoading,
  errorMessage,
  isUpdatingOnboarding,
  onRetryLoad,
  onOpenProfile,
  onAddGoal,
  onEditGoal,
  onDeleteGoal,
  onSkipOnboarding,
  onOpenChat,
  onNewConversation,
  onSelectConversation,
  onOpenMobileMenu,
}: DashboardViewProps): React.JSX.Element {
  const [confirmDeleteGoalId, setConfirmDeleteGoalId] = useState<string | null>(null);
  const [deletingGoalId, setDeletingGoalId] = useState<string | null>(null);
  const [goalActionError, setGoalActionError] = useState<string | null>(null);

  async function handleConfirmDeleteGoal(goal: DashboardGoalItemPayload): Promise<void> {
    setGoalActionError(null);
    setDeletingGoalId(goal.id);
    try {
      await onDeleteGoal(goal);
      setConfirmDeleteGoalId(null);
    } catch (caught: unknown) {
      setGoalActionError(
        caught instanceof Error ? caught.message : "Could not delete goal."
      );
    } finally {
      setDeletingGoalId(null);
    }
  }

  if (isLoading && dashboard === null) {
    return (
      <section className={styles.dashboardCard} aria-label="Financial Dashboard">
        <div className={styles.stateBox} role="status" aria-live="polite">
          <h2 className={styles.stateTitle}>Loading Financial Dashboard…</h2>
          <p className={styles.stateBody}>
            Retrieving your PostgreSQL-backed financial profile, goals, and conversations.
          </p>
        </div>
      </section>
    );
  }

  if (errorMessage && dashboard === null) {
    return (
      <section className={styles.dashboardCard} aria-label="Financial Dashboard">
        <div className={styles.errorBox} role="alert">
          <h2 className={styles.stateTitle}>Unable to Load Dashboard</h2>
          <p className={styles.stateBody}>{errorMessage}</p>
          <div className={styles.stateActions}>
            <button type="button" className={styles.goldButton} onClick={onRetryLoad}>
              Retry
            </button>
            <button type="button" className={styles.secondaryButton} onClick={onOpenChat}>
              Open AI Chat
            </button>
          </div>
        </div>
      </section>
    );
  }

  const summary = dashboard;
  const profile = summary?.profile ?? null;
  const overview = summary?.overview ?? null;
  const currency = summary?.currency ?? null;
  const goals = summary?.goals ?? [];
  const goalsSummary = summary?.goals_summary ?? null;
  const recentConversations: readonly ConversationSummaryPayload[] =
    summary?.recent_conversations ?? [];

  const cashFlowBadge = overview
    ? getCashFlowBadge(overview.cash_flow_status)
    : getCashFlowBadge("incomplete");

  const showOnboarding =
    profile !== null && profile.onboarding_status === "not_started";
  const hasAnyFinancialBaseline = Boolean(profile?.has_profile_data);
  const vizDescription =
    overview !== null ? describeCashFlowSnapshot(overview, currency) : "";

  const incomeWidthPct = overview?.visualization.income_bar_percent ?? 0;
  const outgoingsWidthPct = overview?.visualization.outgoings_bar_percent ?? 0;
  const netWidthPct = overview?.visualization.surplus_or_deficit_bar_percent ?? 0;
  const hasAnyVizData =
    overview !== null &&
    (overview.visualization.income_bar_percent !== null ||
      overview.visualization.outgoings_bar_percent !== null);

  return (
    <section className={styles.dashboardCard} aria-label="Financial Dashboard">
      <header className={styles.header}>
        <div className={styles.headerTitleBlock}>
          <div className={styles.headerTitleRow}>
            <button
              type="button"
              className={styles.mobileMenuBtn}
              onClick={onOpenMobileMenu}
              aria-label="Open navigation menu"
            >
              Menu
            </button>
            <h2 className={styles.pageHeading}>Financial Overview</h2>
          </div>
          <p className={styles.pageSubheading}>
            Deterministic PostgreSQL baseline snapshot · zero external AI calls used
          </p>
        </div>

        <div className={styles.headerControls}>
          <span className={styles.statusChip}>
            Currency: {currency || "Neutral"}
          </span>
          <span
            className={`${styles.statusChip} ${
              profile?.personalization_enabled ? styles.statusChipGold : ""
            }`}
          >
            {profile?.personalization_enabled
              ? "★ Personalization On"
              : "○ Personalization Off"}
          </span>
          <button
            type="button"
            className={styles.secondaryButton}
            onClick={onOpenProfile}
          >
            Edit Profile
          </button>
          <button
            type="button"
            className={styles.secondaryButton}
            onClick={onAddGoal}
          >
            + Add Goal
          </button>
          <button
            type="button"
            className={styles.goldButton}
            onClick={onOpenChat}
          >
            Open AI Chat
          </button>
        </div>
      </header>

      <div className={styles.scrollBody}>
        {errorMessage && (
          <div className={styles.inlineWarning} role="alert">
            <span>{errorMessage}</span>
            <button type="button" className={styles.miniActionBtn} onClick={onRetryLoad}>
              Refresh
            </button>
          </div>
        )}

        {showOnboarding && (
          <div
            className={styles.onboardingCard}
            role="region"
            aria-label="Optional financial setup"
          >
            <div>
              <strong>Optional Financial Setup:</strong> Add your monthly income,
              expenses, liquid savings, or goals for personalized insights—or skip and
              use AI Chat immediately.
            </div>
            <div className={styles.onboardingActions}>
              <button
                type="button"
                className={styles.goldButton}
                onClick={onOpenProfile}
              >
                Complete Profile
              </button>
              <button
                type="button"
                className={styles.secondaryButton}
                onClick={onSkipOnboarding}
                disabled={isUpdatingOnboarding}
              >
                {isUpdatingOnboarding ? "Skipping…" : "Skip for Now"}
              </button>
            </div>
          </div>
        )}

        {!hasAnyFinancialBaseline && (
          <div className={styles.emptyProfileBanner} role="note">
            <h3 className={styles.emptyBannerTitle}>No Financial Baseline Saved Yet</h3>
            <p className={styles.emptyBannerText}>
              Unknown fields stay blank rather than defaulting to zero. Save your monthly
              figures whenever you are ready, or jump directly into AI Chat for
              calculators and financial education.
            </p>
            <div className={styles.stateActions}>
              <button type="button" className={styles.goldButton} onClick={onOpenProfile}>
                Set Up Financial Profile
              </button>
              <button type="button" className={styles.secondaryButton} onClick={onOpenChat}>
                Ask AI Chat First
              </button>
            </div>
          </div>
        )}

        {/* 1. Primary Monthly Overview Cards */}
        <section aria-label="Monthly Financial Metrics">
          <div className={styles.kpiGrid}>
            <article className={styles.kpiCard}>
              <span className={styles.kpiLabel}>Monthly Income</span>
              <span className={styles.kpiValue}>
                {formatDashboardAmount(overview?.monthly_income, currency)}
              </span>
              <span className={styles.kpiFootnote}>
                {overview?.monthly_income !== null && overview?.monthly_income !== undefined
                  ? "Net / take-home saved baseline"
                  : "Optional · leave blank if unknown"}
              </span>
            </article>

            <article className={styles.kpiCard}>
              <span className={styles.kpiLabel}>Total Monthly Outgoings</span>
              <span className={styles.kpiValue}>
                {overview?.outgoings_status === "complete"
                  ? formatDashboardAmount(overview.total_monthly_outgoings, currency)
                  : overview?.outgoings_status === "partial"
                    ? "Incomplete"
                    : "Not provided"}
              </span>
              <span className={styles.kpiFootnote}>
                {overview?.outgoings_status === "complete"
                  ? "Essential + Other + Debt (no double-counting)"
                  : overview?.outgoings_status === "partial"
                    ? `Known subtotal: ${formatDashboardAmount(overview.known_monthly_outgoings_subtotal, currency)} · Missing: ${formatMissingFieldList(overview.missing_outgoing_fields)}`
                    : "Add essential, other, and debt payments"}
              </span>
            </article>

            <article
              className={`${styles.kpiCard} ${
                overview?.cash_flow_status === "deficit" ? styles.kpiCardDanger : ""
              }`}
            >
              <div className={styles.kpiHeaderRow}>
                <span className={styles.kpiLabel}>Monthly Surplus / Deficit</span>
                <span
                  className={`${styles.cashFlowBadge} ${
                    cashFlowBadge.tone === "danger"
                      ? styles.badgeDanger
                      : cashFlowBadge.tone === "gold"
                        ? styles.badgeGold
                        : styles.badgeNeutral
                  }`}
                >
                  {cashFlowBadge.glyph} {cashFlowBadge.label}
                </span>
              </div>
              <span
                className={`${styles.kpiValue} ${
                  overview?.cash_flow_status === "deficit"
                    ? styles.valueDanger
                    : overview?.cash_flow_status === "surplus"
                      ? styles.valueGold
                      : ""
                }`}
              >
                {overview?.cash_flow_status === "incomplete"
                  ? "Incomplete"
                  : formatDashboardAmount(overview?.monthly_surplus_or_deficit, currency)}
              </span>
              <span className={styles.kpiFootnote}>
                {overview?.cash_flow_status === "incomplete" &&
                overview.missing_cash_flow_fields.length > 0
                  ? `Needs: ${formatMissingFieldList(overview.missing_cash_flow_fields)}`
                  : "Income minus total monthly outgoings"}
              </span>
            </article>

            <article className={styles.kpiCard}>
              <span className={styles.kpiLabel}>Existing Liquid Savings</span>
              <span className={`${styles.kpiValue} ${styles.valueGold}`}>
                {formatDashboardAmount(overview?.existing_liquid_savings, currency)}
              </span>
              <span className={styles.kpiFootnote}>
                Unallocated reserve (not auto-assigned to goals)
              </span>
            </article>
          </div>
        </section>

        {/* 2. Monthly Outgoing Breakdown & Cash-Flow Visualization */}
        <div className={styles.splitGrid}>
          <section className={styles.panelCard} aria-label="Monthly Cash-Flow Snapshot">
            <div className={styles.panelHeader}>
              <h3 className={styles.panelTitle}>Monthly Cash-Flow Snapshot</h3>
              <span className={styles.panelMeta}>Exact Decimal comparison</span>
            </div>

            {!hasAnyVizData ? (
              <p className={styles.emptyPanelText}>
                Add your monthly income or expense categories in{" "}
                <button
                  type="button"
                  className={styles.inlineLinkBtn}
                  onClick={onOpenProfile}
                >
                  Financial Profile
                </button>{" "}
                to view the cash-flow comparison.
              </p>
            ) : (
              <div className={styles.chartWrapper}>
                <svg
                  className={styles.cashFlowSvg}
                  viewBox="0 0 460 132"
                  role="img"
                  aria-label={vizDescription}
                >
                  <title>{vizDescription}</title>

                  {/* Row 1: Monthly Income */}
                  <text x="0" y="20" className={styles.svgLabel}>
                    Monthly Income
                  </text>
                  <text x="460" y="20" textAnchor="end" className={styles.svgValue}>
                    {formatDashboardAmount(overview?.monthly_income, currency)}
                  </text>
                  <rect x="0" y="28" width="460" height="12" rx="6" fill="#181818" />
                  {overview?.visualization.income_bar_percent !== null && (
                    <rect
                      x="0"
                      y="28"
                      width={Math.max(4, (460 * incomeWidthPct) / 100)}
                      height="12"
                      rx="6"
                      fill="#C9B68E"
                    />
                  )}

                  {/* Row 2: Total Outgoings (Complete or Known Partial) */}
                  <text x="0" y="64" className={styles.svgLabel}>
                    {overview?.outgoings_status === "partial"
                      ? "Known Outgoings (Partial)"
                      : "Total Outgoings"}
                  </text>
                  <text x="460" y="64" textAnchor="end" className={styles.svgValue}>
                    {overview?.outgoings_status === "complete"
                      ? formatDashboardAmount(overview.total_monthly_outgoings, currency)
                      : overview?.outgoings_status === "partial"
                        ? formatDashboardAmount(
                            overview.known_monthly_outgoings_subtotal,
                            currency
                          )
                        : "Not provided"}
                  </text>
                  <rect x="0" y="72" width="460" height="12" rx="6" fill="#181818" />
                  {overview?.visualization.outgoings_bar_percent !== null && (
                    <rect
                      x="0"
                      y="72"
                      width={Math.max(4, (460 * outgoingsWidthPct) / 100)}
                      height="12"
                      rx="6"
                      fill="#8C7956"
                    />
                  )}

                  {/* Row 3: Net Surplus / Deficit */}
                  <text x="0" y="108" className={styles.svgLabel}>
                    {overview?.cash_flow_status === "deficit"
                      ? "Monthly Deficit"
                      : "Monthly Surplus / Net"}
                  </text>
                  <text x="460" y="108" textAnchor="end" className={styles.svgValue}>
                    {overview?.cash_flow_status === "incomplete"
                      ? "Incomplete"
                      : formatDashboardAmount(overview?.monthly_surplus_or_deficit, currency)}
                  </text>
                  <rect x="0" y="116" width="460" height="12" rx="6" fill="#181818" />
                  {overview?.visualization.surplus_or_deficit_bar_percent !== null && (
                    <rect
                      x="0"
                      y="116"
                      width={Math.max(4, (460 * netWidthPct) / 100)}
                      height="12"
                      rx="6"
                      fill={
                        overview?.cash_flow_status === "deficit"
                          ? "#EF4444"
                          : overview?.cash_flow_status === "surplus"
                            ? "#E3C98A"
                            : "#858585"
                      }
                    />
                  )}
                </svg>
                <p className={styles.chartCaption}>
                  Single-point snapshot computed directly from saved profile inputs (no
                  historical trends implied).
                </p>
              </div>
            )}
          </section>

          <section className={styles.panelCard} aria-label="Monthly Outgoing Breakdown">
            <div className={styles.panelHeader}>
              <h3 className={styles.panelTitle}>Outgoings Breakdown</h3>
              <span className={styles.panelMeta}>Non-overlapping categories</span>
            </div>
            <dl className={styles.breakdownList}>
              <div className={styles.breakdownRow}>
                <dt className={styles.breakdownTerm}>Essential Monthly Expenses</dt>
                <dd className={styles.breakdownVal}>
                  <span>
                    {formatDashboardAmount(overview?.monthly_essential_expenses, currency)}
                  </span>
                  {overview?.visualization.essential_share_percent !== null && (
                    <span className={styles.sharePill}>
                      {overview?.visualization.essential_share_percent.toFixed(1)}%
                    </span>
                  )}
                </dd>
              </div>
              <div className={styles.breakdownRow}>
                <dt className={styles.breakdownTerm}>Other Monthly Expenses</dt>
                <dd className={styles.breakdownVal}>
                  <span>
                    {formatDashboardAmount(overview?.monthly_other_expenses, currency)}
                  </span>
                  {overview?.visualization.other_share_percent !== null && (
                    <span className={styles.sharePill}>
                      {overview?.visualization.other_share_percent.toFixed(1)}%
                    </span>
                  )}
                </dd>
              </div>
              <div className={styles.breakdownRow}>
                <dt className={styles.breakdownTerm}>
                  Monthly Debt Payments (Separate)
                </dt>
                <dd className={styles.breakdownVal}>
                  <span>
                    {formatDashboardAmount(overview?.monthly_debt_payments, currency)}
                  </span>
                  {overview?.visualization.debt_share_percent !== null && (
                    <span className={styles.sharePill}>
                      {overview?.visualization.debt_share_percent.toFixed(1)}%
                    </span>
                  )}
                </dd>
              </div>
            </dl>
            <p className={styles.breakdownNote}>
              {profile?.country_or_jurisdiction
                ? `Explicit jurisdiction: ${profile.country_or_jurisdiction}`
                : "Jurisdiction not set (currency never implies tax jurisdiction)"}
              {profile?.risk_preference ? ` · Risk comfort: ${profile.risk_preference}` : ""}
            </p>
          </section>
        </div>

        {/* 3. Financial Goals Progress Section */}
        <section className={styles.panelCard} aria-label="Saved Financial Goals">
          <div className={styles.panelHeader}>
            <div>
              <h3 className={styles.panelTitle}>
                Financial Goals ({goalsSummary?.total_count ?? goals.length})
              </h3>
              <p className={styles.panelMeta}>
                Tracked strictly against each goal&apos;s explicitly saved amount
              </p>
            </div>
            <button type="button" className={styles.secondaryButton} onClick={onAddGoal}>
              + New Goal
            </button>
          </div>

          {(goalsSummary?.has_multiple_currencies ||
            goalsSummary?.has_currency_mismatch_with_profile) && (
            <div className={styles.currencyNoteBanner} role="note">
              <strong>Multiple Currencies Present:</strong> Goals spanning{" "}
              {goalsSummary.currencies_present.join(", ")} are displayed individually without
              cross-currency conversion or combined totals.
            </div>
          )}

          {goalActionError && (
            <div className={styles.inlineWarning} role="alert">
              {goalActionError}
            </div>
          )}

          {goals.length === 0 ? (
            <p className={styles.emptyPanelText}>
              No financial goals added yet. Add a target savings, debt payoff, or
              education goal to track explicit progress.
            </p>
          ) : (
            <div className={styles.goalsGrid}>
              {goals.map((goal) => {
                const progress = getGoalProgressPresentation(goal);
                const isConfirmingDelete = confirmDeleteGoalId === goal.id;
                const isDeletingThis = deletingGoalId === goal.id;

                return (
                  <article key={goal.id} className={styles.goalCard}>
                    <div className={styles.goalTopRow}>
                      <div>
                        <h4 className={styles.goalTitle}>{goal.name}</h4>
                        <span className={styles.goalMetaText}>
                          {formatGoalCategoryLabel(goal.category)} · {goal.status}
                          {goal.target_date ? ` · Target ${goal.target_date}` : ""}
                        </span>
                      </div>
                      <span
                        className={`${styles.goalBadge} ${
                          progress.tone === "gold" ? styles.badgeGold : styles.badgeNeutral
                        }`}
                      >
                        {progress.glyph} {progress.statusLabel} ({progress.percentText})
                      </span>
                    </div>

                    <div className={styles.goalAmountsRow}>
                      <span>
                        Saved:{" "}
                        <strong>
                          {goal.current_saved_amount !== null
                            ? formatDashboardAmount(goal.current_saved_amount, goal.currency)
                            : "Unknown"}
                        </strong>
                      </span>
                      <span>
                        Target:{" "}
                        <strong>
                          {formatDashboardAmount(goal.target_amount, goal.currency)}
                        </strong>
                      </span>
                    </div>

                    <div
                      className={styles.progressTrack}
                      role="progressbar"
                      aria-label={`${goal.name} progress`}
                      aria-valuemin={0}
                      aria-valuemax={100}
                      aria-valuenow={Math.round(progress.barWidthPercent)}
                    >
                      <div
                        className={styles.progressFill}
                        style={{ width: `${progress.barWidthPercent}%` }}
                      />
                    </div>

                    <div className={styles.goalBottomRow}>
                      <span className={styles.goalMetaText}>
                        {goal.progress_status === "unknown"
                          ? "Enter current saved amount to calculate progress"
                          : goal.surplus_above_target
                            ? `Surplus above target: ${formatDashboardAmount(goal.surplus_above_target, goal.currency)}`
                            : `Remaining: ${formatDashboardAmount(goal.remaining_amount, goal.currency)}`}
                      </span>
                      <div className={styles.goalActions}>
                        {isConfirmingDelete ? (
                          <>
                            <button
                              type="button"
                              className={styles.miniDangerBtn}
                              disabled={isDeletingThis}
                              onClick={() => void handleConfirmDeleteGoal(goal)}
                            >
                              {isDeletingThis ? "Deleting…" : "Confirm"}
                            </button>
                            <button
                              type="button"
                              className={styles.miniActionBtn}
                              disabled={isDeletingThis}
                              onClick={() => setConfirmDeleteGoalId(null)}
                            >
                              Cancel
                            </button>
                          </>
                        ) : (
                          <>
                            <button
                              type="button"
                              className={styles.miniActionBtn}
                              onClick={() => onEditGoal(goal.id)}
                            >
                              Edit
                            </button>
                            <button
                              type="button"
                              className={styles.miniDangerBtn}
                              onClick={() => setConfirmDeleteGoalId(goal.id)}
                            >
                              Delete
                            </button>
                          </>
                        )}
                      </div>
                    </div>
                  </article>
                );
              })}
            </div>
          )}
        </section>

        {/* 4. Recent Conversations Section */}
        <section className={styles.panelCard} aria-label="Recent Conversations">
          <div className={styles.panelHeader}>
            <div>
              <h3 className={styles.panelTitle}>
                Recent Conversations ({summary?.total_conversation_count ?? recentConversations.length})
              </h3>
              <p className={styles.panelMeta}>Reopen a saved thread or start a fresh chat</p>
            </div>
            <button
              type="button"
              className={styles.goldButton}
              onClick={onNewConversation}
            >
              + New Chat
            </button>
          </div>

          {recentConversations.length === 0 ? (
            <p className={styles.emptyPanelText}>
              No saved conversations yet. Start a new AI Chat to run calculators or explore
              grounded educational answers.
            </p>
          ) : (
            <ul className={styles.recentConvList}>
              {recentConversations.map((conv) => (
                <li key={conv.id} className={styles.recentConvItem}>
                  <div className={styles.recentConvInfo}>
                    <strong className={styles.recentConvTitle}>{conv.title}</strong>
                    <span className={styles.goalMetaText}>
                      {conv.message_count === 1
                        ? "1 message"
                        : `${conv.message_count} messages`}{" "}
                      · Updated {formatShortDate(conv.updated_at)}
                    </span>
                  </div>
                  <button
                    type="button"
                    className={styles.secondaryButton}
                    onClick={() => onSelectConversation(conv.id)}
                  >
                    Reopen
                  </button>
                </li>
              ))}
            </ul>
          )}
        </section>
      </div>
    </section>
  );
}
