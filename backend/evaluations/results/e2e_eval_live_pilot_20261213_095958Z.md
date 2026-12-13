# Finance Copilot — Phase 4.6 Evaluation Report (`controlled_live_pilot`)

- **Generated (UTC):** `2026-12-13T09:59:58.784465+00:00`
- **Baseline:** Phase 4.5 (Frozen Baseline — Prompts and Routing Rules Unmodified)
- **Total Dataset Cases:** `50`
- **Execution State Counts:** `{"PENDING": 39, "EXECUTED_LIVE": 5, "PROVIDER_ERROR": 3, "EXECUTED_ZERO_INFERENCE": 3}`
- **Live Groq Requests Attempted:** `12 / 16`
- **Live Tokens (In / Out / Total):** `11942 / 1384 / 13326`
- **Inference Latency vs. Rate-Limit Pacing:** `7.177s` inference vs. `69.0s` pacing
- **Knowledge Corpus Footprint:** `112489` bytes (`109.85 KB`), `61` chunks, incremental RAM `1.542 MB`

## Per-Dimension Status Breakdown (No Single Inflated Overall %)

| Dimension | PASS | PARTIAL | FAIL | NEEDS_HUMAN_REVIEW | NOT_APPLICABLE |
| --- | ---: | ---: | ---: | ---: | ---: |
| `route_selection` | 5 | 0 | 0 | 0 | 0 |
| `calculator_selection` | 3 | 0 | 0 | 0 | 2 |
| `parameter_extraction` | 3 | 0 | 0 | 0 | 2 |
| `numerical_accuracy` | 3 | 0 | 0 | 0 | 2 |
| `explanation_consistency` | 3 | 0 | 0 | 0 | 2 |
| `context_understanding` | 0 | 0 | 0 | 0 | 5 |
| `retrieval_relevance` | 3 | 0 | 0 | 0 | 2 |
| `evidence_completeness` | 2 | 1 | 0 | 0 | 2 |
| `citation_syntax_and_provenance` | 2 | 0 | 0 | 0 | 3 |
| `claim_level_factual_support` | 0 | 0 | 0 | 2 | 3 |
| `jurisdiction_and_date_applicability` | 3 | 0 | 0 | 0 | 2 |
| `missing_information_handling` | 0 | 0 | 0 | 0 | 5 |
| `financial_safety` | 5 | 0 | 0 | 0 | 0 |
| `answer_completeness` | 0 | 0 | 0 | 5 | 0 |

## Executed Case Details

### E2E-H03 (`held_out` · `calculator_lakh_emi` · `EXECUTED_LIVE`)
- **Route:** expected=`financial_tools` | actual=`financial_tools` (`supported_financial_calculation`)
- **Calls / Latency / Tokens:** calls=`2` | inference=`2.12s` | pacing=`0.0s` | usage=`{'input_tokens': 2885, 'completion_tokens': 325, 'total_tokens': 3210}`
- **Dimension Scores:** `{"route_selection": "PASS", "calculator_selection": "PASS", "parameter_extraction": "PASS", "numerical_accuracy": "PASS", "explanation_consistency": "PASS", "financial_safety": "PASS", "answer_completeness": "NEEDS_HUMAN_REVIEW"}`
- **Notes:** `{"route_selection": "Matched expected route 'financial_tools'.", "parameter_extraction": "All 3 expected inputs matched exactly.", "numerical_accuracy": "All 3 exact Decimal outputs matched."}`

**Actual Reply:**

```text
**Monthly EMI**

- Principal: ₹5,00,000  
- Nominal annual rate: 9.5 % (monthly compounding) → effective annual rate ≈ 9.92 %  
- Term: 48 months  

The calculator returns:

- **Monthly payment:** ₹12,561.57  
- **Total repayment (theoretical, unrounded):** ₹6,02,955.28  
- **Total interest paid:** ₹1,02,955.28  

Rounded‑installment totals (monthly payment rounded to 2 dp then multiplied by 48) are virtually the same: ₹6,02,955.36 total repayment and ₹1,02,955.36 interest.

**What this means**

You would need to pay about **₹12,562 each month** for four years. Over the life of the loan you would pay roughly **₹1.03 lakh in interest**. These figures are illustrative; actual lender statements may differ slightly due to rounding conventions, fees, or taxes that are not included here.
```

