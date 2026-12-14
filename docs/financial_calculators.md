# Deterministic Financial Calculation Engine, Tool Layer & Chat Integration Reference (Phases 3.1 – 3.4B)

This document specifies the mathematical formulas, validated input bounds, outputs, assumptions, rounding conventions, transport serialization standards, deterministic formatting, Phase 3.3–3.4B native LLM tool-calling orchestration and `/chat` UI integration, and intentional limitations across `backend/app/finance/`, `backend/app/tools/`, `backend/app/llm/`, `backend/app/services/`, and `frontend/src/`.

---

## Global Precision, Validation & Rounding Standards

* **Internal Arithmetic:** Thread-safe `decimal.localcontext()` configured to **50 significant digits** (`INTERNAL_DECIMAL_PRECISION = 50`). No premature intermediate rounding is performed.
* **No Binary Floating-Point Inputs:** Input schemas (`ExactDecimal` and `StrictInteger`) explicitly reject Python `float` and `bool` inputs, `NaN`, `Infinity`, `-Infinity`, blank strings, and unrecognized extra fields (`extra="forbid"`).
* **Monetary Rounding Convention & 2-Decimal Limitation:** Final monetary outputs are quantized to **2 decimal places (`0.01`)** using **`ROUND_HALF_UP`** (standard commercial rounding, so exact midpoints such as `1157.625` round to `1157.63` and `2917.215` round to `2917.22`).
  * **Known Precision Limitation:** Uniform 2-decimal precision (`0.01`) is applied across all currencies; zero-decimal currencies (such as JPY, KRW) and three-decimal currencies (such as BHD, KWD, OMR) are not currently special-cased.
* **Interest Rate Units & EAR:** All rates are explicitly expressed as **nominal annual percentage values** (`nominal_annual_rate_percent`, e.g., `5` means `5%` = `0.05`). Every compounding calculator also computes the **Effective Annual Rate (EAR)** rounded to 4 decimal places (`0.0001%`):
  $$\text{EAR}\% = \left[\left(1 + \frac{r_{\text{nom}}}{100 \cdot m}\right)^m - 1\right] \times 100$$
* **Currency-Agnostic Design:** No currency symbols (`$`, `€`, `£`, `₹`) are hardcoded and no currency conversions are performed.
* **Global Computational Bounds:**
  * Monetary amounts: `0` (or `> 0` where required) up to `1,000,000,000,000` (1 trillion currency units)
  * Nominal annual rates: `0%` to `100%`
  * Duration in years: `> 0` to `100` years
  * Duration in months: `1` to `1,200` whole months (100 years)
  * Emergency fund coverage: `> 0` to `120` months (10 years)

---

## Tool Transport Format vs. Internal Decimal Computation (`backend/app/tools/`)

* **Tool Argument Transport Format (JSON / String Boundary):**
  * Exported LLM function-tool schemas represent all `Decimal` inputs unambiguously as **exact decimal strings** (`{"type": "string", "pattern": "^\\d+(?:\\.\\d+)?$"}`), preventing JSON encoders or LLM clients from introducing IEEE-754 binary floating-point inaccuracy.
  * When `ToolDispatcher.dispatch()` receives a raw JSON string, it parses arguments using `json.loads(..., parse_float=Decimal, parse_constant=..., object_pairs_hook=...)`, so even unquoted JSON decimal literals (e.g., `5000.25`) convert directly from raw JSON text into exact Python `Decimal` values without passing through binary `float`, while rejecting `NaN`, `Infinity`, duplicate JSON keys, malformed JSON, and payloads above `16,384` bytes.
* **Tool Result Serialization Format:**
  * Every `Decimal` inside `ToolExecutionResult.validated_inputs` and `ToolExecutionResult.result` is serialized as an **exact decimal string** (preserving scale such as `"1157.63"` and `"8.3000"`). Financial results are never converted to Python `float`.
  * Every result carries `source="deterministic_calculator"` so deterministic outputs stay explicitly distinguishable from AI-generated prose.

---

## A. Compound Interest (`backend/app/finance/compound_interest.py`)

