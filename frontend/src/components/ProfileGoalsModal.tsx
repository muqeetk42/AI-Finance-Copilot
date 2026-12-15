"use client";

/**
 * Accessible Financial Profile, Consent, Financial Goals, and Account Settings dialog (Phase 6.3).
 *
 * Guarantees:
 * - Keeps expense categories non-overlapping (expenses exclude debt payments).
 * - Preserves blank fields as SQL NULL (unknown) rather than defaulting to zero.
 * - Explains PostgreSQL local storage and external Groq inference boundaries transparently.
 * - Restores keyboard focus cleanly to the triggering element on close.
 */

import React, { FormEvent, useEffect, useRef, useState } from "react";

import {
  clearFinancialProfile,
  createFinancialGoal,
  deleteAccount,
  deleteFinancialGoal,
  exportAccountData,
  updateFinancialGoal,
  updateFinancialProfile,
} from "@/lib/api";
import {
  containsRestrictedIdentifierText,
  formatGoalCategoryLabel,
  getCurrencyMinorUnitDecimals,
  GOAL_CATEGORY_OPTIONS,
  GOAL_STATUS_OPTIONS,
  RISK_PREFERENCE_OPTIONS,
  SUPPORTED_CURRENCY_OPTIONS,
  validateMonetaryFieldInput,
} from "@/lib/profile";
import type { AuthUser } from "@/types/auth";
import type {
  FinancialGoalPayload,
  FinancialProfilePayload,
  GoalCategory,
  GoalStatus,
  RiskPreference,
} from "@/types/profile";
import styles from "./ProfileGoalsModal.module.css";

interface ProfileGoalsModalProps {
  isOpen: boolean;
  initialTab?: "profile" | "goals" | "account";
  initialGoalId?: string | null;
  currentUser?: AuthUser | null;
  conversationCount?: number;
  profile: FinancialProfilePayload | null;
  goals: readonly FinancialGoalPayload[];
  onClose: () => void;
  onProfileUpdated: (updated: FinancialProfilePayload) => void;
  onGoalsUpdated: (updated: FinancialGoalPayload[]) => void;
  onLogout?: () => void;
  onAccountDeleted?: () => void;
  onSessionExpired: () => void;
}

function formatPrecisionHint(minorDecimals: number, currencyCode: string | null): string {
  const unitExample = minorDecimals === 0 ? "1" : minorDecimals === 3 ? "0.001" : "0.01";
  const prefix = currencyCode ? `${currencyCode}: ` : "Default: ";
  const plural = minorDecimals === 1 ? "decimal" : "decimals";
  return `${prefix}up to ${minorDecimals} ${plural} (${unitExample}), plain digits only.`;
}

