# Finance Copilot — Authoritative Financial Knowledge Base & Local Retrieval Engine (Phase 4.1–4.2)

This document defines the architecture, metadata schema, jurisdiction/freshness governance, copyright policy, deterministic heading-aware chunking, Okapi BM25 lexical retrieval engine, validation workflow, and human-review checklist for Finance Copilot's curated local financial knowledge base.

> **Phase 4.2 Scope Boundary:** This subsystem provides standalone offline document curation, governance validation, heading-aware chunking, in-memory Okapi BM25 lexical indexing, and metadata-first local retrieval only. Grounded LLM prompt integration (`/chat`), embeddings, vector databases, external retrieval services, and frontend UI changes remain intentionally deferred to Phase 4.3+.

---

## 1. Architecture & Isolation

The knowledge and retrieval package is completely independent of the Groq SDK, FastAPI routes, financial calculators (`backend/app/finance/`), tool orchestration (`backend/app/tools/`), embeddings, vector stores, and frontend UI (`frontend/`), verified continuously via AST import tests in [test_knowledge.py](../backend/tests/test_knowledge.py) and [test_retrieval.py](../backend/tests/test_retrieval.py).

```text
backend/
├── app/knowledge/
│   ├── __init__.py          # Public exports (Phase 4.1 + Phase 4.2)
│   ├── models.py            # Strict Pydantic metadata, ApplicabilityStatus, tax-year matching & review flags
│   ├── validation.py        # Safe path containment, SHA-256 verification, duplicate & governance audit checks
│   ├── loader.py            # Local-only UTF-8 file & manifest loader
│   ├── catalog.py           # Multi-axis local KnowledgeCatalog & historical version lineage
│   ├── retrieval_models.py  # Chunk, filter, policy, citation, hit, result & resource telemetry models
│   ├── chunking.py          # Deterministic heading-aware Markdown chunker (250-400 est. tokens, line provenance)
│   ├── ranking.py           # Pure-Python Okapi BM25 tokenizer (NFKC, negations kept) & scoring math
│   ├── indexing.py          # In-memory LocalBM25Index, SHA-256 rebuild detection & RAM telemetry
│   └── retrieval.py         # Metadata-first LocalKnowledgeRetriever, guardrails, dedup & token-budget pruning
├── data/knowledge/
│   ├── manifest.json        # Versioned catalog index + transparently logged acquisition failures (46,122 bytes)
│   └── documents/           # 20 curated authoritative Markdown documents (66,367 bytes / 64.81 KB)
│       ├── sec/             # 11 U.S. SEC Investor.gov cleaned public-domain excerpts
│       ├── irs/             # 3 U.S. IRS cleaned public-domain excerpts
│       ├── rbi/             # 2 Reserve Bank of India copyright-respecting source-grounded FAQ notes
│       ├── sebi/            # 2 SEBI Investor Education source-grounded notes
│       └── incometax_in/    # 2 Income Tax Department of India (AY 2026-27) source-grounded notes
├── evaluations/
│   └── knowledge_retrieval_benchmark.json  # 21 independently labelled dev (10) & held-out (11) retrieval queries
├── scripts/
│   ├── validate_knowledge_base.py   # Offline Phase 4.1 catalog governance validator CLI
│   └── test_knowledge_retrieval.py  # Offline Phase 4.2 retrieval benchmark & ad-hoc query CLI
└── tests/
    ├── test_knowledge.py    # Offline Phase 4.1 metadata, integrity, freshness & isolation tests
    └── test_retrieval.py    # Offline Phase 4.2 chunking, BM25, policy, security & benchmark tests
```

---

## 2. Approved Authoritative Publishers & Copyright Policy

Only official government agencies and statutory financial regulators in `APPROVED_SOURCE_DOMAINS` are permitted:

