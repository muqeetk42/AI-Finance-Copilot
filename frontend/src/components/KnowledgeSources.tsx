"use client";

/**
 * Reusable backend-verified knowledge citation & retrieved evidence display (Phase 4.5).
 *
 * Security & Governance Guarantees:
 * - Resolves every outbound link strictly from validated backend `canonical_source_url`
 *   metadata via `getSafeCanonicalUrl()` (`https:` only — never renders arbitrary
 *   model-generated URLs).
 * - Displays explicit governance banners whenever unreviewed `pending_human_review`
 *   preview documents or archived historical tax-year references are shown.
 * - Clearly distinguishes cited sources from additional retrieved (uncited) chunks
 *   and evidence-only fallback excerpts.
 * - Explicitly discloses that valid `[S#]` citations do not independently certify
 *   factual entailment or current legal/regulatory validity.
 */

import React from "react";

import {
  formatJurisdictionLabel,
  formatReviewStatusBadge,
  getSafeCanonicalUrl,
  partitionKnowledgeSources,
} from "@/lib/citations";
import type {
  ChatKnowledgeCitationPayload,
  KnowledgeRetrievalPolicy,
} from "@/types/chat";
import styles from "./KnowledgeSources.module.css";

interface KnowledgeSourcesProps {
  knowledgeCitations?: readonly ChatKnowledgeCitationPayload[];
  retrievedEvidenceSources?: readonly ChatKnowledgeCitationPayload[];
  retrievalPolicy?: KnowledgeRetrievalPolicy | null;
  containsUnreviewedPreviewEvidence?: boolean;
  containsHistoricalEvidence?: boolean;
  isEvidenceOnlyFallback?: boolean;
  citationValidationStatus?: string | null;
  groundingVerificationStatus?: string | null;
}

interface SourceCitationCardProps {
  source: ChatKnowledgeCitationPayload;
  showExcerpt: boolean;
}

function SourceCitationCard({
  source,
  showExcerpt,
}: SourceCitationCardProps): React.JSX.Element {
  const safeHref = getSafeCanonicalUrl(source.canonical_source_url);
  const reviewBadge = formatReviewStatusBadge(source.review_status);
  const showApplicableYear =
    source.applicable_tax_or_financial_year &&
    source.applicable_tax_or_financial_year.toLowerCase() !== "not_applicable";

  return (
    <article
      className={styles.sourceCard}
      aria-label={`Source ${source.source_id}: ${source.document_title}`}
    >
      <div className={styles.sourceTopRow}>
        <div className={styles.sourceTitleGroup}>
          <span className={styles.sourceIdChip}>[{source.source_id}]</span>
          <span className={styles.sourceTitle}>{source.document_title}</span>
          <span className={styles.versionTag}>v{source.document_version}</span>
        </div>
        {source.is_cited ? (
          <span className={styles.citedCountTag}>
            Cited {source.citation_count_in_answer}×
          </span>
        ) : (
          <span className={styles.uncitedTag}>Retrieved evidence</span>
        )}
      </div>

      <p className={styles.publisherRow}>
        <strong>Publisher:</strong> {source.publisher}
      </p>

      <p className={styles.sectionRow}>
        <strong>Section:</strong> {source.heading} · {source.source_location}
      </p>

      <div className={styles.metaChipsRow}>
        <span className={styles.metaChip}>
          Jurisdiction: {formatJurisdictionLabel(source.jurisdiction)}
        </span>
        {showApplicableYear && (
          <span className={styles.metaChip}>
            Tax/FY Year: {source.applicable_tax_or_financial_year}
          </span>
        )}
        <span
          className={`${styles.metaChip} ${
            reviewBadge.isUnreviewed ? styles.unreviewedChip : ""
          }`}
        >
          {reviewBadge.label}
        </span>
        {source.is_historical && (
          <span className={`${styles.metaChip} ${styles.historicalChip}`}>
            Historical Reference
          </span>
        )}
      </div>

      {source.freshness_warning && (
        <div className={styles.freshnessWarning} role="note">
          <strong>Temporal Notice:</strong> {source.freshness_warning}
        </div>
      )}

      {showExcerpt && source.excerpt && (
        <div className={styles.excerptBlock}>{source.excerpt}</div>
      )}

      <div className={styles.linkRow}>
        {safeHref ? (
          <a
            href={safeHref}
            target="_blank"
            rel="noopener noreferrer"
            className={styles.canonicalLink}
          >
            Official Source ({new URL(safeHref).hostname}) ↗
          </a>
        ) : (
          <span className={styles.datesMeta}>
            Official source link unavailable
          </span>
        )}
        <span className={styles.datesMeta}>
          Published: {source.publication_date} · Updated:{" "}
          {source.last_updated_date} · Retrieved: {source.retrieval_date}
        </span>
      </div>
    </article>
  );
}

