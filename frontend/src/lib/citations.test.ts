/**
 * Unit tests for Phase 4.5 citation URL validation, XSS-safe citation tokenizing,
 * governance labels, and source partitioning (`frontend/src/lib/citations.ts`).
 */

import assert from "node:assert/strict";
import test from "node:test";

import {
  formatJurisdictionLabel,
  formatReviewStatusBadge,
  getSafeCanonicalUrl,
  partitionKnowledgeSources,
  parseSafeRichTextSegments,
} from "./citations.ts";
import type { ChatKnowledgeCitationPayload } from "../types/chat.ts";

function buildCitationFixture(
  overrides: Partial<ChatKnowledgeCitationPayload> = {}
): ChatKnowledgeCitationPayload {
  return {
    source_id: "S1",
    document_id: "fx-sec-div-v1",
    document_title: "Diversification Basics",
    document_version: "1.0.0",
    chunk_id: "fx-sec-div-v1#c001",
    publisher: "U.S. Securities and Exchange Commission (Investor.gov)",
    canonical_source_url: "https://www.investor.gov/diversification",
    heading: "Why Diversify",
    section_path: ["Diversification Basics", "Why Diversify"],
    start_line: 1,
    end_line: 14,
    source_location: "Diversification Basics > Why Diversify (lines 1-14)",
    jurisdiction: "jurisdiction_neutral",
    applicable_tax_or_financial_year: "not_applicable",
    publication_date: "2025-01-10",
    last_updated_date: "2025-06-01",
    retrieval_date: "2026-12-13",
    effective_from: "not_applicable",
    effective_until: "not_applicable",
    review_status: "approved",
    applicability_status: "current_evergreen",
    is_historical: false,
    is_preview_unreviewed: false,
    freshness_warning: null,
    citation_count_in_answer: 1,
    is_cited: true,
    excerpt: null,
    ...overrides,
  };
}

test("getSafeCanonicalUrl allows only valid https URLs and blocks unsafe schemes", () => {
  assert.equal(
    getSafeCanonicalUrl("https://www.investor.gov/introduction-investing"),
    "https://www.investor.gov/introduction-investing"
  );
  assert.equal(getSafeCanonicalUrl("javascript:alert(1)"), null);
  assert.equal(getSafeCanonicalUrl("data:text/html,<script>alert(1)</script>"), null);
  assert.equal(getSafeCanonicalUrl("http://example.com/insecure"), null);
  assert.equal(getSafeCanonicalUrl("/relative/path"), null);
  assert.equal(getSafeCanonicalUrl(""), null);
  assert.equal(getSafeCanonicalUrl(null), null);
});

test("parseSafeRichTextSegments highlights only backend-recognized citation IDs and neutralizes HTML", () => {
  const input =
    "Use **diversification** across assets [S1, S2] and ignore [S99] or <script>alert(1)</script>.";
  const segments = parseSafeRichTextSegments(input, ["S1", "S2"]);

  const boldTokens = segments.filter((s) => s.kind === "bold").map((s) => s.text);
  const citationTokens = segments
    .filter((s) => s.kind === "citation")
    .map((s) => s.sourceId);
  const plainJoined = segments
    .filter((s) => s.kind === "text")
    .map((s) => s.text)
    .join("");

  assert.deepEqual(boldTokens, ["diversification"]);
  assert.deepEqual(citationTokens, ["S1", "S2"]);
  // Unrecognized [S99] and raw HTML tags must remain harmless literal plain text!
  assert.ok(plainJoined.includes("[S99]"));
  assert.ok(plainJoined.includes("<script>alert(1)</script>"));
});

