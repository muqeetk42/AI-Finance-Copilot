# Human-Review Packet — Four Jurisdiction-Neutral Educational Documents (Phase 4.6)

> **Governance Notice:** None of the documents below have been automatically approved. All **20** real knowledge documents in `backend/data/knowledge/manifest.json` remain in `pending_human_review` status until a qualified human reviewer verifies each record individually, updates `review_status` to `"approved"`, and re-runs `backend/scripts/validate_knowledge_base.py`.

---

## Review Scope & Sign-Off Protocol

This packet prioritizes the **four `jurisdiction_neutral` evergreen SEC Investor.gov documents** so that, once manually audited and approved by a human reviewer, Finance Copilot's default **`STRICT`** policy can answer foundational non-regulatory questions (budgeting, compound interest / Rule of 72, high-interest debt, and diversification) without enabling `development_preview`.

For each document below, the reviewer should confirm:
1. **Source Fidelity:** Local excerpt faithfully represents the live canonical webpage without distorting caveats.
2. **Jurisdiction Neutrality:** Content is genuinely appropriate for `jurisdiction_neutral` (or flag/reclassify to `us` / add explicit caveats if U.S.-specific assumptions are too strong).
3. **Temporal & Factual Accuracy:** Rates, thresholds, and `"unknown"` publication dates are honestly labeled.
4. **Licensing Compliance:** U.S. Federal Government work under 17 U.S.C. § 105 (excluding third-party trademarks/graphics).

---

## Document 1 — Personal Budgeting & Net Worth (`sec-budgeting-finances-v1`)

| Field | Current Manifest Value | Human Action Required |
| --- | --- | --- |
| **Document ID** | `sec-budgeting-finances-v1` (v`1.0.0`) | Confirm ID & version |
| **Title / Publisher** | *Figure Out Your Finances* — U.S. SEC (Investor.gov) | Confirm publisher attribution |
| **Canonical URL** | `https://www.investor.gov/introduction-investing/investing-basics/save-and-invest/figure-out-your-finances` | Verify live page matches stored excerpt |
| **Stored Path** | `backend/data/knowledge/documents/sec/sec-budgeting-finances-v1.md` (7 lines) | Inspect verbatim |
| **SHA-256 Checksum** | `087ba275fedee76178239637381f3a861b46088a8e0ebbc77ff6b3a7f68dcf74` | Recompute only if edited |
| **Jurisdiction / Freshness** | `jurisdiction_neutral` / `evergreen` | Confirm neutral classification |
| **Pub / Updated / Retrieval** | `unknown` / `unknown` / `2026-12-12` | Confirm source displays no dates |
| **Review Status** | `pending_human_review` | `[ ] Approve` / `[ ] Revise` / `[ ] Reject` |

### Key Stored Passages (Lines 3–7)
- **Net worth statement (line 3):** *"Take an honest look at your entire financial situation — what you own and what you owe. This is a 'net worth statement.' ... Subtract your liabilities from your assets. If your assets are larger than your liabilities, you have a 'positive' net worth."*
- **Annual review & income/expense tracking (lines 5–7):** Recommends updating the net worth statement annually, tracking monthly household income and expenses including a dedicated savings/investing category, trimming discretionary expenses when cash flow is tight, and automating transfers (*"paying themselves first"*).

### Known Limitations & Observed Inconsistencies
- **No U.S. statutory agencies or currency symbols:** Cleanest candidate for immediate `jurisdiction_neutral` approval.
- **Minor formatting / wording notes:** Line 3 contains minor HTML glossary-link whitespace (`“ assets . ”`, `“ liabilities ”`), line 5 uses ASCII `--`, and line 7 uses the U.S. idiom `"paycheck"` (conceptually universal).
- **Content limitation:** General overview only; provides no specific budgeting ratio (e.g., 50/30/20) or regional banking/tax guidance.

---

## Document 2 — Compound Interest & Rule of 72 (`sec-compound-interest-v1`)