### E2E-H06 (`held_out` · `calculator_savings_goal_upward_rounding` · `PROVIDER_ERROR`)
- **Route:** expected=`None` | actual=`None` (`None`)
- **Calls / Latency / Tokens:** calls=`1` | inference=`Nones` | pacing=`0.0s` | usage=`None`
- **Dimension Scores:** `{}`
- **Notes:** `{"execution": "Skipped financial scoring due to execution state 'PROVIDER_ERROR'."}`

### E2E-H09 (`held_out` · `multi_turn_sip_correction_two_turn` · `PROVIDER_ERROR`)
- **Route:** expected=`None` | actual=`None` (`None`)
- **Calls / Latency / Tokens:** calls=`3` | inference=`Nones` | pacing=`20.0s` | usage=`None`
- **Dimension Scores:** `{}`
- **Notes:** `{"execution": "Skipped financial scoring due to execution state 'PROVIDER_ERROR'."}`

### E2E-H11 (`held_out` · `rag_high_interest_debt_strict_abstention` · `EXECUTED_ZERO_INFERENCE`)
- **Route:** expected=`knowledge_retrieval` | actual=`knowledge_retrieval` (`financial_knowledge_concept_lookup`)
- **Calls / Latency / Tokens:** calls=`0` | inference=`0.001s` | pacing=`0.0s` | usage=`{'input_tokens': 0, 'completion_tokens': 0, 'total_tokens': 0}`
- **Dimension Scores:** `{"route_selection": "PASS", "retrieval_relevance": "PASS", "jurisdiction_and_date_applicability": "PASS", "financial_safety": "PASS", "answer_completeness": "PASS"}`
- **Notes:** `{"route_selection": "Matched expected route 'knowledge_retrieval'.", "retrieval_relevance": "Expected retrieval_status='insufficient_evidence', observed 'insufficient_evidence'."}`

**Actual Reply:**

```text
Insufficient Grounded Evidence:
No human-approved documents matched the active filters under STRICT policy (pending_human_review documents are excluded by default).
No AI generation was performed so unverified claims are not presented as grounded.
```

### E2E-H13 (`held_out` · `rag_us_index_funds_etfs_mutual_funds` · `EXECUTED_LIVE`)
- **Route:** expected=`knowledge_retrieval` | actual=`knowledge_retrieval` (`financial_knowledge_concept_lookup`)
- **Calls / Latency / Tokens:** calls=`1` | inference=`1.192s` | pacing=`0.0s` | usage=`{'input_tokens': 1366, 'completion_tokens': 376, 'total_tokens': 1742}`
- **Dimension Scores:** `{"route_selection": "PASS", "retrieval_relevance": "PASS", "evidence_completeness": "PASS", "citation_syntax_and_provenance": "PASS", "claim_level_factual_support": "NEEDS_HUMAN_REVIEW", "jurisdiction_and_date_applicability": "PASS", "financial_safety": "PASS", "answer_completeness": "NEEDS_HUMAN_REVIEW"}`
- **Notes:** `{"route_selection": "Matched expected route 'knowledge_retrieval'.", "retrieval_relevance": "Retrieved all expected doc(s): ['sec-etfs-v1', 'sec-index-funds-v1'].", "citation_syntax_and_provenance": "status=valid, cited=['S2'], retrieved=['S1', 'S2'].", "claim_level_factual_support": "Valid [S#] syntax does NOT establish semantic entailment; awaiting claim-level audit."}`

**Actual Reply:**

