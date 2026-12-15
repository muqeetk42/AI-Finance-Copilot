/**
 * Main entry page rendering the session-authenticated Finance Copilot shell.
 */

import React from "react";

import AuthenticatedChatShell from "@/components/AuthenticatedChatShell";

export default function HomePage(): React.JSX.Element {
  return <AuthenticatedChatShell />;
}
