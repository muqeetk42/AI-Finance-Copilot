/**
 * Root App Router layout for Finance Copilot.
 * Defines HTML metadata and wraps all pages in global base styles.
 */

import type { Metadata } from "next";
import React from "react";

import "./globals.css";

export const metadata: Metadata = {
  title: "Finance Copilot",
  description:
    "Minimal AI-powered personal finance educational assistant (Phase 1 pipeline).",
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>): React.JSX.Element {
  return (
    <html lang="en">
      <body>{children}</body>
    </html>
  );
}