test("parseSafeRichTextSegments preserves legitimate financial brackets while highlighting only recognized [S#] IDs (FC-008)", () => {
  const input =
    "Forms like [ITR1], periods like [FY2026], groups like [U.S. investors], and indices like [S&P 500] remain plain text alongside [S1, S2] and fabricated [S99].";
  const segments = parseSafeRichTextSegments(input, ["S1", "S2"]);

  const citationTokens = segments
    .filter((s) => s.kind === "citation")
    .map((s) => s.sourceId);
  const plainJoined = segments
    .filter((s) => s.kind === "text")
    .map((s) => s.text)
    .join("");

  assert.deepEqual(citationTokens, ["S1", "S2"]);
  assert.ok(plainJoined.includes("[ITR1]"));
  assert.ok(plainJoined.includes("[FY2026]"));
  assert.ok(plainJoined.includes("[U.S. investors]"));
  assert.ok(plainJoined.includes("[S&P 500]"));
  assert.ok(plainJoined.includes("[S99]"));
});

test("partitionKnowledgeSources separates cited sources from additional uncited retrieved sources cleanly", () => {
  const s1 = buildCitationFixture({ source_id: "S1", is_cited: true, citation_count_in_answer: 2 });
  const s2 = buildCitationFixture({
    source_id: "S2",
    document_id: "fx-rbi-v1",
    is_cited: false,
    citation_count_in_answer: 0,
  });

  const { citedSources, additionalRetrievedSources } = partitionKnowledgeSources(
    [s1],
    [s1, s2]
  );

  assert.deepEqual(
    citedSources.map((s) => s.source_id),
    ["S1"]
  );
  assert.deepEqual(
    additionalRetrievedSources.map((s) => s.source_id),
    ["S2"]
  );
});

test("formatJurisdictionLabel and formatReviewStatusBadge render honest governance labels", () => {
  assert.equal(formatJurisdictionLabel("in"), "India (IN)");
  assert.equal(formatJurisdictionLabel("us"), "United States (US)");
  assert.equal(formatJurisdictionLabel("jurisdiction_neutral"), "Jurisdiction-Neutral");

  assert.deepEqual(formatReviewStatusBadge("approved"), {
    label: "Human-Approved",
    isUnreviewed: false,
  });
  assert.deepEqual(formatReviewStatusBadge("pending_human_review"), {
    label: "Pending Human Review (Preview)",
    isUnreviewed: true,
  });
});

test("parseSafeRichTextSegments preserves inline [S#] citation chips inside **bold** spans without interpreting HTML (FC-018)", () => {
  const segments = parseSafeRichTextSegments(
    "**Diversification reduces concentration risk [S1, S2]** and **unrecognized [S99]** with **<script>x</script>**.",
    ["S1", "S2"]
  );

  const firstBold = segments[0];
  assert.equal(firstBold.kind, "bold");
  if (firstBold.kind === "bold") {
    assert.ok(Array.isArray(firstBold.children));
    const citedInsideBold = (firstBold.children ?? [])
      .filter((child) => child.kind === "citation")
      .map((child) => child.sourceId);
    assert.deepEqual(citedInsideBold, ["S1", "S2"]);
  }

  // Unrecognized [S99] and HTML tags inside bold stay harmless literal bold text (no children chips).
  const boldTexts = segments
    .filter((seg) => seg.kind === "bold")
    .map((seg) => seg.text);
  assert.ok(boldTexts.includes("unrecognized [S99]"));
  assert.ok(boldTexts.includes("<script>x</script>"));
});

test("parseSafeRichTextSegments supports safe *italic* spans and inline citations without breaking math (FC-017)", () => {
  const segments = parseSafeRichTextSegments(
    "Consider *diversification over concentration [S1]* while 5 * 3 * 2 stays plain text alongside *<em>raw</em>*.",
    ["S1"]
  );

  const italicSegments = segments.filter((seg) => seg.kind === "italic");
  assert.equal(italicSegments.length, 2);
  if (italicSegments[0].kind === "italic") {
    assert.ok(Array.isArray(italicSegments[0].children));
    const cited = (italicSegments[0].children ?? [])
      .filter((child) => child.kind === "citation")
      .map((child) => child.sourceId);
    assert.deepEqual(cited, ["S1"]);
  }
  assert.equal(italicSegments[1].text, "<em>raw</em>");

  const plainJoined = segments
    .filter((seg) => seg.kind === "text")
    .map((seg) => seg.text)
    .join("");
  assert.ok(plainJoined.includes("5 * 3 * 2"));
});