| Publisher | Approved Domain(s) | Representation Policy | Usage / Copyright Treatment |
| --- | --- | --- | --- |
| **U.S. Securities and Exchange Commission (Investor.gov)** | `www.investor.gov`, `investor.gov` | `official_html_excerpt` | U.S. Federal Government work generally in the public domain under 17 U.S.C. § 105 (excluding third-party trademarks/graphics); cleaned HTML prose with canonical URL attribution. |
| **U.S. Internal Revenue Service (IRS)** | `www.irs.gov`, `irs.gov` | `official_html_excerpt` | U.S. Federal Government work generally in the public domain under 17 U.S.C. § 105; cleaned HTML prose with canonical URL and official last-reviewed date attribution. |
| **Reserve Bank of India (RBI)** | `www.rbi.org.in`, `rbi.org.in` | `official_faq_notes` | Portal displays `© Reserve Bank of India. All Rights Reserved.` Original prose is **not** copied verbatim; stored as concise, original source-grounded notes with exact Q&A references. |
| **SEBI Investor Education** | `investor.sebi.gov.in`, `www.sebi.gov.in` | `source_grounded_notes` | Subject to SEBI portal terms/copyright; stored as concise, original source-grounded notes referencing exact SEBI page sections. |
| **Income Tax Department of India** | `www.incometax.gov.in`, `incometax.gov.in`, `www.incometaxindia.gov.in` | `source_grounded_notes` | Subject to Government of India / portal terms; stored as concise, original source-grounded notes referencing exact AY 2026-27 sections and statutory disclaimers. |

---

## 3. Jurisdiction, Freshness & Governance Rules (Updated in Phase 4.2)

1. **Strict Sovereign Boundaries:**
   - Sources from `incometax.gov.in` / `incometaxindia.gov.in` **must** carry `jurisdiction = "in"`.
   - Sources from `irs.gov` **must** carry `jurisdiction = "us"`.
   - `jurisdiction_neutral` is permitted **only** when the actual document text expresses universal financial principles with zero country-specific regulators, statutory programs, or deposit-insurance bodies (e.g., budgeting cash flow, compound interest math, high-interest debt principle, diversification/rebalancing). U.S.-specific documents are never silently relabeled as jurisdiction-neutral.
   - **Currency symbols (`$`, `₹`) never establish tax jurisdiction or residency** (`currency_symbol_establishes_jurisdiction()` always returns `False`).
2. **Explicit Date Taxonomy (No Silent Inference):**
   - Metadata strictly separates: `publication_date`, `last_updated_date`, `retrieval_date`, `effective_from`, `effective_until`, `applicable_tax_or_financial_year`, `review_status`, and `supersedes_document_id`.
   - Missing dates are stored explicitly as `"unknown"` (or `"not_applicable"` for non-tax evergreen documents). **A recent `retrieval_date` never implies regulatory currency.**
3. **Phase 4.2 Pre-Integration Governance Corrections:**
   - **Indian AY 2026-27 Filing Window vs. Statutory Effective Period:** `incometax-in-salaried-ay2026-27-v1` and `incometax-in-non-resident-ay2026-27-v1` previously stored inferred `effective_from="2025-04-01"` and `effective_until="2027-03-31"`. Because an Indian Assessment Year filing window is **not** equivalent to a statutory effective period (e.g., Section 6(1A) took effect from AY 2021-22), both fields were corrected to `"unknown"` with explicit `metadata_review_flags` while preserving `applicable_tax_or_financial_year = "AY 2026-27 (FY 2025-26)"`.
   - **RBI FAQ Display/Update Dates vs. Statutory Effective Dates:** `rbi-housing-loans-faq-v1` (`publication_date=2009-11-10`) and `rbi-card-transactions-faq-v1` (`last_updated_date=2023-05-11`) had their `effective_from` corrected to `"unknown"` with explicit `metadata_review_flags` so publication/update timestamps are never confused with statutory Master Direction effective dates.
   - **Historical Tax-Year Applicability (`ApplicabilityStatus`):** `irs-capital-gains-topic409-v1` (`Tax Year 2025`, `effective_until=2025-12-31`) is **expired** for current `2026-12-12` queries (`INSUFFICIENT_EVIDENCE` for Tax Year 2026), yet remains retrievable as `HISTORICAL_TAX_YEAR_MATCH` (`is_historical=True` + explicit non-current `freshness_warning`) **only** when a user explicitly asks for Tax Year 2025.
   - **Superseded / Explicitly Expired / Rejected Revocation:** Documents with `review_status` in `{superseded, expired, rejected}` are **always** excluded — even when an explicit historical year matches.
