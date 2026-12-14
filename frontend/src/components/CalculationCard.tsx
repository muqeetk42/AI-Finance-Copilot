"use client";

/**
 * Reusable deterministic financial calculation card component (Phase 3.4B).
 *
 * Renders structured calculation results strictly from the backend's
 * `ChatCalculationItemPayload` (never by scraping numbers from AI prose),
 * preserving exact Decimal precision and currency-neutrality whenever no
 * unambiguous currency was specified by the user.
 */

import React from "react";

import {
  formatExactDecimal,
  formatExactPercent,
  formatMonetaryAmount,
  resolveBackendCalculationCurrency,
} from "@/lib/formatting";
import type { ChatCalculationItemPayload } from "@/types/chat";
import styles from "./CalculationCard.module.css";

interface MetricRow {
  label: string;
  value: string;
  note?: string;
}

interface CardPresentation {
  title: string;
  primaryLabel: string;
  primaryValue: string;
  primaryNote?: string;
  secondaryMetrics: MetricRow[];
  inputRows: MetricRow[];
  projectionNotice?: string;
}

interface CalculationCardProps {
  calculation: ChatCalculationItemPayload;
  /** Optional legacy fallback currency used only if backend `calculation.currency` is absent. */
  currency?: string | null;
}

/** Read a string/number/boolean field cleanly from an untyped JSON dictionary. */
function readField(
  source: Record<string, unknown> | null | undefined,
  key: string
): string | number | null {
  if (!source || !(key in source)) {
    return null;
  }
  const value = source[key];
  if (typeof value === "string" || typeof value === "number") {
    return value;
  }
  return null;
}

function readBoolean(
  source: Record<string, unknown> | null | undefined,
  key: string
): boolean {
  return Boolean(source && source[key] === true);
}

function formatTimingLabel(rawTiming: string | number | null): string {
  if (rawTiming === "beginning_of_month") {
    return "Beginning of month (annuity due)";
  }
  if (rawTiming === "end_of_month") {
    return "End of month (ordinary annuity)";
  }
  return rawTiming ? String(rawTiming) : "Not specified";
}

function formatFrequencyLabel(rawFreq: string | number | null): string {
  if (!rawFreq) {
    return "Not specified";
  }
  const text = String(rawFreq);
  return text.charAt(0).toUpperCase() + text.slice(1);
}

