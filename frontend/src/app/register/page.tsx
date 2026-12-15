/**
 * Registration route rendering the accessible Finance Copilot sign-up form.
 */

import React, { Suspense } from "react";

import AuthForm from "@/components/AuthForm";

export default function RegisterPage(): React.JSX.Element {
  return (
    <Suspense fallback={null}>
      <AuthForm mode="register" />
    </Suspense>
  );
}
