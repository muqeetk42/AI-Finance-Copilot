"use client";

/**
 * Shared geometric Champagne-Gold Brand Mark for Finance Copilot (Phase 6.3).
 */

import React from "react";

interface BrandMarkProps {
  size?: number;
}

export default function BrandMark({ size = 28 }: BrandMarkProps): React.JSX.Element {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 32 32"
      fill="none"
      xmlns="http://www.w3.org/2000/svg"
      aria-hidden="true"
    >
      <rect
        x="1.5"
        y="1.5"
        width="29"
        height="29"
        rx="8"
        fill="#302A21"
        stroke="#C9B68E"
        strokeWidth="1.5"
      />
      <rect x="8.5" y="17.5" width="3.5" height="6.5" rx="1" fill="#8C7956" />
      <rect x="14.25" y="13" width="3.5" height="11" rx="1" fill="#C9B68E" />
      <rect x="20" y="8" width="3.5" height="16" rx="1" fill="#E3C98A" />
    </svg>
  );
}