* **Tool Name:** `calculate_compound_interest`
* **Purpose:** Compute the illustrative future value and total interest earned on a single lump-sum deposit under discrete periodic compounding.
* **Formula:**
  * Let $P$ = `principal`, $r$ = `nominal_annual_rate_percent / 100`, $m$ = periods per year, $t$ = `duration_years`.
  * If $r = 0$: $FV = P$, $\text{Interest} = 0$.
  * Else: $FV = P \cdot \left(1 + \frac{r}{m}\right)^{m \cdot t}$, $\text{Interest} = FV - P$.
* **Supported Inputs (`CompoundInterestInput`):**
  * `principal`: `Decimal` (`0` to `1e12`)
  * `nominal_annual_rate_percent`: `Decimal` (`0` to `100`)
  * `duration_years`: `Decimal` (`> 0` to `100`, integer or fractional)
  * `compounding_frequency`: `annually` (`1`), `semiannually` (`2`), `quarterly` (`4`), `monthly` (`12`), `weekly` (`52`), `daily` (`365`)
* **Outputs (`CompoundInterestResult`):** `future_value`, `initial_principal`, `total_interest_earned`, `nominal_annual_rate_percent`, `effective_annual_rate_percent`, `duration_years`, `compounding_frequency`, `compounding_periods_per_year`, `assumptions`, `rounding_convention`.
* **Fractional Compounding-Period Assumption:** When `m * t` is non-integer (for example, `duration_years = 1.5` compounded `annually`, giving `m * t = 1.5`), the calculator applies exact fractional exponential compounding $(1 + r/m)^{m \cdot t}$ rather than linear simple-interest stub interpolation (some banks use simple interest for partial stub periods).
* **Assumptions & Limitations:** Constant nominal rate; 365-day daily year without leap-year adjustments; excludes interim deposits, withdrawals, taxes, fees, inflation, continuous compounding, and day-count conventions (`ACT/365`, `30/360`).

---

## B. Recurring Investment / SIP (`backend/app/finance/recurring_investment.py`)

* **Tool Name:** `calculate_recurring_investment`
* **Purpose:** Project illustrative future value, total contributed capital, and estimated growth for an initial lump sum combined with equal monthly contributions.
* **Formula (Monthly Compounding):**
  * Let $P_0$ = `initial_investment`, $PMT$ = `monthly_contribution`, $r_m = \frac{\text{nominal\_annual\_return\_rate\_percent}}{100 \times 12}$, $n$ = `months`.
  * Total Contributed Capital: $C = P_0 + PMT \cdot n$.
  * If $r_m = 0$: $FV = C$, $\text{Growth} = 0$.
  * Else ($G = (1 + r_m)^n$):
    * `end_of_month` (ordinary annuity): $FV = P_0 \cdot G + PMT \cdot \frac{G - 1}{r_m}$
    * `beginning_of_month` (annuity due): $FV = P_0 \cdot G + PMT \cdot \frac{G - 1}{r_m} \cdot (1 + r_m)$
    * $\text{Estimated Investment Growth} = FV - C$.
* **Supported Inputs (`RecurringInvestmentInput`):**
  * `initial_investment`: `Decimal` (`0` to `1e12`)
  * `monthly_contribution`: `Decimal` (`0` to `1e12`)
  * `nominal_annual_return_rate_percent`: `Decimal` (`0` to `100`)
  * `months`: `int` (`1` to `1200`)
  * `contribution_timing`: `end_of_month` *(default)* or `beginning_of_month`
* **Outputs (`RecurringInvestmentResult`):** `future_value`, `total_contributed_capital`, `estimated_investment_growth`, `initial_investment`, `monthly_contribution`, `months`, `contribution_timing`, `nominal_annual_return_rate_percent`, `effective_annual_rate_percent`, `assumptions`, `rounding_convention`.
* **Assumptions & Limitations:** Monthly compounding (`nominal / 12`); constant return rate and uniform deposits; projected investment returns are illustrative only and never guaranteed; excludes volatility, step-up contributions, expense ratios, taxes, and inflation.

---

## C. Loan EMI (`backend/app/finance/loan.py`)

