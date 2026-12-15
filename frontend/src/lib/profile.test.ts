import assert from "node:assert/strict";
import test from "node:test";

import {
  containsRestrictedIdentifierText,
  formatGoalCategoryLabel,
  getCurrencyMinorUnitDecimals,
  validateMonetaryFieldInput,
} from "./profile.ts";

test("validateMonetaryFieldInput preserves unknown blank fields separately from explicit zero", () => {
  const unknownResult = validateMonetaryFieldInput("   ", "Monthly debt payments", 2);
  assert.deepEqual(unknownResult, { value: null, error: null });

  const explicitZeroResult = validateMonetaryFieldInput("0", "Monthly debt payments", 2);
  assert.deepEqual(explicitZeroResult, { value: "0", error: null });
});

test("validateMonetaryFieldInput enforces currency-specific minor-unit decimals and positive bounds", () => {
  // JPY allows 0 decimal places
  assert.equal(getCurrencyMinorUnitDecimals("JPY"), 0);
  assert.deepEqual(validateMonetaryFieldInput("50000", "Target amount", 0), {
    value: "50000",
    error: null,
  });
  assert.match(
    validateMonetaryFieldInput("50000.5", "Target amount", 0).error ?? "",
    /at most 0 decimal places/i
  );

  // KWD allows 3 decimal places
  assert.equal(getCurrencyMinorUnitDecimals("KWD"), 3);
  assert.deepEqual(validateMonetaryFieldInput("1250.125", "Target amount", 3), {
    value: "1250.125",
    error: null,
  });

  // Positive-only rejects 0 cleanly
  assert.match(
    validateMonetaryFieldInput("0", "Target amount", 2, {
      required: true,
      positiveOnly: true,
    }).error ?? "",
    /greater than zero/i
  );

  // Rejects currency symbols or negatives
  assert.ok(validateMonetaryFieldInput("-100", "Income", 2).error);
  assert.ok(validateMonetaryFieldInput("$1000", "Income", 2).error);
});

test("containsRestrictedIdentifierText blocks card/bank/ID patterns and formats goal categories", () => {
  assert.equal(containsRestrictedIdentifierText("4111-1111-1111-1111"), true);
  assert.equal(containsRestrictedIdentifierText("My IBAN account"), true);
  assert.equal(containsRestrictedIdentifierText("United States"), false);
  assert.equal(formatGoalCategoryLabel("emergency_fund"), "Emergency Fund");
});