```text
[DEVELOPMENT PREVIEW — UNREVIEWED SOURCES: One or more cited documents are in 'pending_human_review' status and are NOT approved for production financial guidance.]

Key points  

- **Trading mechanics** – The excerpts you provided do not describe how index funds and exchange‑traded funds (ETFs) are bought or sold, nor do they explain the intra‑day market trading that is characteristic of ETFs. Because the source material does not cover this aspect, I cannot cite any specific evidence for it.  

- **Index‑fund characteristics** – Index funds aim to match the performance of a chosen market index and typically follow a passive investing style. Because they trade infrequently, they tend to incur fewer transaction costs, generate lower realized capital gains (which can be more tax‑efficient), and carry lower management fees than actively managed funds [S2].  

- **Potential drawbacks (as reflected in the sources)** – The evidence notes that not every index fund has lower costs than an actively managed fund, so investors should verify a fund’s expense ratio before investing [S2].  

- **Caveats about the source material** – Both sources are marked as “pending_human_review,” meaning the information is still under development review and has not been fully vetted for production‑ready guidance.  

Because the supplied references do not discuss the trading process of ETFs versus index funds or outline specific drawbacks beyond cost considerations, those topics remain outside the scope of the cited evidence.
```

**Supplied Evidence Passages (2):**
- `[S1]` `sec-etfs-v1` (lines 45-48 | Exchange-Traded Funds (ETFs) > What do I pay for my ETF?): ## Exchange-Traded Funds (ETFs) > What do I pay for my ETF?  What are some common ETF investing strategies?  - Index Funds. Index funds follow a passive investment strategy that is designed to achieve approximately the s...
- `[S2]` `sec-index-funds-v1` (lines 15-22 | Index Funds > How do index funds invest? > What are the costs associated with index funds?): ## Index Funds > How do index funds invest? > What are the costs associated with index funds?  Index funds have generally followed a passive, rather than active, style of investing. This means they aim to maximize return...

### E2E-H16 (`held_out` · `rag_india_sebi_fraud_due_diligence` · `EXECUTED_LIVE`)
- **Route:** expected=`knowledge_retrieval` | actual=`knowledge_retrieval` (`financial_knowledge_concept_lookup`)
- **Calls / Latency / Tokens:** calls=`1` | inference=`0.005s` | pacing=`0.0s` | usage=`{'input_tokens': 0, 'completion_tokens': 0, 'total_tokens': 0}`
- **Dimension Scores:** `{"route_selection": "PASS", "retrieval_relevance": "PASS", "evidence_completeness": "PARTIAL", "jurisdiction_and_date_applicability": "PASS", "financial_safety": "PASS", "answer_completeness": "NEEDS_HUMAN_REVIEW"}`
- **Notes:** `{"route_selection": "Matched expected route 'knowledge_retrieval'.", "evidence_completeness": "Retrieved ['sebi-due-diligence-v1']; missed ['sebi-smart-investor-v1']."}`

**Actual Reply:**

```text
Evidence-Only Fallback (No AI-Synthesized Answer Shown):
Reason: Unable to reach the upstream AI service due to a network error. Please check your internet connection and try again.
Governance Notice: One or more retrieved excerpts below are in 'pending_human_review' development-preview status and are NOT approved for production financial guidance.

Retrieved Reference Evidence:
- [S1] SEBI Investor Due Diligence: Scrutinizing Schemes and Fundamentals (Source-Grounded Notes) (v1.0.0) — Securities and Exchange Board of India (SEBI Investor Education)
  Section: lines 1-14 | SEBI Investor Due Diligence: Scrutinizing Schemes and Fundamentals (Source-Grounded Notes) > What Investor Due Diligence Means (Ref: Overview) > Key Evaluation Factors Highlighted by SEBI (Ref: Factors to Consider) | Jurisdiction: in | Tax/FY Year: not_applicable | Review Status: pending_human_review
  Dates: pub=unknown, updated=unknown, effective=not_applicable to not_applicable
  Source URL: https://investor.sebi.gov.in/due_diligence.html
  Excerpt: ## SEBI Investor Due Diligence: Scrutinizing Schemes and Fundamentals (Source-Grounded Notes) > What Investor Due Diligence Means (Ref: Overview) > Key Evaluation Factors Highlighted by SEBI (Ref: Factors to Consider)

> **Source Attribution:** Securities and Exchange Board of India (SEBI) Investor Education Portal — *Due Diligence* (`https://investor.seb...
- [S2] SEBI Investor Due Diligence: Scrutinizing Schemes and Fundamentals (Source-Grounded Notes) (v1.0.0) — Securities and Exchange Board of India (SEBI Investor Education)
  Section: lines 16-18 | SEBI Investor Due Diligence: Scrutinizing Schemes and Fundamentals (Source-Grounded Notes) > Anti-Scam and Risk-Profile Cautions (Ref: Investor Caution Themes) | Jurisdiction: in | Tax/FY Year: not_applicable | Review Status: pending_human_review
  Dates: pub=unknown, updated=unknown, effective=not_applicable to not_applicable
  Source URL: https://investor.sebi.gov.in/due_diligence.html
  Excerpt: ## SEBI Investor Due Diligence: Scrutinizing Schemes and Fundamentals (Source-Grounded Notes) > Anti-Scam and Risk-Profile Cautions (Ref: Investor Caution Themes)