/** Build a tailored, readable layout specification for each of the five calculators. */
function buildCardPresentation(
  calculation: ChatCalculationItemPayload,
  currency: string | null
): CardPresentation {
  const result = calculation.result || {};
  const inputs = calculation.validated_inputs || {};

  switch (calculation.tool_name) {
    case "calculate_compound_interest":
      return {
        title: "Compound Interest",
        primaryLabel: "Illustrative Future Value",
        primaryValue: formatMonetaryAmount(readField(result, "future_value"), currency),
        secondaryMetrics: [
          {
            label: "Total Interest Earned",
            value: formatMonetaryAmount(
              readField(result, "total_interest_earned"),
              currency
            ),
          },
          {
            label: "Initial Principal",
            value: formatMonetaryAmount(
              readField(result, "initial_principal"),
              currency
            ),
          },
          {
            label: "Effective Annual Rate (EAR)",
            value: formatExactPercent(
              readField(result, "effective_annual_rate_percent")
            ),
          },
        ],
        inputRows: [
          {
            label: "Principal",
            value: formatMonetaryAmount(readField(inputs, "principal"), currency),
          },
          {
            label: "Nominal Annual Rate",
            value: formatExactPercent(
              readField(inputs, "nominal_annual_rate_percent")
            ),
          },
          {
            label: "Duration",
            value: `${formatExactDecimal(readField(inputs, "duration_years"))} year(s)`,
          },
          {
            label: "Compounding",
            value: formatFrequencyLabel(readField(inputs, "compounding_frequency")),
          },
        ],
        projectionNotice:
          "Illustrative projection under a constant nominal interest rate; excludes taxes, fees, and inflation and is not guaranteed.",
      };

    case "calculate_recurring_investment":
      return {
        title: "Recurring Investment / SIP",
        primaryLabel: "Illustrative Future Value",
        primaryValue: formatMonetaryAmount(readField(result, "future_value"), currency),
        secondaryMetrics: [
          {
            label: "Total Contributed Capital",
            value: formatMonetaryAmount(
              readField(result, "total_contributed_capital"),
              currency
            ),
          },
          {
            label: "Estimated Investment Growth",
            value: formatMonetaryAmount(
              readField(result, "estimated_investment_growth"),
              currency
            ),
          },
          {
            label: "Effective Annual Rate (EAR)",
            value: formatExactPercent(
              readField(result, "effective_annual_rate_percent")
            ),
          },
        ],
        inputRows: [
          {
            label: "Initial Investment",
            value: formatMonetaryAmount(
              readField(inputs, "initial_investment"),
              currency
            ),
          },
          {
            label: "Monthly Contribution",
            value: formatMonetaryAmount(
              readField(inputs, "monthly_contribution"),
              currency
            ),
          },
          {
            label: "Nominal Annual Return",
            value: formatExactPercent(
              readField(inputs, "nominal_annual_return_rate_percent")
            ),
          },
          {
            label: "Duration",
            value: `${formatExactDecimal(readField(inputs, "months"))} month(s)`,
          },
          {
            label: "Contribution Timing",
            value: formatTimingLabel(readField(inputs, "contribution_timing")),
          },
        ],
        projectionNotice:
          "Projected investment returns assume monthly compounding at a constant rate and are illustrative only — real market returns fluctuate and are never guaranteed.",
      };

    case "calculate_loan_emi":
      return {
        title: "Loan EMI",
        primaryLabel: "Monthly Payment (EMI)",
        primaryValue: formatMonetaryAmount(
          readField(result, "monthly_payment"),
          currency
        ),
        secondaryMetrics: [
          {
            label: "Theoretical Total Interest",
            value: formatMonetaryAmount(
              readField(result, "total_interest"),
              currency
            ),
            note: "Unrounded exact payment schedule",
          },
          {
            label: "Theoretical Total Repayment",
            value: formatMonetaryAmount(
              readField(result, "total_repayment"),
              currency
            ),
            note: "Principal + theoretical interest",
          },
          {
            label: "Effective Annual Rate (EAR)",
            value: formatExactPercent(
              readField(result, "effective_annual_rate_percent")
            ),
          },
          {
            label: "Illustrative Rounded-Payment Total",
            value: formatMonetaryAmount(
              readField(result, "rounded_installment_total_repayment"),
              currency
            ),
            note: `Interest: ${formatMonetaryAmount(
              readField(result, "rounded_installment_total_interest"),
              currency
            )} (not an actual lender schedule)`,
          },
        ],
        inputRows: [
          {
            label: "Loan Principal",
            value: formatMonetaryAmount(readField(inputs, "principal"), currency),
          },
          {
            label: "Nominal Annual Rate",
            value: formatExactPercent(
              readField(inputs, "nominal_annual_rate_percent")
            ),
          },
          {
            label: "Repayment Term",
            value: `${formatExactDecimal(readField(inputs, "duration_months"))} month(s)`,
          },
        ],
        projectionNotice:
          "Theoretical totals reflect exact unrounded payments; illustrative rounded totals multiply the cent-rounded EMI by duration and do not represent a lender amortization schedule. Excludes fees, insurance, and taxes.",
      };

    case "calculate_emergency_fund": {
      const isMet = readBoolean(result, "is_target_met");
      const estimatedMonths = readField(result, "estimated_months_required");
      const fullMonths = readField(result, "full_months_required");
      const monthlySavings = readField(inputs, "monthly_savings_contribution");

      const timelineDisplay =
        estimatedMonths !== null && fullMonths !== null
          ? `${formatExactDecimal(estimatedMonths)} mo (${formatExactDecimal(fullMonths)} full)`
          : "Unavailable (no positive monthly contribution)";

      return {
        title: "Emergency Fund",
        primaryLabel: "Target Emergency Fund",
        primaryValue: formatMonetaryAmount(
          readField(result, "target_emergency_fund"),
          currency
        ),
        primaryNote: isMet ? "Target already met" : undefined,
        secondaryMetrics: [
          {
            label: "Remaining Funding Gap",
            value: formatMonetaryAmount(
              readField(result, "remaining_funding_gap"),
              currency
            ),
          },
          {
            label: "Surplus Above Target",
            value: formatMonetaryAmount(
              readField(result, "surplus_amount"),
              currency
            ),
          },
          {
            label: "Estimated Time to Goal",
            value: timelineDisplay,
          },
        ],
        inputRows: [
          {
            label: "Essential Monthly Expenses",
            value: formatMonetaryAmount(
              readField(inputs, "essential_monthly_expenses"),
              currency
            ),
          },
          {
            label: "Target Coverage",
            value: `${formatExactDecimal(readField(inputs, "target_months"))} month(s)`,
          },
          {
            label: "Existing Savings",
            value: formatMonetaryAmount(
              readField(inputs, "existing_savings"),
              currency
            ),
          },
          {
            label: "Monthly Savings Contribution",
            value:
              monthlySavings !== null
                ? formatMonetaryAmount(monthlySavings, currency)
                : "Not provided",
          },
        ],
        projectionNotice:
          "Conservatively assumes 0% interest during accumulation and constant essential monthly expenses.",
      };
    }

    case "calculate_savings_goal": {
      const isAchieved = readBoolean(result, "is_already_achieved");
      const minorDecimals = calculation.currency?.minor_unit_decimals ?? 2;
      const minorUnitText =
        minorDecimals === 0 ? "1" : minorDecimals === 3 ? "0.001" : "0.01";
      return {
        title: "Savings Goal",
        primaryLabel: "Actionable Monthly Contribution",
        primaryValue: formatMonetaryAmount(
          readField(result, "required_monthly_contribution"),
          currency
        ),
        primaryNote: isAchieved
          ? "Goal already achieved without new monthly deposits"
          : `Rounded upward to ${minorUnitText} when needed so the goal does not fall short`,
        secondaryMetrics: [
          {
            label: "Theoretical Monthly Deposit",
            value: formatMonetaryAmount(
              readField(result, "theoretical_monthly_contribution"),
              currency
            ),
            note: "Half-up rounded mathematical rate",
          },
          {
            label: "Projected Ending Balance",
            value: formatMonetaryAmount(
              readField(result, "projected_ending_balance"),
              currency
            ),
          },
          {
            label: "Projected Total Contributions",
            value: formatMonetaryAmount(
              readField(result, "projected_total_contributions"),
              currency
            ),
          },
          {
            label: "Estimated Investment Growth",
            value: formatMonetaryAmount(
              readField(result, "estimated_investment_growth"),
              currency
            ),
            note: `EAR: ${formatExactPercent(
              readField(result, "effective_annual_rate_percent")
            )}`,
          },
        ],
        inputRows: [
          {
            label: "Target Amount",
            value: formatMonetaryAmount(
              readField(inputs, "target_amount"),
              currency
            ),
          },
          {
            label: "Existing Savings",
            value: formatMonetaryAmount(
              readField(inputs, "existing_savings"),
              currency
            ),
          },
          {
            label: "Duration",
            value: `${formatExactDecimal(readField(inputs, "duration_months"))} month(s)`,
          },
          {
            label: "Nominal Annual Return",
            value: formatExactPercent(
              readField(inputs, "nominal_annual_return_rate_percent")
            ),
          },
          {
            label: "Contribution Timing",
            value: formatTimingLabel(readField(inputs, "contribution_timing")),
          },
        ],
        projectionNotice:
          "Projected ending balance is computed from the actionable monthly contribution. Assumed returns are illustrative and not guaranteed; excludes taxes and fees.",
      };
    }

    default: {
      const genericMetrics: MetricRow[] = Object.entries(result)
        .filter(([key]) => key !== "assumptions" && key !== "rounding_convention")
        .map(([key, val]) => ({
          label: key.replace(/_/g, " "),
          value: formatExactDecimal(
            typeof val === "string" || typeof val === "number" ? val : String(val)
          ),
        }));
      const genericInputs: MetricRow[] = Object.entries(inputs).map(
        ([key, val]) => ({
          label: key.replace(/_/g, " "),
          value: formatExactDecimal(
            typeof val === "string" || typeof val === "number" ? val : String(val)
          ),
        })
      );
      return {
        title: calculation.tool_name,
        primaryLabel: genericMetrics[0]?.label || "Result",
        primaryValue: genericMetrics[0]?.value || "—",
        secondaryMetrics: genericMetrics.slice(1),
        inputRows: genericInputs,
      };
    }
  }
}