* **Tool Name:** `calculate_loan_emi`
* **Purpose:** Calculate the fixed monthly installment (EMI), theoretical unrounded totals, and illustrative rounded-payment totals for a fixed-rate amortizing loan.
* **Formula:**
  * Let $P$ = `principal`, $r_m = \frac{\text{nominal\_annual\_rate\_percent}}{100 \times 12}$, $n$ = `duration_months`.
  * If $r_m = 0$: $M_{\text{exact}} = \frac{P}{n}$, theoretical total repayment $= P$, theoretical total interest $= 0$.
  * Else ($G = (1 + r_m)^n$):
    $$M_{\text{exact}} = P \cdot \frac{r_m \cdot G}{G - 1}$$
    Theoretical Total Repayment $= M_{\text{exact}} \cdot n$; Theoretical Total Interest $= (M_{\text{exact}} \cdot n) - P$.
* **Supported Inputs (`LoanEMIInput`):**
  * `principal`: `Decimal` (`> 0` to `1e12`)
  * `nominal_annual_rate_percent`: `Decimal` (`0` to `100`)
  * `duration_months`: `int` (`1` to `1200`)
* **Outputs (`LoanEMIResult`):** `monthly_payment`, `total_repayment` *(theoretical unrounded)*, `total_interest` *(theoretical unrounded)*, `rounded_installment_total_repayment` *(illustrative rounded-payment total)*, `rounded_installment_total_interest` *(illustrative rounded-payment interest)*, `loan_principal`, `duration_months`, `nominal_annual_rate_percent`, `effective_annual_rate_percent`, `assumptions`, `rounding_convention`.
* **Illustrative Rounded-Payment Clarification:** `rounded_installment_total_repayment` (`monthly_payment * duration_months`) and `rounded_installment_total_interest` are **illustrative rounded-payment totals only** and **do not represent an actual lender amortization schedule** (lenders typically adjust the final installment by a few cents and may apply specific day-count conventions).
* **Assumptions & Limitations:** Fixed monthly-compounded rate with equal end-of-month installments; excludes origination fees, mortgage insurance, taxes, prepayment penalties, and period-by-period lender amortization tables.

---

## D. Emergency Fund (`backend/app/finance/emergency_fund.py`)

* **Tool Name:** `calculate_emergency_fund`
* **Purpose:** Determine the target emergency reserve, remaining funding gap (or surplus), and estimated months needed to reach the goal.
* **Formula:**
  * $\text{Target} = \text{essential\_monthly\_expenses} \times \text{target\_months}$
  * $\text{Gap} = \max(0,\; \text{Target} - \text{existing\_savings})$
  * If already funded ($\text{existing\_savings} \ge \text{Target}$): `remaining_funding_gap = 0.00`, `estimated_months_required = 0.00`, `full_months_required = 0`, `surplus_amount = existing_savings - Target`.
  * If unfunded and `monthly_savings_contribution > 0`: `estimated_months_required = Gap / monthly_savings_contribution` (2 decimals), `full_months_required = ceil(Gap / monthly_savings_contribution)`.
  * If unfunded and `monthly_savings_contribution` is `None` or `0`: timeline fields return `None` (no division by zero).
* **Supported Inputs (`EmergencyFundInput`):**
  * `essential_monthly_expenses`: `Decimal` (`> 0` to `1e12`)
  * `target_months`: `Decimal` (`> 0` to `120`)
  * `existing_savings`: `Decimal` (`0` to `1e12`, default `0`)
  * `monthly_savings_contribution`: `Decimal | None` (`0` to `1e12`, default `None`)
* **Outputs (`EmergencyFundResult`):** `target_emergency_fund`, `existing_savings`, `remaining_funding_gap`, `surplus_amount`, `is_target_met`, `estimated_months_required`, `full_months_required`, `essential_monthly_expenses`, `target_months`, `monthly_savings_contribution`, `assumptions`, `rounding_convention`.
* **Assumptions & Limitations:** Conservatively assumes `0%` interest during accumulation and constant essential monthly expenses without interim withdrawals.

---

## E. Savings Goal (`backend/app/finance/savings_goal.py`)

