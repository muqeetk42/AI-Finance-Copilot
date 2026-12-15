import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import React from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const replaceMock = vi.fn();
let currentSearchParams = new URLSearchParams();

vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: replaceMock }),
  useSearchParams: () => currentSearchParams,
}));

vi.mock("next/link", () => ({
  default: ({
    href,
    children,
    ...rest
  }: {
    href: string;
    children: React.ReactNode;
  }) => (
    <a href={href} {...rest}>
      {children}
    </a>
  ),
}));

import AuthForm from "@/components/AuthForm";

describe("AuthForm component", () => {
  beforeEach(() => {
    replaceMock.mockReset();
    currentSearchParams = new URLSearchParams();
  });

  it("renders session expired notice, toggles password visibility, and submits login", async () => {
    currentSearchParams = new URLSearchParams("reason=session_expired");
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith("/auth/me")) {
        return new Response(JSON.stringify({ detail: "Not signed in" }), {
          status: 401,
          headers: { "Content-Type": "application/json" },
        });
      }
      if (url.endsWith("/auth/login")) {
        return new Response(
          JSON.stringify({
            user: {
              id: "user-1",
              email: "alice@example.com",
              display_name: "Alice Morgan",
            },
            csrf_token: "csrf-abc",
          }),
          { status: 200, headers: { "Content-Type": "application/json" } }
        );
      }
      return new Response("{}", { status: 404 });
    });
    vi.stubGlobal("fetch", fetchMock);

    const user = userEvent.setup();
    render(<AuthForm mode="login" />);

    expect(
      screen.getByText(/Your session expired or was signed out/i)
    ).toBeInTheDocument();

    const emailInput = screen.getByLabelText("Email Address");
    const passwordInput = screen.getByLabelText("Password");
    const toggleBtn = screen.getByRole("button", { name: "Show password" });

    expect(passwordInput).toHaveAttribute("type", "password");
    await user.click(toggleBtn);
    expect(passwordInput).toHaveAttribute("type", "text");

    await user.type(emailInput, "alice@example.com");
    await user.type(passwordInput, "correct horse battery staple");
    await user.click(screen.getByRole("button", { name: "Sign In" }));

    await waitFor(() => {
      expect(replaceMock).toHaveBeenCalledWith("/");
    });
  });

  it("validates mismatched passwords cleanly on registration and surfaces server errors", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith("/auth/me")) {
        return new Response("{}", { status: 401 });
      }
      if (url.endsWith("/auth/register")) {
        return new Response(
          JSON.stringify({ detail: "An account with this email already exists." }),
          { status: 409, headers: { "Content-Type": "application/json" } }
        );
      }
      return new Response("{}", { status: 404 });
    });
    vi.stubGlobal("fetch", fetchMock);

    const user = userEvent.setup();
    render(<AuthForm mode="register" />);

    await user.type(screen.getByLabelText("Full Name"), "Alice Morgan");
    await user.type(screen.getByLabelText("Email Address"), "alice@example.com");
    await user.type(screen.getByLabelText("Password"), "strong local passphrase");
    await user.type(screen.getByLabelText("Confirm Password"), "different passphrase");
    await user.click(screen.getByRole("button", { name: "Create Account" }));

    expect(screen.getByRole("alert")).toHaveTextContent(/do not match/i);

    const confirmInput = screen.getByLabelText("Confirm Password");
    await user.clear(confirmInput);
    await user.type(confirmInput, "strong local passphrase");
    await user.click(screen.getByRole("button", { name: "Create Account" }));

    await waitFor(() => {
      expect(screen.getByRole("alert")).toHaveTextContent(
        "An account with this email already exists."
      );
    });
  });
});