4. **Honest Review Status & Two Explicit Retrieval Policies:**
   - All 20 acquired documents remain in `review_status = "pending_human_review"` and are **never** automatically promoted to `approved`.
   - **`RetrievalPolicy.STRICT` (Default):** Permits `review_status == "approved"` documents only. On the current unreviewed corpus, returns `RetrievalStatus.INSUFFICIENT_EVIDENCE` cleanly.
   - **`RetrievalPolicy.DEVELOPMENT_PREVIEW`:** Permits `approved` + `pending_human_review` strictly for offline development and retrieval evaluation, flagging every unreviewed chunk (`is_preview_unreviewed=True`, `approved_for_production_use=False`, `DEVELOPMENT_PREVIEW_ONLY` governance notice) while preserving all jurisdiction, tax-year, and supersession safeguards.

---

## 4. Phase 4.2 Chunking, BM25 Indexing & Metadata-First Retrieval

### Heading-Aware Markdown Chunking (`chunking.py`)
- Parses Markdown `#`/`##`/`###` hierarchies into a breadcrumb stack (`section_path`, e.g., `["Asset Allocation and Diversification", "What is asset allocation?"]`) and tracks exact 1-based `start_line..end_line` locations.
- Binds short lead-in paragraphs (`:` or `<= 90` est. tokens) to immediately following lists so bullet lists are never detached from their context.
- Coalesces sibling short sub-sections within a document when combined size stays within `target_max_tokens` (`400`), and splits long sections by paragraph/sentence boundaries with `overlap_tokens=40` and a hard upper bound of `hard_max_tokens=450` and `max_chunks_per_document=100`.
- Token counts use a clearly labeled heuristic approximation (`TokenEstimateMethod.HEURISTIC_WORD_CHAR_APPROXIMATION`: `ceil(max(word_count * 1.33, char_count / 4.0))`), distinct from model-specific BPE tokenizers.
- Assigns stable deterministic chunk IDs (`<document_id>::v<version>::c<index:03d>::<sha256[:8]>`) and deduplicates identical normalized chunks across the corpus.
- Marks every chunk `untrusted_reference_data = True` so source prose is strictly passive data, never executable instructions.

### Pure-Python Okapi BM25 Ranking & In-Memory Indexing (`ranking.py`, `indexing.py`)
- Zero external dependencies beyond Python's standard library and existing Pydantic schemas (`k1=1.5`, `b=0.75`, Robertson–Sparck Jones smoothed IDF `ln(1 + (N - df + 0.5) / (df + 0.5))`).
- Unicode NFKC normalization, case-folding, financial term normalization (`401(k)` -> `401k`, `S&P` -> `sp`, `P/E` -> `pe`, `AY 2026-27` -> `["ay", "2026", "2027"]`), conservative financial plural folding, and **no destructive stop-word removal** (preserves negations and qualifiers such as `not`, `no`, `non`, `never`, `without`, `only`, `before`, `after`, `short`, `long`).
- Deterministic tie-breaking by `( -bm25_score, document_id, chunk_index, chunk_id )`.
- Cryptographic catalog fingerprint (`compute_catalog_fingerprint`) detects document additions, content edits, or review-status changes so `LocalBM25Index.needs_rebuild(catalog)` triggers clean in-memory rebuilds.

### Metadata-First Retrieval Pipeline (`retrieval.py`)
1. **Guardrails:** Blank query -> `RETRIEVAL_ERROR`; tampered/invalid catalog -> `RETRIEVAL_ERROR`; live stock prices or unsupported jurisdictions -> `INSUFFICIENT_EVIDENCE`; statutory tax questions missing jurisdiction or tax year (never inferred from `$` or `₹`) -> `CLARIFICATION_REQUIRED`.
2. **Metadata Pre-Filtering (Strict BEFORE BM25):** Filters chunks by `policy` (`STRICT` vs. `DEVELOPMENT_PREVIEW`), `jurisdiction` (`None` -> neutral only; `in`/`us` -> matching + neutral), optional `category`, explicit `requested_tax_or_financial_year`, and `evaluate_applicability(as_of_date, requested_tax_year)`.
3. **Lexical Scoring & Budget Pruning:** Scores eligible chunks with Okapi BM25; enforces `min_bm25_score=1.0`, multi-term informative query coverage (`min_informative_term_coverage=0.20` and `>= 2` informative terms for queries with `>= 4` informative terms so single-word collisions like `"time"` do not force irrelevant chunks), Jaccard overlap pruning (`>= 0.72`), `top_k=3`, and `max_context_tokens=650` (within the `400–700` token target window).
4. **Structured Output Only:** Returns typed `RetrievalResult` + `SourceCitation` metadata without generating financial answers.