| Field | Current Manifest Value | Human Action Required |
| --- | --- | --- |
| **Document ID** | `sec-compound-interest-v1` (v`1.0.0`) | Confirm ID & version |
| **Title / Publisher** | *What is Compound Interest?* — U.S. SEC (Investor.gov) | Confirm publisher attribution |
| **Canonical URL** | `https://www.investor.gov/additional-resources/information/youth/teachers-classroom-resources/what-compound-interest` | Verify live page matches stored excerpt |
| **Stored Path** | `backend/data/knowledge/documents/sec/sec-compound-interest-v1.md` (16 lines) | Inspect verbatim |
| **SHA-256 Checksum** | `ed3aa26b246d66ea85d8aa07914cffd407444a909bc9ab0d3352c92964aa45e6` | Recompute only if edited |
| **Jurisdiction / Freshness** | `jurisdiction_neutral` / `evergreen` | Confirm whether illustrative `$` examples are acceptable for neutral math |
| **Pub / Updated / Retrieval** | `unknown` / `unknown` / `2026-12-12` | Confirm source displays no dates |
| **Review Status** | `pending_human_review` | `[ ] Approve` / `[ ] Revise` / `[ ] Reject` |

### Key Stored Passages (Lines 3–16)
- **Compounding definition & example (line 3):** *"Compound interest is the interest you earn on interest... if you have $100 and it earns 5% interest each year, you'll have $105 at the end of the first year. At the end of the second year, you'll have $110.25... in 10 years you'll have more than $162... and in 25 years you'll have almost $340"*. (Independently verified: `100 * 1.05^10 = 162.89`, `100 * 1.05^25 = 338.64`.)
- **Rule of 72 (line 7):** *"Simply divide the number 72 by your investment’s expected rate of return (interest rate). Assuming an expected rate of return of 9%, your investment will double in value about every 8 years (72 divided by 9 equals 8)."*
- **Classroom activities (lines 9–16):** Pizza savings exercise (`$2/day = $730/year`, 5% for 5 years = `$931.69`, 30 years = `$3,155.02` — both independently verified exact).

### Known Limitations & Observed Inconsistencies
- **Currency-symbol neutrality question:** Uses `$` and `"dime"` throughout illustrative math examples while tagged `jurisdiction_neutral`; reviewer must confirm whether `$` examples are acceptable for universal math concepts.
- **HTML extraction artifacts:** Line 3 lacks a trailing period (`almost $340`), and line 7 starts with a stray table pipe (` | The Rule of 72...`).
- **Low-utility classroom chunk (`lines 9-16`):** The `"Suggested student activities"` pizza section frequently retrieves as `[S2]` alongside the Rule of 72 (observed live in Phase 4.6 `E2E-H21`), adding token overhead without adding conceptual substance. Reviewer should decide whether to retain verbatim or trim classroom prompts and recompute SHA-256.
- **Missing accuracy-range caveats in raw text:** Lines 1–7 do not state the Rule of 72's approximation error at extreme rates (which prompted GPT-OSS 120B to add uncited parametric accuracy ranges `6%–12%` in live test `E2E-H21`).

---

## Document 3 — High-Interest Debt (`sec-high-interest-debt-v1`)

| Field | Current Manifest Value | Human Action Required |
| --- | --- | --- |
| **Document ID** | `sec-high-interest-debt-v1` (v`1.0.0`) | Confirm ID & version |
| **Title / Publisher** | *Pay Off Credit Cards or Other High Interest Debt* — U.S. SEC (Investor.gov) | Confirm publisher attribution |
| **Canonical URL** | `https://www.investor.gov/introduction-investing/investing-basics/save-and-invest/pay-credit-cards-or-other-high-interest` | Verify live page matches stored excerpt |
| **Stored Path** | `backend/data/knowledge/documents/sec/sec-high-interest-debt-v1.md` (17 lines) | Inspect verbatim |
| **SHA-256 Checksum** | `f21e3c90f1128cd39eecdf5d5b6b1e34e2181b597a73e469c0938e98555ee078` | Recompute only if edited |
| **Jurisdiction / Freshness** | `jurisdiction_neutral` / `evergreen` | **CRITICAL CHECK:** Review 8% threshold & tax-deductibility sentence |
| **Pub / Updated / Retrieval** | `unknown` / `unknown` / `2026-12-12` | Confirm source displays no dates |
| **Review Status** | `pending_human_review` | `[ ] Approve` / `[ ] Revise` / `[ ] Reject` |

### Key Stored Passages (Lines 3–17)
- **Core payoff principle (line 3):** *"No investment strategy pays off as well as, or with less risk than, eliminating high interest debt. Most credit cards charge high interest rates -- as much as 18% or more - if you don’t pay off your balance in full each month."*
- **Avalanche debt-payoff order (line 17):** *"If you’ve got unpaid balances on several credit cards, you should first pay down the card that charges the highest rate... while still paying the minimum on your other cards. The same advice goes for any other high-interest debt (about 8% or above), which does not offer any tax advantages."*

