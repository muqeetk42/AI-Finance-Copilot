"use client";

/**
 * XSS-safe minimal inline text renderer for assistant messages (Phase 6.3).
 *
 * Converts balanced `**bold**` (`<strong>`) and `*italic*` (`<em>`) spans and
 * highlights ONLY backend-recognized `[S#]` citation identifiers into styled
 * inline badges while leaving all other text (including arbitrary URLs,
 * unrecognized `[S99]` tokens, or HTML-like strings) as plain escaped React
 * text nodes — never using `dangerouslySetInnerHTML`.
 */

import React from "react";

import { parseSafeRichTextSegments, type SafeRichSegment } from "@/lib/citations";
import styles from "./SafeFormattedText.module.css";

interface SafeFormattedTextProps {
  text: string;
  recognizedCitationIds?: readonly string[];
}

function renderInlineChildren(
  children: readonly SafeRichSegment[]
): React.ReactNode {
  return children.map((child, childIndex) =>
    child.kind === "citation" ? (
      <span
        key={childIndex}
        className={styles.inlineCitationChip}
        title={`Backend-assigned source reference ${child.sourceId}`}
      >
        {child.rawToken}
      </span>
    ) : (
      <React.Fragment key={childIndex}>{child.text}</React.Fragment>
    )
  );
}

export default function SafeFormattedText({
  text,
  recognizedCitationIds,
}: SafeFormattedTextProps): React.JSX.Element {
  const segments = parseSafeRichTextSegments(text, recognizedCitationIds);

  return (
    <>
      {segments.map((segment, index) => {
        if (segment.kind === "bold") {
          return (
            <strong key={index}>
              {segment.children && segment.children.length > 0
                ? renderInlineChildren(segment.children)
                : segment.text}
            </strong>
          );
        }
        if (segment.kind === "italic") {
          return (
            <em key={index} className={styles.italicSpan}>
              {segment.children && segment.children.length > 0
                ? renderInlineChildren(segment.children)
                : segment.text}
            </em>
          );
        }
        if (segment.kind === "citation") {
          return (
            <span
              key={index}
              className={styles.inlineCitationChip}
              title={`Backend-assigned source reference ${segment.sourceId}`}
            >
              {segment.rawToken}
            </span>
          );
        }
        return <React.Fragment key={index}>{segment.text}</React.Fragment>;
      })}
    </>
  );
}
