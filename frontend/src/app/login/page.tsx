/**
 * Sign-in route rendering the accessible Finance Copilot authentication form.
 */

import React, { Suspense } from "react";

import AuthForm from "@/components/AuthForm";

export default function LoginPage(): React.JSX.Element {
  return (
    <Suspense fallback={null}>
      <AuthForm mode="login" />
    </Suspense>
  );
}