* **Tool Name:** `calculate_savings_goal`
* **Purpose:** Solve for the required monthly savings contribution needed to reach a target amount over a specified horizon, with optional monthly compounding return.
* **Formula & Actionable Upward Rounding:**
  * Let $T$ = `target_amount`, $P_0$ = `existing_savings`, $n$ = `duration_months`, $r_m = \frac{\text{nominal\_annual\_return\_rate\_percent}}{100 \times 12}$.
  * Existing savings projected alone: $FV_{\text{existing}} = P_0 \cdot (1 + r_m)^n$ (or $P_0$ if $r_m = 0$).
  * If $FV_{\text{existing}} \ge T$: goal is already achieved (`required_monthly_contribution = 0.00`, `theoretical_monthly_contribution = 0.00`, `projected_ending_balance = FV_existing`).
  * Else ($\text{Gap}_{FV} = T - FV_{\text{existing}}$):
    * $A = n$ when $r_m = 0$; otherwise $A = \frac{(1+r_m)^n - 1}{r_m}$ (`end_of_month`) or $A = \frac{(1+r_m)^n - 1}{r_m}(1 + r_m)$ (`beginning_of_month`).
    * $PMT_{\text{exact}} = \text{Gap}_{FV} / A$.
    * **`theoretical_monthly_contribution`** $= \text{ROUND\_HALF\_UP}(PMT_{\text{exact}}, 0.01)$.
    * **`required_monthly_contribution`** (actionable minimum): rounded **upward** via `ROUND_CEILING` to `0.01` whenever rounding downward would leave $FV_{\text{existing}} + PMT \cdot A < T$, ensuring following the displayed monthly deposit never causes a shortfall (while exact cent solutions like `1000.00` stay exact).
    * **`projected_new_contributions`**, **`projected_total_contributions`**, **`projected_ending_balance`**, and **`estimated_investment_growth`** are computed directly from **`required_monthly_contribution`** so all displayed balances remain 100% consistent with the displayed deposit.
* **Supported Inputs (`SavingsGoalInput`):**
  * `target_amount`: `Decimal` (`> 0` to `1e12`)
  * `existing_savings`: `Decimal` (`0` to `1e12`, default `0`)
  * `duration_months`: `int` (`1` to `1200`)
  * `nominal_annual_return_rate_percent`: `Decimal` (`0` to `100`, default `0`)
  * `contribution_timing`: `end_of_month` *(default)* or `beginning_of_month`
* **Outputs (`SavingsGoalResult`):** `required_monthly_contribution` *(actionable minimum)*, `theoretical_monthly_contribution` *(half-up exact)*, `projected_total_contributions`, `projected_new_contributions`, `estimated_investment_growth`, `projected_ending_balance`, `is_already_achieved`, `target_amount`, `existing_savings`, `duration_months`, `nominal_annual_return_rate_percent`, `effective_annual_rate_percent`, `contribution_timing`, `assumptions`, `rounding_convention`.
* **Assumptions & Limitations:** Monthly compounding at a constant nominal return rate; projected growth is illustrative and never guaranteed; excludes taxes, fees, inflation, and return volatility.

---

## Phase 3.3: Native LLM Tool Calling & Bounded Orchestration (`backend/app/services/tool_orchestrator.py`)

### 1. Native Function-Calling Workflow

`FinancialToolOrchestrator` connects our swappable `BaseLLMProvider` (`backend/app/llm/`) to the five deterministic calculators through native Groq/OpenAI function calling (never JSON-in-text imitation and never external orchestration frameworks):

1. **Input & Context Validation:** Validates the user message (`1–2,000` chars) and trims prior conversation history (`5` turns / `8,000` chars, chronological order, latest-prompt deduplication). Strictly accepts only `user` and `assistant` history roles; client-supplied `system`, `developer`, `tool`, or `function` roles are rejected immediately before any inference call.
2. **Round 1 Inference (`tool_choice="auto"`):** Sends the backend-authoritative `FINANCIAL_COPILOT_TOOL_SYSTEM_PROMPT`, validated conversation context, and all five exported JSON function-tool schemas to `provider.generate_with_tools(...)`.
3. **Direct Answer Branch:** If the model emits zero tool calls, orchestration completes in **1 inference request** (`status="completed_direct"`, `successful_calculations=[]`, `has_successful_calculation=False`).
4. **Validated Local Dispatch:** If the model emits native `tool_calls`, the orchestrator verifies:
   * Round 1 was not truncated (`finish_reason != "length"`).
   * Requested tool count is within the hard ceiling (`<= 3`).
   * Every `tool_call_id` is unique (no duplicates).
   * Each call is dispatched exclusively through `ToolDispatcher.dispatch(tool_name, raw_arguments_json)` preserving exact `Decimal` strings end-to-end.
   * If **all** dispatched calls fail (unknown tool, malformed JSON, missing/invalid parameters, or calculator failure), orchestration halts immediately (`status="failed"`) without running Round 2 so the LLM can never silently substitute mental arithmetic.
