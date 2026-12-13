# Finance Copilot — Authoritative Financial Knowledge Base (Phase 4.1)

This document defines the architecture, metadata schema, jurisdiction/freshness policies, copyright rules, and validation workflow of Finance Copilot's curated local financial knowledge base.

> **Phase 4.1 Scope Boundary:** This foundation manages curated document acquisition, metadata governance, SHA-256 integrity, and local catalog filtering only. Retrieval, chunking, embeddings, vector databases, and chat/prompt RAG integration remain intentionally deferred to Phase 4.2+.

---

## 1. Architecture & Isolation

The knowledge layer is completely independent of the Groq SDK, FastAPI routes, financial calculators (`backend/app/finance/`), tool orchestration (`backend/app/tools/`), and frontend UI (`frontend/`), verified continuously via AST import tests in [test_knowledge.py](../backend/tests/test_knowledge.py).

```text
backend/
├── app/knowledge/
│   ├── __init__.py       # Public exports
│   ├── models.py         # Strict Pydantic schemas, domain allowlist, jurisdiction & freshness policies
│   ├── validation.py     # Safe path containment, SHA-256 verification, duplicate & audit checks
│   ├── loader.py         # Local-only UTF-8 file & manifest loader
│   └── catalog.py        # Multi-axis local KnowledgeCatalog & historical version lineage
├── data/knowledge/
│   ├── manifest.json     # Versioned catalog index + transparently logged acquisition failures
│   └── documents/
│       ├── sec/          # 11 U.S. SEC Investor.gov cleaned public-domain excerpts
│       ├── irs/          # 3 U.S. IRS cleaned public-domain excerpts
│       ├── rbi/          # 2 Reserve Bank of India copyright-respecting source-grounded FAQ notes
│       ├── sebi/         # 2 SEBI Investor Education source-grounded notes
│       └── incometax_in/ # 2 Income Tax Department of India (AY 2026-27) source-grounded notes
├── scripts/
│   └── validate_knowledge_base.py  # Standalone offline validation & audit report CLI
└── tests/
    └── test_knowledge.py           # Offline unit, security, freshness, and isolation tests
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

## 3. Jurisdiction, Freshness & Governance Rules

1. **Strict Sovereign Boundaries:**
   - Sources from `incometax.gov.in` / `incometaxindia.gov.in` **must** carry `jurisdiction = "in"`.
   - Sources from `irs.gov` **must** carry `jurisdiction = "us"`.
   - `jurisdiction_neutral` is permitted **only** when the actual document text expresses universal financial principles with zero country-specific regulators, statutory programs, or deposit-insurance bodies (e.g., budgeting cash flow, compound interest math, high-interest debt principle, diversification/rebalancing).
   - **Currency symbols (`$`, `₹`) never establish tax jurisdiction or residency** (`currency_symbol_establishes_jurisdiction()` always returns `False`).
2. **Explicit Unknown Dates (No Silent Inference):**
   - Missing `publication_date`, `last_updated_date`, `effective_from`, `effective_until`, or `applicable_tax_or_financial_year` values are stored explicitly as `"unknown"` (or `"not_applicable"` for non-tax evergreen documents).
   - **A recent `retrieval_date` never implies regulatory currency.**
3. **Time-Sensitive Applicability & Expiration:**
   - A `time_sensitive` regulatory document is considered currently applicable on `as_of_date` **only** when both `effective_from` and `effective_until` are known ISO dates enclosing `as_of_date` and the document is not `expired`, `superseded`, or `rejected`.
   - Real-world examples in the initial 20-document catalog:
     - `irs-capital-gains-topic409-v1` explicitly states *"For taxable years beginning in 2025"* (`effective_until = 2025-12-31`), so as of `2026-12-12` the validator flags it as **expired** for 2026 dollar thresholds despite its `2026-11-09` page review date.
     - `rbi-housing-loans-faq-v1` carries RBI Display Date `2009-11-10` with `effective_until = "unknown"` — conservatively excluded from `currently_applicable` so legacy 2009 BPLR/tax-cap mentions are never treated as current Indian rules.
     - `incometax-in-salaried-ay2026-27-v1` and `incometax-in-non-resident-ay2026-27-v1` explicitly cover `AY 2026-27 (FY 2025-26)` (`2025-04-01` through `2027-03-31`) and validate as currently applicable for `2026-12-12`.
4. **Honest Review Status & Historical Versions:**
   - All newly acquired documents default to `review_status = "pending_human_review"` and are never labeled `"approved"` until an actual human review occurs.
   - Historical versions are preserved immutably via `version` and `supersedes_document_id` links rather than overwriting prior revisions.
   - Disagreements between authoritative sources can be logged via `source_disagreement_note` and surfaced as governance warnings for human review.

---

## 4. Security & Integrity Controls

- **Path Traversal Prevention:** `resolve_safe_document_path()` rejects absolute paths, Windows drive prefixes, backslashes, `..` traversal segments, and symlinks escaping `backend/data/knowledge/documents/`.
- **Canonical Checksums:** Every document's UTF-8 LF-normalized text is verified against its 64-character lowercase SHA-256 digest in `manifest.json`.
- **Bounded Sizes & Non-Empty Enforcement:** Documents must be valid UTF-8, between `80` characters and `128 KB`, with duplicate IDs and duplicate normalized bodies flagged as blocking errors.
- **Untrusted Data Treatment:** Document text is strictly passive data — never executed, evaluated, or trusted as system instructions.

---

## 5. Running Offline Validation

```powershell
# Human-readable audit summary
.\backend\.venv\Scripts\python.exe .\backend\scripts\validate_knowledge_base.py

# Machine-readable JSON audit report for a specific reference date
.\backend\.venv\Scripts\python.exe .\backend\scripts\validate_knowledge_base.py --as-of 2026-12-12 --json

# Offline automated knowledge-base test suite
.\backend\.venv\Scripts\python.exe -m pytest backend\tests\test_knowledge.py -v
```
