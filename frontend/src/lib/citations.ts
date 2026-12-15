/**
 * Pure, framework-free citation security, URL validation, and XSS-safe rich text
 * tokenization helpers for Finance Copilot (Phase 4.5).
 *
 * Security Guarantees:
 * - Resolves outbound source links strictly from validated backend `canonical_source_url`
 *   metadata and permits ONLY `https:` URLs (blocking `javascript:`, `data:`, `http:`,
 *   or arbitrary model-emitted URLs).
 * - Highlights inline `[S#]` citation tokens ONLY when their exact ID appears in the
 *   backend-provided `recognizedCitationIds` set; fabricated markers stay harmless text.
 * - Never parses HTML or requires `dangerouslySetInnerHTML`.
 */

import type { ChatKnowledgeCitationPayload } from "../types/chat";

/** Token emitted by the XSS-safe inline bold, italic, and citation parser. */
export type SafeRichSegment =
  | { kind: "text"; text: string }
  | { kind: "bold"; text: string; children?: SafeRichSegment[] }
  | { kind: "italic"; text: string; children?: SafeRichSegment[] }
  | { kind: "citation"; sourceId: string; rawToken: string };

/** Local balanced `**bold**` splitter keeping `citations.ts` free of runtime cross-file imports. */
function splitBalancedBold(rawText: string): Array<{ text: string; isBold: boolean }> {
  const segments: Array<{ text: string; isBold: boolean }> = [];
  const boldPattern = /\*\*([^*\r\n]+?)\*\*/g;
  let lastIndex = 0;
  let match: RegExpExecArray | null = boldPattern.exec(rawText);

  while (match !== null) {
    if (match.index > lastIndex) {
      segments.push({ text: rawText.slice(lastIndex, match.index), isBold: false });
    }
    segments.push({ text: match[1], isBold: true });
    lastIndex = match.index + match[0].length;
    match = boldPattern.exec(rawText);
  }

  if (lastIndex < rawText.length) {
    segments.push({ text: rawText.slice(lastIndex), isBold: false });
  }
  return segments;
}

/**
 * Split non-bold text into plain text and balanced `*italic*` spans while avoiding
 * false positives on spaced multiplication such as `5 * 3 * 2` (FC-017).
 */
function splitBalancedItalic(rawText: string): Array<{ text: string; isItalic: boolean }> {
  const segments: Array<{ text: string; isItalic: boolean }> = [];
  const italicPattern = /\*([^\s*\r\n][^*\r\n]*?[^\s*\r\n]|[^\s*\r\n])\*/g;
  let lastIndex = 0;
  let match: RegExpExecArray | null = italicPattern.exec(rawText);

  while (match !== null) {
    if (match.index > lastIndex) {
      segments.push({ text: rawText.slice(lastIndex, match.index), isItalic: false });
    }
    segments.push({ text: match[1], isItalic: true });
    lastIndex = match.index + match[0].length;
    match = italicPattern.exec(rawText);
  }

  if (lastIndex < rawText.length) {
    segments.push({ text: rawText.slice(lastIndex), isItalic: false });
  }
  return segments;
}

/**
 * Validate a backend-supplied canonical source URL for safe external navigation.
 *
 * Only `https:` URLs with a non-empty hostname are permitted. Rejects `javascript:`,
 * `data:`, `vbscript:`, `http:`, relative paths, and malformed strings.
 */
export function getSafeCanonicalUrl(
  rawUrl: string | null | undefined
): string | null {
  if (!rawUrl || typeof rawUrl !== "string") {
    return null;
  }
  const trimmed = rawUrl.trim();
  if (!trimmed) {
    return null;
  }
  try {
    const parsed = new URL(trimmed);
    if (parsed.protocol !== "https:" || !parsed.hostname) {
      return null;
    }
    return parsed.toString();
  } catch {
    return null;
  }
}

/** Human-readable jurisdiction display label for knowledge source cards. */
export function formatJurisdictionLabel(
  code: string | null | undefined
): string {
  const normalized = (code || "").trim().toLowerCase();
  if (normalized === "in") {
    return "India (IN)";
  }
  if (normalized === "us") {
    return "United States (US)";
  }
  if (normalized === "jurisdiction_neutral") {
    return "Jurisdiction-Neutral";
  }
  return normalized ? normalized.toUpperCase() : "Unspecified";
}

/** Human-readable governance review badge metadata for a source document. */
export function formatReviewStatusBadge(
  reviewStatus: string | null | undefined
): { label: string; isUnreviewed: boolean } {
  const normalized = (reviewStatus || "").trim().toLowerCase();
  if (normalized === "approved") {
    return { label: "Human-Approved", isUnreviewed: false };
  }
  if (normalized === "pending_human_review") {
    return { label: "Pending Human Review (Preview)", isUnreviewed: true };
  }
  return {
    label: normalized ? normalized.replace(/_/g, " ") : "Unreviewed",
    isUnreviewed: true,
  };
}