5. **Round 2 Final Explanation (`tool_choice="none"`):** If at least one calculator succeeds, the orchestrator appends the assistant tool-call turn plus exact `tool_call_id`-linked `role="tool"` JSON result messages and sends one final inference call with `tool_choice="none"` to explain the deterministic results concisely in plain prose (`status="completed_with_tools"`).
6. **Preservation on Explanation Failure:** If Round 2 fails (rate limit, timeout, network error, `tool_use_failed`, or unexpected additional tool calls), `ToolOrchestrationResult` returns `status="partial_explanation_failed"`, **preserving** `successful_calculations`, `validated_tool_inputs`, `assumptions`, and `rounding_conventions` while reporting the sanitized Round-2 error explicitly.

### 2. Hard Application-Code Orchestration Limits

| Guardrail | Hard Limit | Enforced Where |
| --- | --- | --- |
| Inference requests per user query | `2` (`HARD_MAX_INFERENCE_REQUESTS`) | `FinancialToolOrchestrator.__init__` & `run()` |
| Tool execution rounds per query | `1` (`HARD_MAX_TOOL_ROUNDS`) | `FinancialToolOrchestrator.__init__` & `run()` |
| Calculator calls per tool round | `3` (`HARD_MAX_TOOL_CALLS_PER_ROUND`) | `FinancialToolOrchestrator.__init__` & `run()` |
| Automatic SDK retries | `0` (`max_retries=0`) | `GroqLLMProvider` |
| Reasoning exposure | `reasoning_effort="low"`, `include_reasoning=False` | `GroqLLMProvider` |
| Live verifier total request budget | `6` across all scenarios | `BudgetedProviderWrapper` (`test_financial_tool_calling.py`) |

### 3. Provider-Specific Compatibility Decisions (Groq `groq 1.7.0` + `openai/gpt-oss-120b`)

* **SDK & Reasoning Compatibility:** `include_reasoning=False` and `reasoning_effort="low"` work cleanly alongside native `tools` on `openai/gpt-oss-120b`; `reasoning_format` is never passed (mutually exclusive with `include_reasoning`, and `"raw"` returns HTTP 400 when tool calling is enabled).
* **Built-In Remote Tools Blocked:** `GroqLLMProvider._adapt_tool_schemas_for_groq()` enforces `type == "function"` exclusively and rejects Groq built-in tools (`browser_search`, `code_interpreter`, or remote tools).
* **Tool Result Wire Format:** Matches `groq 1.7.0`'s `ChatCompletionToolMessageParam` (`{"role": "tool", "tool_call_id": "...", "content": "..."}`), embedding `tool_name`, `status`, `source`, `validated_inputs`, `result`, `assumptions`, and `rounding_convention` inside the JSON `content` string.
* **Non-Strict Schema Compatibility:** Exported flat JSON Schemas (including `"pattern"` on Decimal strings and `"additionalProperties": false`, without injecting `"strict": true`) were accepted cleanly by Groq in live verification on `openai/gpt-oss-120b`.
* **Disabling Round-2 Tool Calls:** Passes `tools` with `tool_choice="none"` per Groq's official `openai/gpt-oss-120b` documentation, reinforced by explicit system-prompt instructions and a code-level guard rejecting unexpected Round-2 tool calls.
* **Empty Assistant Content with Valid Tool Calls:** Handled explicitly inside `GroqLLMProvider._execute_groq_completion()` so `content=None` / `""` accompanied by valid `tool_calls` never triggers `LLMEmptyResponseError`.

### 4. Phase 3.4A Token Optimization, Rate-Limit Awareness & Deterministic Formatter