export default function KnowledgeSources({
  knowledgeCitations = [],
  retrievedEvidenceSources = [],
  retrievalPolicy = "strict",
  containsUnreviewedPreviewEvidence = false,
  containsHistoricalEvidence = false,
  isEvidenceOnlyFallback = false,
  citationValidationStatus = null,
  groundingVerificationStatus = null,
}: KnowledgeSourcesProps): React.JSX.Element | null {
  const { citedSources, additionalRetrievedSources } =
    partitionKnowledgeSources(knowledgeCitations, retrievedEvidenceSources);

  const primarySources = isEvidenceOnlyFallback
    ? [...citedSources, ...additionalRetrievedSources]
    : citedSources;

  if (primarySources.length === 0 && additionalRetrievedSources.length === 0) {
    return null;
  }

  const isPreview =
    containsUnreviewedPreviewEvidence ||
    retrievalPolicy === "development_preview";

  const containerClass = [
    styles.container,
    isPreview ? styles.previewContainer : "",
    isEvidenceOnlyFallback ? styles.fallbackContainer : "",
  ]
    .filter(Boolean)
    .join(" ");

  return (
    <section
      className={containerClass}
      aria-label="Knowledge Sources and Citations"
    >
      <div className={styles.header}>
        <div className={styles.headerTitleGroup}>
          <h3 className={styles.heading}>
            {isEvidenceOnlyFallback
              ? "Retrieved Reference Evidence (Evidence-Only Fallback)"
              : "Authoritative Knowledge Sources"}
          </h3>
          <span className={styles.countBadge}>
            {isEvidenceOnlyFallback
              ? `${primarySources.length} retrieved`
              : `${citedSources.length} cited · ${
                  citedSources.length + additionalRetrievedSources.length
                } retrieved`}
          </span>
        </div>

        <span
          className={
            isPreview ? styles.policyBadgePreview : styles.policyBadgeStrict
          }
        >
          {isPreview
            ? "Development Preview · Unreviewed Sources"
            : "Strict Source Governance · Human-Approved Sources"}
        </span>
      </div>

      {containsUnreviewedPreviewEvidence && (
        <div
          className={`${styles.warningBanner} ${styles.previewBanner}`}
          role="note"
        >
          <strong>Development Preview Warning:</strong> One or more sources
          below are in <code>pending_human_review</code> status and are{" "}
          <strong>not approved</strong> for production financial or regulatory
          reliance.
        </div>
      )}

      {containsHistoricalEvidence && (
        <div
          className={`${styles.warningBanner} ${styles.historicalBanner}`}
          role="note"
        >
          <strong>Historical Tax-Year Reference:</strong> One or more sources
          below apply to an explicitly requested past tax year and must not be
          treated as current regulation.
        </div>
      )}

      {primarySources.length > 0 && (
        <div className={styles.sourceList}>
          {primarySources.map((src) => (
            <SourceCitationCard
              key={`${src.source_id}-${src.chunk_id}`}
              source={src}
              showExcerpt={isEvidenceOnlyFallback}
            />
          ))}
        </div>
      )}

      {!isEvidenceOnlyFallback && additionalRetrievedSources.length > 0 && (
        <details className={styles.additionalDetails}>
          <summary className={styles.additionalSummary}>
            Additional retrieved context not directly cited (
            {additionalRetrievedSources.length})
          </summary>
          <div className={styles.sourceList}>
            {additionalRetrievedSources.map((src) => (
              <SourceCitationCard
                key={`${src.source_id}-${src.chunk_id}`}
                source={src}
                showExcerpt={false}
              />
            ))}
          </div>
        </details>
      )}

      <p className={styles.honestyFooter}>
        Source links are resolved exclusively from validated backend catalog
        metadata
        {citationValidationStatus
          ? ` (citations: ${citationValidationStatus}`
          : ""}
        {groundingVerificationStatus
          ? `${citationValidationStatus ? ", " : " ("}runtime check: ${groundingVerificationStatus})`
          : citationValidationStatus
            ? ")"
            : ""}
        . Source governance reflects document approval only; conservative
        runtime checks do not independently certify complete factual accuracy,
        semantic entailment, or current legal validity.
      </p>
    </section>
  );
}
