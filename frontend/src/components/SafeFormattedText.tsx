"use client";

/**
 * XSS-safe minimal inline text renderer for assistant messages (Phase 3.4B).
 *
 * Converts balanced `**bold**` markers into native React `<strong>` nodes while
 * leaving all other text (including any angle brackets or HTML-like strings)
 * as plain escaped React text nodes — never using `dangerouslySetInnerHTML`.
 */

import React from "react";

import { parseSafeInlineBoldSegments } from "@/lib/formatting";

interface SafeFormattedTextProps {
  text: string;
}

export default function SafeFormattedText({
  text,
}: SafeFormattedTextProps): React.JSX.Element {
  const segments = parseSafeInlineBoldSegments(text);

  return (
    <>
      {segments.map((segment, index) =>
        segment.isBold ? (
          <strong key={index}>{segment.text}</strong>
        ) : (
          <React.Fragment key={index}>{segment.text}</React.Fragment>
        )
      )}
    </>
  );
}
