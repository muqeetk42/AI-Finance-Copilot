import assert from "node:assert/strict";
import test from "node:test";

import {
  getInMemoryCsrfToken,
  parseCsrfCookie,
  resolveActiveCsrfToken,
  setInMemoryCsrfToken,
  shouldResetAccountChatState,
  validateLoginFields,
  validateRegistrationFields,
} from "./auth.ts";

test("validateRegistrationFields allows passphrases and catches invalid inputs", () => {
  // Multi-word passphrase with spaces succeeds cleanly.
  assert.equal(
    validateRegistrationFields({
      displayName: "Alex Morgan",
      email: "alex@example.com",
      password: "correct horse battery staple",
      confirmPassword: "correct horse battery staple",
    }),
    null
  );

  // Blank name rejected.
  assert.match(
    validateRegistrationFields({
      displayName: "   ",
      email: "alex@example.com",
      password: "correct horse battery staple",
      confirmPassword: "correct horse battery staple",
    }) ?? "",
    /name/i
  );

  // Invalid email rejected.
  assert.match(
    validateRegistrationFields({
      displayName: "Alex",
      email: "not-an-email",
      password: "correct horse battery staple",
      confirmPassword: "correct horse battery staple",
    }) ?? "",
    /valid email/i
  );

  // Short password (<10) rejected.
  assert.match(
    validateRegistrationFields({
      displayName: "Alex",
      email: "alex@example.com",
      password: "short",
      confirmPassword: "short",
    }) ?? "",
    /10/
  );

  // Mismatched confirm password rejected.
  assert.match(
    validateRegistrationFields({
      displayName: "Alex",
      email: "alex@example.com",
      password: "correct horse battery staple",
      confirmPassword: "wrong confirm password",
    }) ?? "",
    /do not match/i
  );
});

test("validateLoginFields enforces email format and non-blank password", () => {
  assert.equal(
    validateLoginFields({ email: "user@example.com", password: "any-password" }),
    null
  );
  assert.match(
    validateLoginFields({ email: "bad", password: "any-password" }) ?? "",
    /valid email/i
  );
  assert.match(
    validateLoginFields({ email: "user@example.com", password: "   " }) ?? "",
    /password/i
  );
});

test("in-memory CSRF store and cookie parser resolve tokens without localStorage", () => {
  setInMemoryCsrfToken(null);
  assert.equal(getInMemoryCsrfToken(), null);

  assert.equal(
    parseCsrfCookie("other=1; fc_csrf=csrf%2Dtoken%2D123; path=/"),
    "csrf-token-123"
  );
  assert.equal(
    resolveActiveCsrfToken("fc_csrf=cookie_csrf_abc"),
    "cookie_csrf_abc"
  );

  setInMemoryCsrfToken("mem_csrf_xyz");
  assert.equal(getInMemoryCsrfToken(), "mem_csrf_xyz");
  assert.equal(
    resolveActiveCsrfToken("fc_csrf=cookie_csrf_abc"),
    "mem_csrf_xyz"
  );

  setInMemoryCsrfToken(null);
  assert.equal(getInMemoryCsrfToken(), null);
});

test("shouldResetAccountChatState clears state on account switch or logout", () => {
  assert.equal(shouldResetAccountChatState(null, "user-a"), false);
  assert.equal(shouldResetAccountChatState("user-a", "user-a"), false);
  assert.equal(shouldResetAccountChatState("user-a", "user-b"), true);
  assert.equal(shouldResetAccountChatState("user-a", null), true);
});