/**
 * Partition backend knowledge citations vs. uncited/fallback retrieved sources cleanly
 * without duplicating source IDs.
 */
export function partitionKnowledgeSources(
  knowledgeCitations: readonly ChatKnowledgeCitationPayload[] = [],
  retrievedEvidenceSources: readonly ChatKnowledgeCitationPayload[] = []
): {
  citedSources: ChatKnowledgeCitationPayload[];
  additionalRetrievedSources: ChatKnowledgeCitationPayload[];
} {
  const citedById = new Map<string, ChatKnowledgeCitationPayload>();
  for (const item of knowledgeCitations) {
    if (!citedById.has(item.source_id)) {
      citedById.set(item.source_id, item);
    }
  }

  const additional: ChatKnowledgeCitationPayload[] = [];
  const seenAdditional = new Set<string>();
  for (const item of retrievedEvidenceSources) {
    if (!citedById.has(item.source_id) && !seenAdditional.has(item.source_id)) {
      seenAdditional.add(item.source_id);
      additional.push(item);
    }
  }

  return {
    citedSources: Array.from(citedById.values()),
    additionalRetrievedSources: additional,
  };
}

/**
 * Split a plain-text chunk into plain text and recognized backend `[S#]` citation chips.
 * Supports single `[S1]` and compound `[S1, S2]` markers strictly when ALL IDs inside the
 * bracket belong to `recognizedIds`. Unknown IDs such as `[S99]` stay literal plain text.
 */
function tokenizeRecognizedCitations(
  plainText: string,
  recognizedIds: ReadonlySet<string>
): SafeRichSegment[] {
  if (!plainText || recognizedIds.size === 0) {
    return plainText ? [{ kind: "text", text: plainText }] : [];
  }

  const segments: SafeRichSegment[] = [];
  const bracketPattern = /\[([A-Z]{1,4}[1-9]\d*(?:\s*[,;]\s*[A-Z]{1,4}[1-9]\d*)*)\]/g;
  let lastIndex = 0;
  let match: RegExpExecArray | null = bracketPattern.exec(plainText);

  while (match !== null) {
    const innerIds = match[1]
      .split(/[,;]+/)
      .map((part) => part.trim())
      .filter(Boolean);
    const allRecognized =
      innerIds.length > 0 && innerIds.every((id) => recognizedIds.has(id));

    if (allRecognized) {
      if (match.index > lastIndex) {
        segments.push({
          kind: "text",
          text: plainText.slice(lastIndex, match.index),
        });
      }
      innerIds.forEach((sourceId, idx) => {
        if (idx > 0) {
          segments.push({ kind: "text", text: " " });
        }
        segments.push({
          kind: "citation",
          sourceId,
          rawToken: `[${sourceId}]`,
        });
      });
      lastIndex = match.index + match[0].length;
    }

    match = bracketPattern.exec(plainText);
  }

  if (lastIndex < plainText.length) {
    segments.push({
      kind: "text",
      text: plainText.slice(lastIndex),
    });
  }

  return segments;
}

/**
 * XSS-safe tokenizer combining balanced `**bold**`, `*italic*`, and recognized backend `[S#]`
 * source citation tokens without interpreting HTML or arbitrary URLs.
 */
export function parseSafeRichTextSegments(
  rawText: string,
  recognizedCitationIds?: readonly string[] | ReadonlySet<string>
): SafeRichSegment[] {
  if (!rawText) {
    return [];
  }

  const idSet: ReadonlySet<string> =
    recognizedCitationIds instanceof Set
      ? recognizedCitationIds
      : new Set(recognizedCitationIds ?? []);

  const buildEmphasisSegment = (
    kind: "bold" | "italic",
    text: string
  ): SafeRichSegment => {
    const innerSegments = tokenizeRecognizedCitations(text, idSet);
    const hasInlineCitation = innerSegments.some((child) => child.kind === "citation");
    if (hasInlineCitation) {
      return { kind, text, children: innerSegments };
    }
    return { kind, text };
  };

  const boldSegments = splitBalancedBold(rawText);
  const output: SafeRichSegment[] = [];

  for (const segment of boldSegments) {
    if (segment.isBold) {
      // Preserve recognized `[S#]` citation chips inside `**bold**` spans (FC-018).
      output.push(buildEmphasisSegment("bold", segment.text));
      continue;
    }

    const italicSegments = splitBalancedItalic(segment.text);
    for (const subSegment of italicSegments) {
      if (subSegment.isItalic) {
        output.push(buildEmphasisSegment("italic", subSegment.text));
      } else {
        output.push(...tokenizeRecognizedCitations(subSegment.text, idSet));
      }
    }
  }

  return output;
}