export default function ProfileGoalsModal({
  isOpen,
  initialTab = "profile",
  initialGoalId = null,
  currentUser = null,
  conversationCount = 0,
  profile,
  goals,
  onClose,
  onProfileUpdated,
  onGoalsUpdated,
  onLogout,
  onAccountDeleted,
  onSessionExpired,
}: ProfileGoalsModalProps): React.JSX.Element | null {
  const [activeTab, setActiveTab] = useState<"profile" | "goals" | "account">(initialTab);

  // Financial Profile Form State
  const [preferredCurrency, setPreferredCurrency] = useState<string>("");
  const [countryOrJurisdiction, setCountryOrJurisdiction] = useState<string>("");
  const [monthlyIncome, setMonthlyIncome] = useState<string>("");
  const [monthlyEssentialExpenses, setMonthlyEssentialExpenses] = useState<string>("");
  const [monthlyOtherExpenses, setMonthlyOtherExpenses] = useState<string>("");
  const [monthlyDebtPayments, setMonthlyDebtPayments] = useState<string>("");
  const [existingLiquidSavings, setExistingLiquidSavings] = useState<string>("");
  const [riskPreference, setRiskPreference] = useState<string>("");
  const [personalizationEnabled, setPersonalizationEnabled] = useState<boolean>(false);

  const [profileSaving, setProfileSaving] = useState<boolean>(false);
  const [profileError, setProfileError] = useState<string | null>(null);
  const [profileStatusMsg, setProfileStatusMsg] = useState<string | null>(null);

  // Financial Goal Form State (create or edit)
  const [editingGoalId, setEditingGoalId] = useState<string | null>(null);
  const [goalName, setGoalName] = useState<string>("");
  const [goalCategory, setGoalCategory] = useState<GoalCategory>("emergency_fund");
  const [goalCurrency, setGoalCurrency] = useState<string>("USD");
  const [goalTargetAmount, setGoalTargetAmount] = useState<string>("");
  const [goalCurrentSaved, setGoalCurrentSaved] = useState<string>("");
  const [goalTargetDate, setGoalTargetDate] = useState<string>("");
  const [goalStatus, setGoalStatus] = useState<GoalStatus>("active");

  const [goalSaving, setGoalSaving] = useState<boolean>(false);
  const [goalError, setGoalError] = useState<string | null>(null);
  const [goalStatusMsg, setGoalStatusMsg] = useState<string | null>(null);

  // Account Privacy, Export, and Deletion State (Phase 7)
  const [isExportingData, setIsExportingData] = useState<boolean>(false);
  const [accountStatusMsg, setAccountStatusMsg] = useState<string | null>(null);
  const [accountErrorMsg, setAccountErrorMsg] = useState<string | null>(null);
  const [showDeleteAccountForm, setShowDeleteAccountForm] = useState<boolean>(false);
  const [deletePassword, setDeletePassword] = useState<string>("");
  const [deleteConfirmationText, setDeleteConfirmationText] = useState<string>("");
  const [isDeletingAccount, setIsDeletingAccount] = useState<boolean>(false);

  const closeButtonRef = useRef<HTMLButtonElement | null>(null);
  const previouslyFocusedRef = useRef<HTMLElement | null>(null);
  const wasOpenRef = useRef<boolean>(false);
  const latestProfileRef = useRef<FinancialProfilePayload | null>(profile);
  const latestGoalsRef = useRef<readonly FinancialGoalPayload[]>(goals);
  latestProfileRef.current = profile;
  latestGoalsRef.current = goals;

  // Capture trigger focus once when opening and restore cleanly when closing.
  useEffect(() => {
    if (!isOpen) {
      return;
    }
    previouslyFocusedRef.current =
      document.activeElement instanceof HTMLElement ? document.activeElement : null;
    closeButtonRef.current?.focus();
    return () => {
      previouslyFocusedRef.current?.focus();
    };
  }, [isOpen]);

  // Initialize active tab and modal form fields ONLY on modal open or explicit target change,
  // preserving the active tab and feedback banners across parent `profile`/`goals` refreshes.
  useEffect(() => {
    if (!isOpen) {
      wasOpenRef.current = false;
      return;
    }

    const currentProfile = latestProfileRef.current;
    const currentGoals = latestGoalsRef.current;
    const isFreshOpen = !wasOpenRef.current;
    wasOpenRef.current = true;

    setActiveTab(initialTab);
    if (isFreshOpen) {
      setPreferredCurrency(currentProfile?.preferred_currency ?? "");
      setCountryOrJurisdiction(currentProfile?.country_or_jurisdiction ?? "");
      setMonthlyIncome(currentProfile?.monthly_income ?? "");
      setMonthlyEssentialExpenses(currentProfile?.monthly_essential_expenses ?? "");
      setMonthlyOtherExpenses(currentProfile?.monthly_other_expenses ?? "");
      setMonthlyDebtPayments(currentProfile?.monthly_debt_payments ?? "");
      setExistingLiquidSavings(currentProfile?.existing_liquid_savings ?? "");
      setRiskPreference(currentProfile?.risk_preference ?? "");
      setPersonalizationEnabled(Boolean(currentProfile?.personalization_enabled));
      setProfileError(null);
      setProfileStatusMsg(null);
      setAccountErrorMsg(null);
      setAccountStatusMsg(null);
      setShowDeleteAccountForm(false);
      setDeletePassword("");
      setDeleteConfirmationText("");
    }

    if (initialGoalId) {
      const targetGoal = currentGoals.find((item) => item.id === initialGoalId);
      if (targetGoal) {
        setEditingGoalId(targetGoal.id);
        setGoalName(targetGoal.name);
        setGoalCategory(targetGoal.category);
        setGoalCurrency(targetGoal.currency);
        setGoalTargetAmount(targetGoal.target_amount);
        setGoalCurrentSaved(targetGoal.current_saved_amount ?? "");
        setGoalTargetDate(targetGoal.target_date ?? "");
        setGoalStatus(targetGoal.status);
      }
      setGoalError(null);
      setGoalStatusMsg(null);
    } else if (isFreshOpen) {
      setEditingGoalId(null);
      setGoalName("");
      setGoalCategory("emergency_fund");
      setGoalCurrency(currentProfile?.preferred_currency || "USD");
      setGoalTargetAmount("");
      setGoalCurrentSaved("");
      setGoalTargetDate("");
      setGoalStatus("active");
      setGoalError(null);
      setGoalStatusMsg(null);
    }
  }, [isOpen, initialTab, initialGoalId]);

  useEffect(() => {
    if (!isOpen) {
      return;
    }
    const handleKey = (event: KeyboardEvent): void => {
      if (event.key === "Escape") {
        onClose();
      }
    };
    window.addEventListener("keydown", handleKey);
    return () => window.removeEventListener("keydown", handleKey);
  }, [isOpen, onClose]);

  if (!isOpen) {
    return null;
  }

  function resetGoalForm(): void {
    setEditingGoalId(null);
    setGoalName("");
    setGoalCategory("emergency_fund");
    setGoalCurrency(preferredCurrency || profile?.preferred_currency || "USD");
    setGoalTargetAmount("");
    setGoalCurrentSaved("");
    setGoalTargetDate("");
    setGoalStatus("active");
    setGoalError(null);
  }

  async function handleSaveProfile(event: FormEvent<HTMLFormElement>): Promise<void> {
    event.preventDefault();
    setProfileError(null);
    setProfileStatusMsg(null);

    if (containsRestrictedIdentifierText(countryOrJurisdiction)) {
      setProfileError(
        "Jurisdiction must not contain bank account numbers, payment card numbers, or government IDs."
      );
      return;
    }

    const currencyValue = preferredCurrency.trim() || null;
    const minorDecimals = getCurrencyMinorUnitDecimals(currencyValue);

    const parsedIncome = validateMonetaryFieldInput(
      monthlyIncome,
      "Monthly income",
      minorDecimals
    );
    const parsedEssential = validateMonetaryFieldInput(
      monthlyEssentialExpenses,
      "Monthly essential expenses",
      minorDecimals
    );
    const parsedOther = validateMonetaryFieldInput(
      monthlyOtherExpenses,
      "Monthly other expenses",
      minorDecimals
    );
    const parsedDebt = validateMonetaryFieldInput(
      monthlyDebtPayments,
      "Monthly debt payments",
      minorDecimals
    );
    const parsedSavings = validateMonetaryFieldInput(
      existingLiquidSavings,
      "Existing liquid savings",
      minorDecimals
    );

    const firstValidationError =
      parsedIncome.error ||
      parsedEssential.error ||
      parsedOther.error ||
      parsedDebt.error ||
      parsedSavings.error;
    if (firstValidationError) {
      setProfileError(firstValidationError);
      return;
    }

    setProfileSaving(true);
    try {
      const updated = await updateFinancialProfile({
        preferred_currency: currencyValue,
        country_or_jurisdiction: countryOrJurisdiction.trim() || null,
        monthly_income: parsedIncome.value,
        monthly_essential_expenses: parsedEssential.value,
        monthly_other_expenses: parsedOther.value,
        monthly_debt_payments: parsedDebt.value,
        existing_liquid_savings: parsedSavings.value,
        risk_preference: (riskPreference.trim() || null) as RiskPreference | null,
        personalization_enabled: personalizationEnabled,
        onboarding_status: "completed",
      });
      onProfileUpdated(updated);
      setProfileStatusMsg(
        updated.personalization_enabled
          ? "Saved financial profile and enabled scoped personalization."
          : "Saved financial profile (personalization remains disabled)."
      );
    } catch (caught: unknown) {
      if (caught instanceof Error && caught.name === "AuthenticationRequiredError") {
        onSessionExpired();
        return;
      }
      setProfileError(
        caught instanceof Error ? caught.message : "Failed to save financial profile."
      );
    } finally {
      setProfileSaving(false);
    }
  }

  async function handleClearProfile(): Promise<void> {
    setProfileError(null);
    setProfileStatusMsg(null);
    setProfileSaving(true);
    try {
      const cleared = await clearFinancialProfile();
      onProfileUpdated(cleared);
      setPreferredCurrency("");
      setCountryOrJurisdiction("");
      setMonthlyIncome("");
      setMonthlyEssentialExpenses("");
      setMonthlyOtherExpenses("");
      setMonthlyDebtPayments("");
      setExistingLiquidSavings("");
      setRiskPreference("");
      setPersonalizationEnabled(false);
      setProfileStatusMsg("Cleared all saved profile figures and disabled personalization.");
    } catch (caught: unknown) {
      if (caught instanceof Error && caught.name === "AuthenticationRequiredError") {
        onSessionExpired();
        return;
      }
      setProfileError(
        caught instanceof Error ? caught.message : "Failed to clear financial profile."
      );
    } finally {
      setProfileSaving(false);
    }
  }

  async function handleSaveGoal(event: FormEvent<HTMLFormElement>): Promise<void> {
    event.preventDefault();
    setGoalError(null);
    setGoalStatusMsg(null);

    const cleanedName = goalName.trim();
    if (!cleanedName) {
      setGoalError("Goal name is required.");
      return;
    }
    if (containsRestrictedIdentifierText(cleanedName)) {
      setGoalError(
        "Goal name must not contain bank account numbers, payment card numbers, or government IDs."
      );
      return;
    }

    const minorDecimals = getCurrencyMinorUnitDecimals(goalCurrency);
    const parsedTarget = validateMonetaryFieldInput(
      goalTargetAmount,
      "Target amount",
      minorDecimals,
      { required: true, positiveOnly: true }
    );
    const parsedSaved = validateMonetaryFieldInput(
      goalCurrentSaved,
      "Current saved amount",
      minorDecimals
    );

    if (parsedTarget.error || !parsedTarget.value) {
      setGoalError(parsedTarget.error || "Target amount is required.");
      return;
    }
    if (parsedSaved.error) {
      setGoalError(parsedSaved.error);
      return;
    }

    setGoalSaving(true);
    try {
      if (editingGoalId) {
        const updatedGoal = await updateFinancialGoal(editingGoalId, {
          name: cleanedName,
          category: goalCategory,
          currency: goalCurrency,
          target_amount: parsedTarget.value,
          current_saved_amount: parsedSaved.value,
          target_date: goalTargetDate.trim() || null,
          status: goalStatus,
        });
        onGoalsUpdated(
          goals.map((item) => (item.id === updatedGoal.id ? updatedGoal : item))
        );
        resetGoalForm();
        setGoalStatusMsg(`Updated goal "${updatedGoal.name}".`);
      } else {
        const createdGoal = await createFinancialGoal({
          name: cleanedName,
          category: goalCategory,
          currency: goalCurrency,
          target_amount: parsedTarget.value,
          current_saved_amount: parsedSaved.value,
          target_date: goalTargetDate.trim() || null,
          status: goalStatus,
        });
        onGoalsUpdated([createdGoal, ...goals]);
        resetGoalForm();
        setGoalStatusMsg(`Created goal "${createdGoal.name}".`);
      }
    } catch (caught: unknown) {
      if (caught instanceof Error && caught.name === "AuthenticationRequiredError") {
        onSessionExpired();
        return;
      }
      setGoalError(
        caught instanceof Error ? caught.message : "Failed to save financial goal."
      );
    } finally {
      setGoalSaving(false);
    }
  }

  async function handleDeleteGoalClick(goal: FinancialGoalPayload): Promise<void> {
    setGoalError(null);
    setGoalStatusMsg(null);
    setGoalSaving(true);
    try {
      await deleteFinancialGoal(goal.id);
      onGoalsUpdated(goals.filter((item) => item.id !== goal.id));
      if (editingGoalId === goal.id) {
        resetGoalForm();
      }
      setGoalStatusMsg(`Deleted goal "${goal.name}".`);
    } catch (caught: unknown) {
      if (caught instanceof Error && caught.name === "AuthenticationRequiredError") {
        onSessionExpired();
        return;
      }
      setGoalError(
        caught instanceof Error ? caught.message : "Failed to delete financial goal."
      );
    } finally {
      setGoalSaving(false);
    }
  }

  function startEditGoal(goal: FinancialGoalPayload): void {
    setEditingGoalId(goal.id);
    setGoalName(goal.name);
    setGoalCategory(goal.category);
    setGoalCurrency(goal.currency);
    setGoalTargetAmount(goal.target_amount);
    setGoalCurrentSaved(goal.current_saved_amount ?? "");
    setGoalTargetDate(goal.target_date ?? "");
    setGoalStatus(goal.status);
    setGoalError(null);
    setGoalStatusMsg(null);
  }

  async function handleExportMyData(): Promise<void> {
    if (isExportingData) {
      return;
    }
    setAccountErrorMsg(null);
    setAccountStatusMsg(null);
    setIsExportingData(true);
    try {
      const exportPayload = await exportAccountData();
      const serialized = JSON.stringify(exportPayload, null, 2);
      if (typeof window !== "undefined" && typeof URL.createObjectURL === "function") {
        const blob = new Blob([serialized], { type: "application/json" });
        const downloadUrl = URL.createObjectURL(blob);
        const anchor = document.createElement("a");
        anchor.href = downloadUrl;
        anchor.download = "finance-copilot-account-export.json";
        document.body.appendChild(anchor);
        anchor.click();
        anchor.remove();
        URL.revokeObjectURL(downloadUrl);
      }
      setAccountStatusMsg(
        `Exported your profile, ${exportPayload.financial_goals.length} goal(s), and ${exportPayload.conversations.length} conversation(s) as JSON (excluding credentials and session hashes).`
      );
    } catch (caught: unknown) {
      if (caught instanceof Error && caught.name === "AuthenticationRequiredError") {
        onSessionExpired();
        return;
      }
      setAccountErrorMsg(
        caught instanceof Error ? caught.message : "Failed to export account data."
      );
    } finally {
      setIsExportingData(false);
    }
  }

  async function handleDeleteMyAccount(event: FormEvent<HTMLFormElement>): Promise<void> {
    event.preventDefault();
    if (isDeletingAccount) {
      return;
    }
    setAccountErrorMsg(null);
    setAccountStatusMsg(null);

    if (!deletePassword.trim()) {
      setAccountErrorMsg("Please enter your current password to confirm account deletion.");
      return;
    }
    if (deleteConfirmationText.trim().toUpperCase() !== "DELETE MY ACCOUNT") {
      setAccountErrorMsg('Please type "DELETE MY ACCOUNT" exactly to confirm.');
      return;
    }

    setIsDeletingAccount(true);
    try {
      await deleteAccount({
        password: deletePassword,
        confirmation_text: deleteConfirmationText.trim(),
      });
      setDeletePassword("");
      setDeleteConfirmationText("");
      if (onAccountDeleted) {
        onAccountDeleted();
      } else {
        onSessionExpired();
      }
    } catch (caught: unknown) {
      if (caught instanceof Error && caught.name === "AuthenticationRequiredError") {
        onSessionExpired();
        return;
      }
      setAccountErrorMsg(
        caught instanceof Error ? caught.message : "Unable to delete account."
      );
    } finally {
      setIsDeletingAccount(false);
    }
  }

  const profileDecimals = getCurrencyMinorUnitDecimals(preferredCurrency.trim() || null);
  const goalDecimals = getCurrencyMinorUnitDecimals(goalCurrency);

  return (
    <div
      className={styles.modalBackdrop}
      role="dialog"
      aria-modal="true"
      aria-labelledby="profile-goals-dialog-title"
    >
      <div className={styles.modalCard}>
        <header className={styles.modalHeader}>
          <div>
            <h2 id="profile-goals-dialog-title" className={styles.modalTitle}>
              Profile, Goals &amp; Account Settings
            </h2>
            <p className={styles.modalSubtitle}>
              Optional PostgreSQL-backed account baseline · blank fields remain unknown.
            </p>
          </div>
          <button
            ref={closeButtonRef}
            type="button"
            className={styles.closeButton}
            onClick={onClose}
            aria-label="Close Financial Profile, Goals, and Account Settings dialog"
          >
            Close
          </button>
        </header>

        <div className={styles.tabBar} role="tablist" aria-label="Settings sections">
          <button
            type="button"
            role="tab"
            aria-selected={activeTab === "profile"}
            className={`${styles.tabButton} ${
              activeTab === "profile" ? styles.tabButtonActive : ""
            }`}
            onClick={() => setActiveTab("profile")}
          >
            Financial Profile
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={activeTab === "goals"}
            className={`${styles.tabButton} ${
              activeTab === "goals" ? styles.tabButtonActive : ""
            }`}
            onClick={() => setActiveTab("goals")}
          >
            Financial Goals ({goals.length})
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={activeTab === "account"}
            className={`${styles.tabButton} ${
              activeTab === "account" ? styles.tabButtonActive : ""
            }`}
            onClick={() => setActiveTab("account")}
          >
            Account Settings
          </button>
        </div>

        <div className={styles.modalBody}>
          {activeTab === "profile" ? (
            <form className={styles.formStack} onSubmit={(e) => void handleSaveProfile(e)}>
              <div className={styles.disclosureBox} role="note">
                <strong>Privacy &amp; External AI Notice:</strong>{" "}
                {profile?.data_use_disclosure ||
                  "Optional profile figures are stored in the local PostgreSQL database during development. Essential and other expenses exclude debt payments so debt is never double-counted. When personalization is enabled, relevant non-PII financial context may be sent to the external Groq AI inference provider. Never enter bank credentials, card numbers, or government IDs."}
                <p className={styles.unitHintText}>
                  <strong>Input Units:</strong>{" "}
                  {formatPrecisionHint(profileDecimals, preferredCurrency.trim() || null)}
                </p>
              </div>

              {profileError && (
                <div className={styles.errorAlert} role="alert">
                  {profileError}
                </div>
              )}
              {profileStatusMsg && (
                <div className={styles.successAlert} role="status">
                  {profileStatusMsg}
                </div>
              )}

              <div className={styles.gridTwoCol}>
                <div className={styles.fieldGroup}>
                  <label htmlFor="profile-currency" className={styles.fieldLabel}>
                    Preferred Currency (Optional)
                  </label>
                  <select
                    id="profile-currency"
                    className={styles.inputControl}
                    value={preferredCurrency}
                    onChange={(e) => setPreferredCurrency(e.target.value)}
                  >
                    <option value="">Unspecified (currency-neutral)</option>
                    {SUPPORTED_CURRENCY_OPTIONS.map((opt) => (
                      <option key={opt.code} value={opt.code}>
                        {opt.label}
                      </option>
                    ))}
                  </select>
                </div>

                <div className={styles.fieldGroup}>
                  <label htmlFor="profile-jurisdiction" className={styles.fieldLabel}>
                    Country / Jurisdiction (Explicitly Optional)
                  </label>
                  <input
                    id="profile-jurisdiction"
                    type="text"
                    className={styles.inputControl}
                    placeholder="e.g., United States or India (optional)"
                    value={countryOrJurisdiction}
                    onChange={(e) => setCountryOrJurisdiction(e.target.value)}
                    maxLength={64}
                  />
                </div>

                <div className={styles.fieldGroup}>
                  <label htmlFor="profile-income" className={styles.fieldLabel}>
                    Monthly Income (Blank = Unknown)
                  </label>
                  <input
                    id="profile-income"
                    type="text"
                    inputMode="decimal"
                    className={styles.inputControl}
                    placeholder="Unknown (leave blank if unsure)"
                    value={monthlyIncome}
                    onChange={(e) => setMonthlyIncome(e.target.value)}
                  />
                </div>

                <div className={styles.fieldGroup}>
                  <label htmlFor="profile-essential" className={styles.fieldLabel}>
                    Monthly Essential Expenses (Excluding Debt)
                  </label>
                  <input
                    id="profile-essential"
                    type="text"
                    inputMode="decimal"
                    className={styles.inputControl}
                    placeholder="Rent, groceries, utilities (no debt)"
                    value={monthlyEssentialExpenses}
                    onChange={(e) => setMonthlyEssentialExpenses(e.target.value)}
                  />
                </div>

                <div className={styles.fieldGroup}>
                  <label htmlFor="profile-other" className={styles.fieldLabel}>
                    Monthly Other Expenses (Excluding Debt)
                  </label>
                  <input
                    id="profile-other"
                    type="text"
                    inputMode="decimal"
                    className={styles.inputControl}
                    placeholder="Discretionary spending (enter 0 if none)"
                    value={monthlyOtherExpenses}
                    onChange={(e) => setMonthlyOtherExpenses(e.target.value)}
                  />
                </div>

                <div className={styles.fieldGroup}>
                  <label htmlFor="profile-debt" className={styles.fieldLabel}>
                    Monthly Debt Payments (Tracked Separately)
                  </label>
                  <input
                    id="profile-debt"
                    type="text"
                    inputMode="decimal"
                    className={styles.inputControl}
                    placeholder="Loans/credit payments (enter 0 if none)"
                    value={monthlyDebtPayments}
                    onChange={(e) => setMonthlyDebtPayments(e.target.value)}
                  />
                </div>

                <div className={styles.fieldGroup}>
                  <label htmlFor="profile-savings" className={styles.fieldLabel}>
                    Existing Liquid Savings
                  </label>
                  <input
                    id="profile-savings"
                    type="text"
                    inputMode="decimal"
                    className={styles.inputControl}
                    placeholder="Cash reserve (blank = unknown)"
                    value={existingLiquidSavings}
                    onChange={(e) => setExistingLiquidSavings(e.target.value)}
                  />
                </div>

                <div className={styles.fieldGroup}>
                  <label htmlFor="profile-risk" className={styles.fieldLabel}>
                    Educational Risk Comfort (Not a Guarantee)
                  </label>
                  <select
                    id="profile-risk"
                    className={styles.inputControl}
                    value={riskPreference}
                    onChange={(e) => setRiskPreference(e.target.value)}
                  >
                    <option value="">Not specified</option>
                    {RISK_PREFERENCE_OPTIONS.map((opt) => (
                      <option key={opt.value} value={opt.value}>
                        {opt.label}
                      </option>
                    ))}
                  </select>
                </div>
              </div>

              <label className={styles.consentRow} htmlFor="profile-consent-toggle">
                <input
                  id="profile-consent-toggle"
                  type="checkbox"
                  checked={personalizationEnabled}
                  onChange={(e) => setPersonalizationEnabled(e.target.checked)}
                />
                <span>
                  Allow Finance Copilot to use relevant saved profile/goal values during chat
                  (minimal non-PII financial context only may be sent to Groq when answering
                  personalized questions; explicit numbers in my message always override).
                </span>
              </label>

              <div className={styles.modalActions}>
                <button
                  type="button"
                  className={styles.dangerButton}
                  onClick={() => void handleClearProfile()}
                  disabled={profileSaving}
                >
                  Clear Profile
                </button>
                <button
                  type="submit"
                  className={styles.primaryButton}
                  disabled={profileSaving}
                >
                  {profileSaving ? "Saving…" : "Save Profile"}
                </button>
              </div>
            </form>
          ) : activeTab === "goals" ? (
            <div className={styles.goalsLayout}>
              {goalError && (
                <div className={styles.errorAlert} role="alert">
                  {goalError}
                </div>
              )}
              {goalStatusMsg && (
                <div className={styles.successAlert} role="status">
                  {goalStatusMsg}
                </div>
              )}

              <form className={styles.goalFormBox} onSubmit={(e) => void handleSaveGoal(e)}>
                <div className={styles.goalFormHeadingRow}>
                  <h3 className={styles.sectionSubheading}>
                    {editingGoalId ? "Edit Financial Goal" : "Add New Financial Goal"}
                  </h3>
                  <span className={styles.unitHintInline}>
                    {formatPrecisionHint(goalDecimals, goalCurrency)}
                  </span>
                </div>

                <div className={styles.gridTwoCol}>
                  <div className={styles.fieldGroup}>
                    <label htmlFor="goal-name" className={styles.fieldLabel}>
                      Goal Name
                    </label>
                    <input
                      id="goal-name"
                      type="text"
                      className={styles.inputControl}
                      placeholder="e.g., Emergency Buffer or College Tuition"
                      value={goalName}
                      onChange={(e) => setGoalName(e.target.value)}
                      maxLength={120}
                      required
                    />
                  </div>

                  <div className={styles.fieldGroup}>
                    <label htmlFor="goal-category" className={styles.fieldLabel}>
                      Category
                    </label>
                    <select
                      id="goal-category"
                      className={styles.inputControl}
                      value={goalCategory}
                      onChange={(e) => setGoalCategory(e.target.value as GoalCategory)}
                    >
                      {GOAL_CATEGORY_OPTIONS.map((opt) => (
                        <option key={opt.value} value={opt.value}>
                          {opt.label}
                        </option>
                      ))}
                    </select>
                  </div>

                  <div className={styles.fieldGroup}>
                    <label htmlFor="goal-currency" className={styles.fieldLabel}>
                      Currency
                    </label>
                    <select
                      id="goal-currency"
                      className={styles.inputControl}
                      value={goalCurrency}
                      onChange={(e) => setGoalCurrency(e.target.value)}
                    >
                      {SUPPORTED_CURRENCY_OPTIONS.map((opt) => (
                        <option key={opt.code} value={opt.code}>
                          {opt.code}
                        </option>
                      ))}
                    </select>
                  </div>

                  <div className={styles.fieldGroup}>
                    <label htmlFor="goal-target" className={styles.fieldLabel}>
                      Target Amount
                    </label>
                    <input
                      id="goal-target"
                      type="text"
                      inputMode="decimal"
                      className={styles.inputControl}
                      placeholder="e.g., 15000"
                      value={goalTargetAmount}
                      onChange={(e) => setGoalTargetAmount(e.target.value)}
                      required
                    />
                  </div>

                  <div className={styles.fieldGroup}>
                    <label htmlFor="goal-saved" className={styles.fieldLabel}>
                      Current Saved (Blank = Unknown)
                    </label>
                    <input
                      id="goal-saved"
                      type="text"
                      inputMode="decimal"
                      className={styles.inputControl}
                      placeholder="Unknown (blank) or 0"
                      value={goalCurrentSaved}
                      onChange={(e) => setGoalCurrentSaved(e.target.value)}
                    />
                  </div>

                  <div className={styles.fieldGroup}>
                    <label htmlFor="goal-date" className={styles.fieldLabel}>
                      Target Date (Optional)
                    </label>
                    <input
                      id="goal-date"
                      type="date"
                      className={styles.inputControl}
                      value={goalTargetDate}
                      onChange={(e) => setGoalTargetDate(e.target.value)}
                    />
                  </div>

                  {editingGoalId && (
                    <div className={styles.fieldGroup}>
                      <label htmlFor="goal-status" className={styles.fieldLabel}>
                        Status
                      </label>
                      <select
                        id="goal-status"
                        className={styles.inputControl}
                        value={goalStatus}
                        onChange={(e) => setGoalStatus(e.target.value as GoalStatus)}
                      >
                        {GOAL_STATUS_OPTIONS.map((opt) => (
                          <option key={opt.value} value={opt.value}>
                            {opt.label}
                          </option>
                        ))}
                      </select>
                    </div>
                  )}
                </div>

                <div className={styles.modalActions}>
                  {editingGoalId && (
                    <button
                      type="button"
                      className={styles.secondaryButton}
                      onClick={resetGoalForm}
                      disabled={goalSaving}
                    >
                      Cancel Edit
                    </button>
                  )}
                  <button
                    type="submit"
                    className={styles.primaryButton}
                    disabled={goalSaving}
                  >
                    {goalSaving
                      ? "Saving…"
                      : editingGoalId
                        ? "Update Goal"
                        : "Add Goal"}
                  </button>
                </div>
              </form>

              <div className={styles.goalsList}>
                <h3 className={styles.sectionSubheading}>Saved Goals</h3>
                {goals.length === 0 ? (
                  <p className={styles.emptyGoals}>
                    No financial goals added yet. Goals are optional and kept strictly
                    private to your account.
                  </p>
                ) : (
                  <ul className={styles.goalCardList}>
                    {goals.map((goal) => (
                      <li key={goal.id} className={styles.goalCard}>
                        <div className={styles.goalCardHeader}>
                          <div>
                            <strong className={styles.goalCardTitle}>{goal.name}</strong>
                            <span className={styles.goalMetaTag}>
                              {formatGoalCategoryLabel(goal.category)} · {goal.status}
                            </span>
                          </div>
                          <div className={styles.goalCardActions}>
                            <button
                              type="button"
                              className={styles.miniButton}
                              onClick={() => startEditGoal(goal)}
                              disabled={goalSaving}
                            >
                              Edit
                            </button>
                            <button
                              type="button"
                              className={styles.miniDangerButton}
                              onClick={() => void handleDeleteGoalClick(goal)}
                              disabled={goalSaving}
                            >
                              Delete
                            </button>
                          </div>
                        </div>
                        <p className={styles.goalNumbers}>
                          Target: <strong>{goal.currency} {goal.target_amount}</strong> ·
                          Current saved:{" "}
                          <strong>
                            {goal.current_saved_amount !== null
                              ? `${goal.currency} ${goal.current_saved_amount}`
                              : "Unknown"}
                          </strong>
                          {goal.target_date ? ` · Target date: ${goal.target_date}` : ""}
                        </p>
                      </li>
                    ))}
                  </ul>
                )}
              </div>
            </div>
          ) : (
            <div className={styles.accountSection}>
              {accountErrorMsg && (
                <div className={styles.errorAlert} role="alert">
                  {accountErrorMsg}
                </div>
              )}
              {accountStatusMsg && (
                <div className={styles.successAlert} role="status">
                  {accountStatusMsg}
                </div>
              )}

              <dl className={styles.accountDetailsGrid}>
                <div className={styles.accountDetailCard}>
                  <dt className={styles.accountTerm}>Account Name</dt>
                  <dd className={styles.accountVal}>
                    {currentUser?.display_name ?? "Signed-in user"}
                  </dd>
                </div>
                <div className={styles.accountDetailCard}>
                  <dt className={styles.accountTerm}>Email Address</dt>
                  <dd className={styles.accountVal}>
                    {currentUser?.email ?? "Unavailable"}
                  </dd>
                </div>
                <div className={styles.accountDetailCard}>
                  <dt className={styles.accountTerm}>Personalization Consent</dt>
                  <dd className={styles.accountVal}>
                    {profile?.personalization_enabled ? "Enabled (Opt-In)" : "Disabled"}
                  </dd>
                </div>
                <div className={styles.accountDetailCard}>
                  <dt className={styles.accountTerm}>Saved Data Summary</dt>
                  <dd className={styles.accountVal}>
                    {goals.length} {goals.length === 1 ? "goal" : "goals"} ·{" "}
                    {conversationCount}{" "}
                    {conversationCount === 1 ? "conversation" : "conversations"}
                  </dd>
                </div>
              </dl>

              <div className={styles.disclosureBox} role="note">
                <strong>Privacy &amp; Data Handling Summary</strong>
                <ul className={styles.privacySummaryList}>
                  <li>
                    <strong>What is stored:</strong> Account email, display name, Argon2id password
                    hash, hashed session records, optional financial profile &amp; goals, and saved
                    conversations in PostgreSQL. Never enter bank logins, card numbers, or IDs.
                  </li>
                  <li>
                    <strong>Why it is collected:</strong> Account authentication, deterministic
                    dashboard calculations, saved conversation history, and optional scoped AI
                    personalization.
                  </li>
                  <li>
                    <strong>External AI (Groq):</strong> When you ask AI questions, your prompt,
                    bounded recent turns, and (only if opted in) minimal relevant non-PII financial
                    figures may be sent to Groq. Emails, password hashes, and session cookies are
                    never sent to Groq.
                  </li>
                  <li>
                    <strong>Control &amp; retention:</strong> You may revoke personalization, clear
                    your profile, export your stored records as JSON, or permanently delete your
                    account below. Local deletion immediately removes active PostgreSQL records, but
                    host database backups follow retention schedules and deletion does not
                    automatically purge prior prompts already sent to external AI providers.
                  </li>
                  <li>
                    <strong>Educational AI notice:</strong> Deterministic calculators are separated
                    from AI explanations. Finance Copilot is an educational tool and does not
                    provide licensed financial, investment, tax, or legal advice.
                  </li>
                </ul>
              </div>

              <div className={styles.accountControlsBar}>
                <button
                  type="button"
                  className={styles.secondaryButton}
                  onClick={() => void handleExportMyData()}
                  disabled={isExportingData || isDeletingAccount}
                >
                  {isExportingData ? "Exporting…" : "Export My Data (JSON)"}
                </button>
                <button
                  type="button"
                  className={styles.secondaryButton}
                  onClick={() => setActiveTab("profile")}
                  disabled={isDeletingAccount}
                >
                  Manage / Clear Profile
                </button>
                {onLogout && (
                  <button
                    type="button"
                    className={styles.secondaryButton}
                    onClick={onLogout}
                    disabled={isDeletingAccount}
                  >
                    Log out
                  </button>
                )}
              </div>

              <section className={styles.dangerZoneBox} aria-labelledby="delete-account-heading">
                <div className={styles.dangerZoneHeader}>
                  <div>
                    <h3 id="delete-account-heading" className={styles.dangerZoneTitle}>
                      Delete Account Permanently
                    </h3>
                    <p className={styles.dangerZoneText}>
                      Revokes all sessions and permanently deletes your user account, financial
                      profile, goals, and saved conversations from PostgreSQL.
                    </p>
                  </div>
                  {!showDeleteAccountForm && (
                    <button
                      type="button"
                      className={styles.dangerButton}
                      onClick={() => {
                        setAccountErrorMsg(null);
                        setShowDeleteAccountForm(true);
                      }}
                    >
                      Delete Account…
                    </button>
                  )}
                </div>

                {showDeleteAccountForm && (
                  <form
                    className={styles.deleteAccountForm}
                    onSubmit={(e) => void handleDeleteMyAccount(e)}
                  >
                    <div className={styles.gridTwoCol}>
                      <div className={styles.fieldGroup}>
                        <label htmlFor="delete-account-password" className={styles.fieldLabel}>
                          Current Password (Reauthentication Required)
                        </label>
                        <input
                          id="delete-account-password"
                          type="password"
                          autoComplete="current-password"
                          className={styles.inputControl}
                          value={deletePassword}
                          onChange={(e) => setDeletePassword(e.target.value)}
                          disabled={isDeletingAccount}
                          required
                        />
                      </div>
                      <div className={styles.fieldGroup}>
                        <label htmlFor="delete-account-confirm" className={styles.fieldLabel}>
                          Type DELETE MY ACCOUNT to confirm
                        </label>
                        <input
                          id="delete-account-confirm"
                          type="text"
                          autoComplete="off"
                          className={styles.inputControl}
                          placeholder="DELETE MY ACCOUNT"
                          value={deleteConfirmationText}
                          onChange={(e) => setDeleteConfirmationText(e.target.value)}
                          disabled={isDeletingAccount}
                          required
                        />
                      </div>
                    </div>

                    <div className={styles.modalActions}>
                      <button
                        type="button"
                        className={styles.secondaryButton}
                        onClick={() => {
                          setShowDeleteAccountForm(false);
                          setDeletePassword("");
                          setDeleteConfirmationText("");
                          setAccountErrorMsg(null);
                        }}
                        disabled={isDeletingAccount}
                      >
                        Cancel
                      </button>
                      <button
                        type="submit"
                        className={styles.dangerButton}
                        disabled={isDeletingAccount}
                      >
                        {isDeletingAccount ? "Deleting Account…" : "Confirm Permanent Deletion"}
                      </button>
                    </div>
                  </form>
                )}
              </section>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