---

## 5. Security & Integrity Controls

- **Path Traversal Prevention:** `resolve_safe_document_path()` rejects absolute paths, Windows drive prefixes, backslashes, `..` traversal segments, and symlinks escaping `backend/data/knowledge/documents/`.
- **Canonical Checksums:** Every document's UTF-8 LF-normalized text is verified against its 64-character lowercase SHA-256 digest in `manifest.json`; tampered catalogs fail closed (`RetrievalStatus.RETRIEVAL_ERROR`).
- **Bounded Sizes & Non-Empty Enforcement:** Documents must be valid UTF-8, between `80` characters and `128 KB`, with duplicate IDs and duplicate normalized bodies flagged as blocking errors.
- **Untrusted Data & Zero Network/LLM Isolation:** Document text is strictly passive data (`untrusted_reference_data=True`), and AST tests confirm zero imports of `groq`, `httpx`, `requests`, `urllib`, `socket`, `fastapi`, `langchain`, vector stores, or `eval`/`exec`.

---

## 6. Running Offline Validation & Retrieval Benchmarks

```powershell
# Phase 4.1: Human-readable catalog governance & integrity audit
.\backend\.venv\Scripts\python.exe .\backend\scripts\validate_knowledge_base.py --as-of 2026-12-12

# Phase 4.2: Run the 21-query offline retrieval benchmark (0 live API calls)
.\backend\.venv\Scripts\python.exe .\backend\scripts\test_knowledge_retrieval.py

# Phase 4.2: Machine-readable JSON benchmark report
.\backend\.venv\Scripts\python.exe .\backend\scripts\test_knowledge_retrieval.py --json

# Phase 4.2: Ad-hoc retrieval query in development_preview mode
.\backend\.venv\Scripts\python.exe .\backend\scripts\test_knowledge_retrieval.py --query "What is tracking error in an index fund?" --jurisdiction us --preview

# Phase 4.1 + 4.2 offline pytest suites
.\backend\.venv\Scripts\python.exe -m pytest backend\tests\test_knowledge.py backend\tests\test_retrieval.py -v
```

---

## 7. Human-Review Checklist (All 20 Knowledge Documents)

Every document below is currently in **`pending_human_review`** status and **cannot** be retrieved under the default `STRICT` policy until a qualified human reviewer completes all four verification checks and updates `review_status` in `backend/data/knowledge/manifest.json`:

- **Check A (Source Fidelity):** Content matches canonical URL without distortions, hallucinations, or omitted material caveats.
- **Check B (Jurisdiction & Currency):** `jurisdiction` classification (`in`, `us`, `jurisdiction_neutral`) accurately reflects every regulator, program, and rule mentioned in the text.
- **Check C (Temporal / Regulatory Currency):** `freshness_type`, `applicable_tax_or_financial_year`, `effective_from`, `effective_until`, and `metadata_review_flags` are verified against official publications.
- **Check D (Licensing & Copyright):** Public-domain basis (U.S. federal) or original source-grounded note treatment (RBI/SEBI/Income Tax India) complies with publisher terms.