### Known Limitations & Observed Inconsistencies (Requires Careful Human Review!)
- **Jurisdiction & macro-rate sensitivity on line 17 (`about 8% or above`, `does not offer any tax advantages`):**
  1. Interest-deductibility rules vary significantly by country (e.g., U.S. mortgage/student-loan interest vs. Indian home-loan Section 24(b) rules), making `"which does not offer any tax advantages"` jurisdiction-sensitive.
  2. An `"8% or above"` high-interest threshold is U.S.-calibrated: in higher-inflation economies such as India, standard secured home or education loans often sit around `8%–10%` nominal.
  3. **Recommendation for human reviewer:** Either reclassify to `jurisdiction: "us"` OR add an explicit jurisdiction/inflation caveat to `known_limitations` before approving under `jurisdiction_neutral`.
- **Dated rate wording on line 3 (`as much as 18% or more`):** Modern credit-card APRs in both the US and India commonly exceed `20%–42%`; `"as much as 18% or more"` reflects older SEC phrasing while `publication_date` is `unknown`.
- **Absolute wording (`eliminating all credit card debt before investing`):** Useful rule of thumb, but does not discuss nuances such as employer-matched retirement contributions or emergency liquidity.

---

## Document 4 — Asset Allocation & Diversification (`sec-asset-allocation-diversification-v1`)

| Field | Current Manifest Value | Human Action Required |
| --- | --- | --- |
| **Document ID** | `sec-asset-allocation-diversification-v1` (v`1.0.0`) | Confirm ID & version |
| **Title / Publisher** | *Asset Allocation and Diversification* — U.S. SEC (Investor.gov) | Confirm publisher attribution |
| **Canonical URL** | `https://www.investor.gov/introduction-investing/getting-started/asset-allocation` | Verify live page matches stored excerpt |
| **Stored Path** | `backend/data/knowledge/documents/sec/sec-asset-allocation-diversification-v1.md` (39 lines) | Inspect verbatim |
| **SHA-256 Checksum** | `bc0f13255f4f3b67e228a419109851274871bfc38c98bf8fa82ce14fe6d1b3bb` | Recompute only if edited |
| **Jurisdiction / Freshness** | `jurisdiction_neutral` / `evergreen` | Confirm neutral classification vs U.S. `"investment companies"` wording |
| **Pub / Updated / Retrieval** | `unknown` / `unknown` / `2026-12-12` | Confirm source displays no dates |
| **Review Status** | `pending_human_review` | `[ ] Approve` / `[ ] Revise` / `[ ] Reject` |

### Key Stored Passages (Lines 9–39)
- **Asset allocation, time horizon & risk tolerance (lines 9–13):** Explains dividing investments across stocks, bonds, and cash based on investing timeframe and willingness/ability to bear loss.
- **Rebalancing & target date funds (lines 19–27):** Explains restoring target weights (e.g., 60% stocks drifting to 80%) on a periodic or threshold basis, and notes automatic rebalancing inside target date funds.
- **Diversification & limitations (lines 29–39):** *"spreading money among different investments to reduce risk... 'Don’t put all your eggs in one basket.'"* Covers both cross-asset and intra-asset sector diversification, notes mutual funds/ETFs as pooling tools, and warns explicitly (line 39) that narrowly focused single-sector funds may fail to diversify and that investors should check overlapping top holdings across multiple funds.

### Known Limitations & Observed Inconsistencies
- **Missing explicit "no guarantee against loss" sentence inside raw text:** `manifest.json` lists `"diversification and asset allocation do not guarantee profit or protect against market loss"` under `known_limitations`, but that exact sentence does **not** appear in lines 1–39 of the stored Markdown file (meaning grounded answers citing only the retrieved chunks do not receive that caveat verbatim from the chunk text).
- **U.S. regulatory vocabulary on lines 27 & 37:** Uses `"target date fund"`, `"investment adviser"`, and `"investment companies"` (U.S. SEC statutory phrasing). Conceptually applicable globally, though reviewer should confirm `jurisdiction_neutral` acceptability.
- **Minor extraction artifacts:** Lines 3–5 retain two in-page TOC jump lines (`What is asset allocation?` / `What is diversification?`, safely filtered out by `chunking.py` at index time), and lines 9/11/13/27/37 contain stray spaces before punctuation (`stocks , bonds ,`, `(ETFs) .`).