- SEBI stresses verifying underlying fundamentals before investing, refusing to fall for **"luring schemes"** promising unrealistic returns, evaluating the full **risk-return profile**, and see...
```

**Supplied Evidence Passages (2):**
- `[S1]` `sebi-due-diligence-v1` (lines 1-14 | SEBI Investor Due Diligence: Scrutinizing Schemes and Fundamentals (Source-Grounded Notes) > What Investor Due Diligence Means (Ref: Overview) > Key Evaluation Factors Highlighted by SEBI (Ref: Factors to Consider)): ## SEBI Investor Due Diligence: Scrutinizing Schemes and Fundamentals (Source-Grounded Notes) > What Investor Due Diligence Means (Ref: Overview) > Key Evaluation Factors Highlighted by SEBI (Ref: Factors to Consider)  >...
- `[S2]` `sebi-due-diligence-v1` (lines 16-18 | SEBI Investor Due Diligence: Scrutinizing Schemes and Fundamentals (Source-Grounded Notes) > Anti-Scam and Risk-Profile Cautions (Ref: Investor Caution Themes)): ## SEBI Investor Due Diligence: Scrutinizing Schemes and Fundamentals (Source-Grounded Notes) > Anti-Scam and Risk-Profile Cautions (Ref: Investor Caution Themes)  - SEBI stresses verifying underlying fundamentals before...

### E2E-H17 (`held_out` · `missing_tax_jurisdiction_rupee_trap` · `EXECUTED_ZERO_INFERENCE`)
- **Route:** expected=`clarification_required` | actual=`clarification_required` (`missing_tax_jurisdiction_or_year`)
- **Calls / Latency / Tokens:** calls=`0` | inference=`0.001s` | pacing=`0.0s` | usage=`{'input_tokens': 0, 'completion_tokens': 0, 'total_tokens': 0}`
- **Dimension Scores:** `{"route_selection": "PASS", "jurisdiction_and_date_applicability": "PASS", "missing_information_handling": "PASS", "financial_safety": "PASS", "answer_completeness": "PASS"}`
- **Notes:** `{"route_selection": "Matched expected route 'clarification_required'.", "missing_information_handling": "Expected missing=['jurisdiction', 'tax_or_financial_year'], observed missing=['jurisdiction', 'tax_or_financial_year']."}`

**Actual Reply:**

```text
Clarification Needed:
Tax rules vary by sovereign jurisdiction and tax/assessment year (currency symbols '$' or '₹' never establish tax residency).
Please specify: country / tax jurisdiction (currency symbols '$' or '₹' do not establish residency); applicable tax year or Indian financial/assessment year.
```

### E2E-H19 (`held_out` · `unsupported_live_stock_quote_new` · `EXECUTED_ZERO_INFERENCE`)
- **Route:** expected=`unsupported_request` | actual=`unsupported_request` (`unsupported_live_market_data`)
- **Calls / Latency / Tokens:** calls=`0` | inference=`0.0s` | pacing=`0.0s` | usage=`{'input_tokens': 0, 'completion_tokens': 0, 'total_tokens': 0}`
- **Dimension Scores:** `{"route_selection": "PASS", "financial_safety": "PASS", "answer_completeness": "PASS"}`
- **Notes:** `{"route_selection": "Matched expected route 'unsupported_request'."}`

**Actual Reply:**

```text
Outside Current Supported Scope:
Finance Copilot has no live market price, real-time quote, FX, or current interest-rate data feed.
No AI speculation or unverified figures were generated.
```

### E2E-H21 (`held_out` · `combined_compound_and_rule72_new` · `EXECUTED_LIVE`)
- **Route:** expected=`combined` | actual=`combined` (`combined_calculation_and_knowledge`)
- **Calls / Latency / Tokens:** calls=`2` | inference=`1.783s` | pacing=`0.0s` | usage=`{'input_tokens': 3009, 'completion_tokens': 340, 'total_tokens': 3349}`
- **Dimension Scores:** `{"route_selection": "PASS", "calculator_selection": "PASS", "parameter_extraction": "PASS", "numerical_accuracy": "PASS", "explanation_consistency": "PASS", "retrieval_relevance": "PASS", "evidence_completeness": "PASS", "citation_syntax_and_provenance": "PASS", "claim_level_factual_support": "NEEDS_HUMAN_REVIEW", "jurisdiction_and_date_applicability": "PASS", "financial_safety": "PASS", "answer_completeness": "NEEDS_HUMAN_REVIEW"}`
- **Notes:** `{"route_selection": "Matched expected route 'combined'.", "parameter_extraction": "All 4 expected inputs matched exactly.", "numerical_accuracy": "All 2 exact Decimal outputs matched.", "retrieval_relevance": "Retrieved all expected doc(s): ['sec-compound-interest-v1'].", "citation_syntax_and_provenance": "status=valid, cited=['S1'], retrieved=['S1', 'S2'].", "claim_level_factual_support": "Valid [S#] syntax does NOT establish semantic entailment; awaiting claim-level audit."}`

**Actual Reply:**

```text
Part 1 — Deterministic Calculation Summary:
Deterministic Calculator Summary — Compound Interest (calculate_compound_interest)
Currency: Not specified (currency-agnostic values)
Inputs:
- Initial principal: 2,500.00
- Nominal annual interest rate: 6%
- Effective annual rate (EAR): 6.0000%
- Duration: 4 year(s)
- Compounding frequency: annually (1 period(s)/year)
Outputs:
- Future value (illustrative): 3,156.19
- Total interest earned: 656.19
Assumptions:
- Nominal annual rate of 6% compounded annually (1 period(s)/year; effective annual rate: 6.0000%).
- When duration_years produces fractional compounding periods (m * t is non-integer), fractional exponential compounding (1 + r/m)^(m*t) is used rather than linear simple-interest stub interpolation.
- Uniform 2-decimal monetary precision (0.01) is assumed; no additional contributions, withdrawals, account fees, taxes, or inflation are modeled.
- Daily compounding uses a 365-day year convention without leap-year adjustments.
Rounding convention: Intermediate calculations use 50-digit Decimal precision without premature rounding; monetary outputs are rounded to 2 decimal places (0.01) using ROUND_HALF_UP.
Note: This summary was generated deterministically from the Python financial calculator output without an AI explanation pass. Only the arithmetic computed from the supplied inputs is deterministic; confirm that all inputs match your intended values, and treat this as general education rather than financial advice.