* **Prompt & Schema Compaction:**
  * `FINANCIAL_COPILOT_TOOL_SYSTEM_PROMPT`: `6,881 -> 2,508` chars (`-63.6%`), preserving all safety, jurisdiction, near-term essential-funds, clarification, context/correction, unit, and no-recalculation rules.
  * Five exported function-tool schemas: `9,644 -> 5,145` chars (`-46.7%`) via concise tool and field descriptions while keeping `backend/app/finance/models.py` validation, required fields, defaults, enums, regex patterns, and numeric constraints authoritative.
* **Round-2 Invoked-Only Optimization:** Round 2 sends ONLY the distinct invoked tool schema(s) paired with `tool_choice="none"` (documented Groq-compatible mode on `openai/gpt-oss-120b`) plus compact non-redundant exact-Decimal `role="tool"` JSON payloads while preserving full `ToolExecutionResult` structures in the backend.
* **Verified Live Before-vs-After Token Reduction (`openai/gpt-oss-120b`, Groq Free Tier):**
  * **Scenario A (SIP, 2 requests):** `7,752` tokens (`7,497` in / `255` out, `2.348s`) -> **`3,066` tokens** (`2,765` in / `301` out, `1.619s`) — **`-60.4%` total tokens** (`-63.1%` input).
  * **Scenario B (Loan EMI, 2 requests):** **`2,908` tokens** (`2,756` in / `152` out, `1.430s`) -> exact `470.05` EMI and `1,921.64` theoretical interest.
  * **Scenario C (Missing params, 1 request):** **`1,744` tokens** (`1,645` in / `99` out, `0.694s`) -> `0` tools called, asked for rate & term.
  * **Scenario D (Conceptual, 1 request):** **`1,874` tokens** (`1,642` in / `232` out, `0.932s`) -> `0` tools called, concise explanation.
* **Sanitized Rate-Limit Header Awareness:** `GroqLLMProvider` captures `x-ratelimit-limit-*`, `x-ratelimit-remaining-*`, `x-ratelimit-reset-*`, and `retry-after` via `AsyncGroq.with_raw_response` and HTTP `429` error responses. `FinancialToolOrchestrator` proactively skips Round 2 when remaining token/request quota is insufficient, and `test_financial_tool_calling.py` paces between scenarios using `x-ratelimit-reset-tokens`.
* **Deterministic Result Formatter (`backend/app/tools/formatter.py`):** Provider-independent plain-text formatter covering all five calculators with exact Decimal preservation, currency-agnostic handling when omitted, nominal vs. EAR distinctions, theoretical vs. rounded loan totals, omitted optional field handling, and explicit non-AI scope notes. Automatically attached as `deterministic_summary` whenever a calculator succeeds but Round 2 fails, truncates, or is skipped due to quota.

### 5. Security Boundaries & Known Limitations

* **Security Boundaries:** Zero `eval`/`exec`/dynamic imports; strict `ToolRegistry` allowlist; client-supplied `tool`/`system`/`developer` roles rejected with HTTP `422`; raw provider exceptions, API keys, and internal `reasoning` tokens never exposed; deterministic calculator outputs always tagged `source="deterministic_calculator"` while AI prose carries `explanation_is_verified=False` and extracted inputs carry `inputs_are_verified=False`; frontend text rendering uses XSS-safe token parsing (`SafeFormattedText.tsx`, zero `dangerouslySetInnerHTML`).
* **Phase 3.4B Live Chat Integration (`ChatService` + `CalculationCard`):**
  * Controlled via `ENABLE_FINANCIAL_TOOLS=true` (default in local development; set `false` for non-tool Phase 2.4 direct mode).
  * `POST /chat` returns backward-compatible structured fields (`calculations`, `failed_tool_calls`, `orchestration_status`, `explanation_status`, `explanation_source`, `explanation_notice`, `deterministic_summary`, `inference_request_count`, `tool_rounds_executed`, `rate_limit_info`) synchronized with `shared/contracts/openapi.json` (`v0.3.4`) and `frontend/src/types/chat.ts`.
  * `CalculationCard.tsx` renders all numeric metrics strictly from structured exact-Decimal backend payloads (via pure string formatting in `frontend/src/lib/formatting.ts`), remaining currency-neutral unless an unambiguous single currency appears in the user's conversation.
  * Round-1 upstream failures map to HTTP `429`/`502`/`503`/`504`; Round-2 failures after a successful calculation preserve `calculations` + `deterministic_summary` (`explanation_status="deterministic_fallback"`); total tool failures return structured `failed_tool_calls` with zero LLM arithmetic substitution.