export default function CalculationCard({
  calculation,
  currency = null,
}: CalculationCardProps): React.JSX.Element {
  // Prefer backend-owned structured CurrencyContext; never guess currency conversation-wide.
  const resolvedCurrency = calculation.currency
    ? resolveBackendCalculationCurrency(calculation.currency)
    : {
        displayPrefix: currency,
        headerLabel: currency
          ? `Currency: ${currency}`
          : "Currency-neutral values",
        minorUnitDecimals: 2,
        ambiguityNote: null,
      };
  const presentation = buildCardPresentation(
    calculation,
    resolvedCurrency.displayPrefix
  );

  return (
    <section
      className={styles.card}
      aria-label={`${presentation.title} deterministic calculation`}
      data-testid={`calculation-card-${calculation.tool_name}`}
    >
      {/* Card Header: Human-Readable Title + Deterministic Provenance Badge */}
      <div className={styles.cardHeader}>
        <div className={styles.titleRow}>
          <h3 className={styles.cardTitle}>{presentation.title}</h3>
          <span className={styles.sourceBadge}>Deterministic Calculator</span>
        </div>
        <span className={styles.currencyMeta}>
          {resolvedCurrency.headerLabel}
        </span>
      </div>

      {/* Primary Result Callout */}
      <div className={styles.primaryMetricBox}>
        <span className={styles.primaryLabel}>{presentation.primaryLabel}</span>
        <span className={styles.primaryValue}>{presentation.primaryValue}</span>
        {presentation.primaryNote && (
          <span className={styles.primaryNote}>{presentation.primaryNote}</span>
        )}
      </div>

      {/* Secondary Structured Metrics Grid */}
      {presentation.secondaryMetrics.length > 0 && (
        <div className={styles.secondaryGrid}>
          {presentation.secondaryMetrics.map((metric) => (
            <div key={metric.label} className={styles.metricItem}>
              <span className={styles.metricLabel}>{metric.label}</span>
              <span className={styles.metricValue}>{metric.value}</span>
              {metric.note && (
                <span className={styles.metricNote}>{metric.note}</span>
              )}
            </div>
          ))}
        </div>
      )}

      {/* Inputs Used by the Deterministic Calculator */}
      {presentation.inputRows.length > 0 && (
        <div className={styles.sectionBlock}>
          <div className={styles.sectionHeadingRow}>
            <span className={styles.sectionHeading}>Inputs used</span>
            <span className={styles.inputVerifyHint}>
              Confirm inputs match your intent
            </span>
          </div>
          <dl className={styles.inputsGrid}>
            {presentation.inputRows.map((row) => (
              <div key={row.label} className={styles.inputPair}>
                <dt className={styles.inputTerm}>{row.label}</dt>
                <dd className={styles.inputDef}>{row.value}</dd>
              </div>
            ))}
          </dl>
        </div>
      )}

      {/* Projection / Rounding Notice */}
      {presentation.projectionNotice && (
        <p className={styles.projectionNotice}>{presentation.projectionNotice}</p>
      )}

      {/* Collapsible Assumptions & Rounding Details */}
      {(calculation.assumptions.length > 0 || calculation.rounding_convention) && (
        <details className={styles.assumptionsDetails}>
          <summary className={styles.assumptionsSummary}>
            Assumptions & rounding convention
          </summary>
          {calculation.assumptions.length > 0 && (
            <ul className={styles.assumptionsList}>
              {calculation.assumptions.map((assumption, idx) => (
                <li key={idx}>{assumption}</li>
              ))}
            </ul>
          )}
          {calculation.rounding_convention && (
            <p className={styles.roundingNote}>
              <strong>Rounding:</strong> {calculation.rounding_convention}
            </p>
          )}
        </details>
      )}
    </section>
  );
}