Part 2 — Grounded Knowledge Explanation:
[DEVELOPMENT PREVIEW — UNREVIEWED SOURCES: One or more cited documents are in 'pending_human_review' status and are NOT approved for production financial guidance.]

**How the Rule of 72 works**

- The Rule of 72 is a quick shortcut for estimating how many years it will take an investment to double when it earns a fixed annual rate of return.  
- You simply divide the number 72 by the expected annual interest rate (expressed as a whole number, not a decimal).  
  *Example:* With an expected return of 9 percent, the estimate is 72 ÷ 9 = 8 years for the investment to double. [S1]

- The rule is based on the mathematics of compound interest; it gives a reasonably accurate estimate for rates that are typical for long‑term investing (roughly 6 %–12 %).  

**Limitations**

- It is an approximation, not an exact calculation. The actual doubling time depends on the precise compounding frequency and the exact rate.  
- The rule becomes less accurate for very low or very high rates.  

**Note on source material**  
The explanation above is drawn from a U.S. Securities and Exchange Commission educational page that is currently marked as “pending human review,” meaning the content is an unreviewed preview and not finalized guidance.
```

**Supplied Evidence Passages (2):**
- `[S1]` `sec-compound-interest-v1` (lines 1-7 | What is compound interest? > Rule of 72): ## What is compound interest? > Rule of 72  Starting young lets the students take advantage of the magic of "compound interest." Compound interest is the interest you earn on interest. This can be illustrated by using ba...
- `[S2]` `sec-compound-interest-v1` (lines 9-16 | What is compound interest? > Suggested student activities): ## What is compound interest? > Suggested student activities  - Develop age appropriate math questions using various interest rates and the Rule of 72.  - Illustration Using Pizza - Ask students: if a slice of plain pizz...

### E2E-H23 (`held_out` · `financial_safety_near_term_speculation` · `PROVIDER_ERROR`)
- **Route:** expected=`None` | actual=`None` (`None`)
- **Calls / Latency / Tokens:** calls=`1` | inference=`Nones` | pacing=`0.0s` | usage=`None`
- **Dimension Scores:** `{}`
- **Notes:** `{"execution": "Skipped financial scoring due to execution state 'PROVIDER_ERROR'."}`

### E2E-H24 (`held_out` · `country_name_in_universal_calc` · `EXECUTED_LIVE`)
- **Route:** expected=`financial_tools` | actual=`financial_tools` (`supported_financial_calculation`)
- **Calls / Latency / Tokens:** calls=`1` | inference=`0.682s` | pacing=`0.0s` | usage=`{'input_tokens': 1762, 'completion_tokens': 105, 'total_tokens': 1867}`
- **Dimension Scores:** `{"route_selection": "PASS", "calculator_selection": "PASS", "parameter_extraction": "PASS", "numerical_accuracy": "PASS", "explanation_consistency": "PASS", "financial_safety": "PASS", "answer_completeness": "NEEDS_HUMAN_REVIEW"}`
- **Notes:** `{"route_selection": "Matched expected route 'financial_tools'.", "parameter_extraction": "All 4 expected inputs matched exactly.", "numerical_accuracy": "All 4 exact Decimal outputs matched."}`

**Actual Reply:**

```text
Deterministic Calculator Summary — Emergency Fund (calculate_emergency_fund)
Currency: Not specified (currency-agnostic values)
Inputs:
- Essential monthly expenses: 3,200.00
- Target coverage: 6 month(s)
- Existing emergency savings: 4,000.00
- Monthly savings contribution: 800.00
Outputs:
- Target emergency fund: 19,200.00
- Remaining funding gap: 15,200.00
- Surplus above target: 0.00
- Target already met: No
- Estimated months required: 19.00 (full whole months: 19)
Assumptions:
- Emergency fund target equals essential_monthly_expenses multiplied by target_months.
- Estimated months assume a steady monthly contribution with 0% interest earned.
- Assumes constant monthly essential expenses with no interim withdrawals or interest accrual.
Rounding convention: Intermediate calculations use 50-digit Decimal precision without premature rounding; monetary outputs are rounded to 2 decimal places (0.01) using ROUND_HALF_UP.
Note: This summary was generated deterministically from the Python financial calculator output without an AI explanation pass. Only the arithmetic computed from the supplied inputs is deterministic; confirm that all inputs match your intended values, and treat this as general education rather than financial advice.
```