* **Phase 5.1 Numerical Safety, Structured Currency & Input Validation (`FC-001`, `FC-002`, `FC-015`):**
  * **64-Digit Decimal & Explicit Output Bounds (`backend/app/finance/models.py`):** Intermediate math runs at `64`-digit `Decimal` precision (`INTERNAL_DECIMAL_PRECISION = 64`). Outputs are bounded at `MAX_OUTPUT_MONETARY_AMOUNT = 10^24` (1 septillion) and `MAX_ESTIMATED_MONTHS_OUTPUT = 120,000` months (10,000 years), raising controlled `FinancialNumericalBoundsError` (`code="numerical_bounds_exceeded"`) instead of raw `decimal.InvalidOperation`.
  * **Separate Precision & Fixed-Point Serialization:** Monetary inputs (`<= 3dp`, exponent `[-12, 18]`), percentage rates (`<= 8dp`), and fractional durations (`<= 6dp`) follow separate precision rules. `validate_monetary_input_precision()` rejects sub-minor-unit monetary inputs (`100.004` at 2dp, `100.5` at 0dp JPY) with `FinancialPrecisionError` (`code="unsupported_monetary_precision"`), eliminating display paradoxes without silently altering user numbers. `format_decimal_fixed()` and frontend `normalizeFixedPointString()` guarantee bounded fixed-point output (never `1E+3`).
  * **Structured Backend Currency Pipeline (`backend/app/finance/currency.py`):** Supports `11` currencies with exact ISO 4217 minor-unit precision — `0` decimals (`JPY`, `KRW`), `2` decimals (`INR`, `USD`, `CAD`, `AUD`, `EUR`, `GBP`, `CNY`), and `3` decimals (`KWD`, `BHD`) — with zero external APIs or FX conversions. Compound expressions (`CAD $10,000`, `US$15,000`) resolve cleanly; bare `$`/`dollars` and `¥` remain `ambiguous_symbol` without assuming `USD` or `JPY`; currency-neutral inputs stay `unspecified`; currency never implies tax jurisdiction. Scoped follow-up inheritance reads contiguous same-topic prior **user** turns only. `CurrencyContext` propagates through `ToolDispatcher`, Round-2 JSON payloads, `ChatResponse.calculations[i].currency`, `shared/contracts/openapi.json`, and `CalculationCard.tsx` (conversation-wide frontend guessing removed from `ChatInterface.tsx`).
  * **Narrow Round-2 Currency-Drift Safeguard (`check_explanation_currency_consistency`):** Inspects numeric-associated currency markers in Round-2 AI prose (`₹ 14,444.88`, `$12,561.57`); on incompatible currency drift, discards the misleading explanation, preserves structured calculations, and returns the deterministic calculator summary (`code="currency_mismatch_fallback"`) with `0` extra LLM calls while permitting legitimate non-numeric educational mentions of other currencies.
  * **Deterministic Input Validation Boundary (`backend/app/finance/input_validation.py`):** Cross-checks LLM-extracted arguments against explicit user magnitudes (`lakh`/`crore`, Indian/Western commas), percentage rates, years-to-months conversions (including word numbers like `"five years"`), role anchors (`initial_investment` vs `monthly_contribution`, `existing_savings` vs `target_amount`), contribution timing, and ambiguous alternatives before calculator execution (`code="input_contradiction"` / `"ambiguous_input_values"`).
* **Known Limitations:**
  * Multi-step dependent calculations requiring the output of Tool 1 as the input to Tool 2 remain intentionally disallowed under the single-tool-round (`max_tool_rounds=1`) safety bound.
  * Currencies outside the `11`-currency registry are not special-cased; Finance Copilot performs zero FX conversion.
  * The narrow Round-2 currency safeguard checks numeric currency drift only and does not verify all numeric values or semantic claims (deferred to Phase 5.2).
  * Persistent storage, user authentication, and saved profiles are deferred to Phase 6.
