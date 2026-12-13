"use client";

/**
 * XSS-safe minimal inline text renderer for assistant messages (Phase 4.5).
 *
 * Converts balanced `**bold**` markers into native React `<strong>` nodes and
 * highlights ONLY backend-recognized `[S#]` citation identifiers into styled
 * inline badges while leaving all other text (including arbitrary URLs,
 * unrecognized `[S99]` tokens, or HTML-like strings) as plain escaped React
 * text nodes — never using `dangerouslySetInnerHTML`.
 */

import React from "react";

import { parseSafeRichTextSegments } from "@/lib/citations";
import styles from "./SafeFormattedText.module.css";

interface SafeFormattedTextProps {
  text: string;
  recognizedCitationIds?: readonly string[];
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
          return <strong key={index}>{segment.text}</strong>;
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
