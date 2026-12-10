# Deterministic Financial Calculation Engine & Tool Layer Reference (Phases 3.1 – 3.2)

This document specifies the mathematical formulas, validated input bounds, outputs, assumptions, rounding conventions, transport serialization standards, and intentional limitations of the standalone calculation engine (`backend/app/finance/`) and its provider-independent tool execution layer (`backend/app/tools/`).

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