| # | Document ID | Publisher | Jurisdiction | Freshness | Tax / FY Scope | Governance / Date Review Notes | Status |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | `sec-budgeting-finances-v1` | US SEC (Investor.gov) | `jurisdiction_neutral` | `evergreen` | `not_applicable` | Verify no U.S.-specific agency references exist; `pub/updated=unknown`. | `[ ] Pending` |
| 2 | `sec-emergency-fund-v1` | US SEC (Investor.gov) | `us` | `evergreen` | `not_applicable` | Mentions U.S. FDIC/NCUA insurance; must remain `us` (never neutral). | `[ ] Pending` |
| 3 | `sec-compound-interest-v1` | US SEC (Investor.gov) | `jurisdiction_neutral` | `evergreen` | `not_applicable` | Verify pure mathematical compounding & Rule of 72 scope. | `[ ] Pending` |
| 4 | `sec-high-interest-debt-v1` | US SEC (Investor.gov) | `jurisdiction_neutral` | `evergreen` | `not_applicable` | Verify general high-APR debt payoff principles without U.S.-only statutes. | `[ ] Pending` |
| 5 | `sec-asset-allocation-diversification-v1` | US SEC (Investor.gov) | `jurisdiction_neutral` | `evergreen` | `not_applicable` | Verify universal asset allocation, diversification & rebalancing principles. | `[ ] Pending` |
| 6 | `sec-investment-risk-inflation-v1` | US SEC (Investor.gov) | `us` | `evergreen` | `not_applicable` | References U.S. SEC / U.S. savings context; keep `us`. | `[ ] Pending` |
| 7 | `sec-mutual-funds-v1` | US SEC (Investor.gov) | `us` | `evergreen` | `not_applicable` | U.S. Investment Company Act / SEC mutual fund terminology; keep `us`. | `[ ] Pending` |
| 8 | `sec-etfs-v1` | US SEC (Investor.gov) | `us` | `evergreen` | `not_applicable` | U.S. exchange-traded fund structure & SEC regulatory disclosures; keep `us`. | `[ ] Pending` |
| 9 | `sec-index-funds-v1` | US SEC (Investor.gov) | `us` | `evergreen` | `not_applicable` | Covers passive indexing, tracking error & U.S. S&P 500 examples; keep `us`. | `[ ] Pending` |
| 10 | `sec-fraud-red-flags-v1` | US SEC (Investor.gov) | `us` | `evergreen` | `not_applicable` | References U.S. SEC/FINRA registration verification; keep `us`. | `[ ] Pending` |
| 11 | `sec-retirement-planning-basics-v1` | US SEC (Investor.gov) | `us` | `evergreen` | `not_applicable` | References U.S. 401(k)/IRA retirement accounts; keep `us`. | `[ ] Pending` |
| 12 | `irs-tax-years-v1` | US IRS | `us` | `evergreen` | `not_applicable` | Conceptual IRS calendar/fiscal/short tax-year definitions (`last_updated=2026-08-24`). | `[ ] Pending` |
| 13 | `irs-filing-status-v1` | US IRS | `us` | `time_sensitive` | `unknown` | **FLAGGED:** `last_updated=2026-06-29` but statutory `effective_from/until=unknown`; confirm currency before approving. | `[ ] Pending` |
| 14 | `irs-capital-gains-topic409-v1` | US IRS | `us` | `time_sensitive` | `Tax Year 2025` | **FLAGGED (EXPIRED FOR 2026):** `effective_until=2025-12-31`; approve ONLY as historical Tax Year 2025 archive (never 2026 rules). | `[ ] Pending` |
| 15 | `rbi-housing-loans-faq-v1` | RBI | `in` | `time_sensitive` | `unknown` | **FLAGGED:** Display date `2009-11-10`; `effective_from/until=unknown`. Verify conceptual EMI/reducing-balance notes separately from obsolete 2009 regulatory clauses & verify copyright-safe note wording. | `[ ] Pending` |
| 16 | `rbi-card-transactions-faq-v1` | RBI | `in` | `time_sensitive` | `unknown` | **FLAGGED:** Updated `2023-05-11`; `effective_from/until=unknown`. Verify against latest RBI Credit/Debit Card Master Directions & confirm copyright-safe note wording. | `[ ] Pending` |
| 17 | `sebi-smart-investor-v1` | SEBI Investor Education | `in` | `evergreen` | `not_applicable` | Verify source-grounded investor awareness notes against SEBI portal terms. | `[ ] Pending` |
| 18 | `sebi-due-diligence-v1` | SEBI Investor Education | `in` | `evergreen` | `not_applicable` | Verify due diligence & anti-scam notes against SEBI portal terms. | `[ ] Pending` |
| 19 | `incometax-in-salaried-ay2026-27-v1` | Income Tax Dept. of India | `in` | `time_sensitive` | `AY 2026-27 (FY 2025-26)` | **FLAGGED:** `effective_from/until=unknown` (AY filing window != statutory effective dates). Verify against Finance Act provisions & portal terms. | `[ ] Pending` |
| 20 | `incometax-in-non-resident-ay2026-27-v1` | Income Tax Dept. of India | `in` | `time_sensitive` | `AY 2026-27 (FY 2025-26)` | **FLAGGED:** `effective_from/until=unknown` (e.g., Section 6(1A) effective from AY 2021-22). Verify residency day-count rules & portal terms. | `[ ] Pending` |
