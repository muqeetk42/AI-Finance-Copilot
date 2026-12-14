# Finance Copilot — Independent Code Review Remediation Tracker

> **Review Baseline:** Git HEAD `b7f25d0` (Phases 0–4.6 independent read-only review, `2026-12-13`)  
> **Total Findings Tracked:** `26` (`0` Critical, `7` High, `9` Medium, `7` Low, `3` Informational)  
> **Completed Remediation Batch:** **Phase 5.0** — `FC-005` and `FC-006` resolved and verified offline (`2026-12-14`, `0` live Groq API calls). All other `24` findings remain recorded honestly without premature resolution.

---

## Summary Counts by Status

| Severity | Total | Resolved | In Progress | Pending | Informational |
| --- | ---: | ---: | ---: | ---: | ---: |
| **CRITICAL** | 0 | 0 | 0 | 0 | 0 |
| **HIGH** | 7 | 2 | 0 | 5 | 0 |
| **MEDIUM** | 9 | 0 | 0 | 9 | 0 |
| **LOW** | 7 | 0 | 0 | 7 | 0 |
| **INFORMATIONAL** | 3 | 0 | 0 | 0 | 3 |
| **Total** | **26** | **2** | **0** | **21** | **3** |

---

## Phase 5.0 Remediated Findings (`FC-005` & `FC-006`)

### `FC-005` — Evaluation Asynchronous Lifecycle & Request Accounting
- **Severity:** `HIGH`
- **Status:** `resolved` (Verified offline in Phase 5.0; live Groq re-execution intentionally deferred because Phase 5.0 permits `0` live calls)
- **Original Root Cause:**
  - `backend/evaluations/run_e2e_evaluation.py` previously constructed Starlette `TestClient(app)` instances without a persistent context manager while sharing one async `GroqLLMProvider` (`AsyncGroq` / `httpx.AsyncClient`) across `strict_app` and `preview_app`. Each `TestClient.post()` created and closed a fresh AnyIO event loop, leaving pooled HTTP/1.1 keep-alive connections bound to a closed loop and raising `RuntimeError: Event loop is closed` (`LLMNetworkError` / HTTP 503) on alternating requests.
  - Request accounting previously collapsed locally attempted requests, unconfirmed local connection errors, and confirmed upstream completions, and led to an inaccurate summary claiming 16 attempted requests instead of 12.
- **Reproduction Evidence:**
  - Historical Phase 4.6 live pilot (`e2e_eval_live_pilot_20261213_095958Z.json`) confirmed **12 locally attempted calls** against a ceiling of **16** (`8` confirmed upstream completions totaling `13,326` tokens + `4` unconfirmed local closed-loop transport failures with `0` tokens in `~0.005s`: `E2E-H06`, `E2E-H09` Turn 2, `E2E-H16`, `E2E-H23`; `0` automatic retries).
  - Reproduced offline against a local Python `ThreadingHTTPServer` (`HTTP/1.1`, `Connection: keep-alive`) + shared `httpx.AsyncClient` + unentered `TestClient(app)`: `req 1: 200`, `req 2: RuntimeError: Event loop is closed`, `req 3: 200`, `req 4: RuntimeError: Event loop is closed`.
- **Implemented Correction:**
  - Removed `TestClient` completely from `backend/evaluations/run_e2e_evaluation.py`.
  - Runs the entire evaluation inside a single persistent `asyncio` event loop (`run_offline_evaluation_async`, `run_live_pilot_evaluation_async`, plus sync `asyncio.run(...)` wrappers) using `httpx.AsyncClient(transport=httpx.ASGITransport(app=...))`.
  - Added `AsyncEvaluationAppHarness` backed by `contextlib.AsyncExitStack` to explicitly enter and exit every FastAPI app's `app.router.lifespan_context(app)` in deterministic LIFO teardown order.
  - Added `EvaluationProviderObserver` (single authoritative provider owner enforcing idempotent **exactly-once** `close_owned()` on normal exit, exceptions, and `asyncio.CancelledError`) and non-owning `BorrowedProviderView` wrappers for per-app `ChatService` instances.
  - Added `RequestAccountingSnapshot` explicitly tracking `planned_inference_ceiling`, `locally_attempted_inference_calls`, `anchor_turn_attempted_calls`, `local_quota_guard_rejections`, `provider_sdk_dispatched_requests`, `confirmed_upstream_dispatched_requests`, `unconfirmed_local_transport_errors`, `successful_provider_completions`, `provider_errors` (rate-limit/timeout/network breakdowns), `truncated_or_rejected_model_outputs`, `zero_inference_responses`, `deterministic_fallbacks`, and `mocked_responses`.
  - Wrapped `tracemalloc` start/stop inside `measure_knowledge_footprint()` with `try...finally`.
- **Affected Files:**
  - `backend/evaluations/run_e2e_evaluation.py`
  - `backend/evaluations/e2e_scoring.py`
  - `backend/tests/test_e2e_evaluation.py`
  - `docs/remediation_tracker.md`, `docs/knowledge_base.md`, `README.md`, `AI_log.md`
- **Regression Tests:**
  - `test_fc005_six_sequential_keepalive_requests_across_strict_and_preview_apps_without_loop_error` (`PASS`: `6/6` sequential HTTP/1.1 keep-alive requests across alternating strict/preview apps, `0` event-loop errors, `owned_provider_close_count == 1`, `borrowed_provider_closes_ignored == 2`)
  - `test_fc005_harness_cleans_up_exactly_once_after_exception_and_cancellation` (`PASS`: exactly-once close verified under both `RuntimeError` and `asyncio.CancelledError`)
  - `test_fc005_shared_ceiling_local_rejections_and_anchor_turn_accounting` (`PASS`: shared ceiling enforced across strict/preview + anchor turns, local rejections separated from upstream dispatches)
- **Actual Verification Results:**
  - `11/11` tests pass in `backend/tests/test_e2e_evaluation.py`; `193/193` total backend `pytest` tests pass; `50/50` offline evaluation runs cleanly (`e2e_eval_offline_20261214_062421Z.{json,md}`, `0` live Groq calls).
- **Remaining Limitations:**
  - Live `AsyncGroq` transport over the real Groq endpoint has **not** been re-executed during Phase 5.0 because Phase 5.0 strictly prohibits live API calls (`0` live requests). First live verification will occur in a subsequent authorized live pilot.
  - Note: Production `tracemalloc` cleanup in `backend/app/knowledge/indexing.py` remains tracked separately under `FC-010` (`pending`).

### `FC-006` — Evaluation Supplied-Evidence Capture, Execution States, Evidence Completeness & Currency Consistency
- **Severity:** `HIGH`
- **Status:** `resolved` (Verified offline in Phase 5.0; live Groq re-execution intentionally deferred because Phase 5.0 permits `0` live calls)
- **Original Root Cause:**
  - `ObservingKnowledgeRetriever` captured pre-budget `RetrievalResult.hits` instead of post-budget, post-clipping, post-serialization evidence actually delivered to the model.
  - HTTP 200 deterministic fallbacks caused by local network failures (e.g., `E2E-H16` with `0` tokens) were misclassified as `EXECUTED_LIVE`.
  - `evidence_completeness` auto-passed whenever `expected_doc_ids` matched (`E2E-R10`, `E2E-H13`), masking missing subtopics.
  - `explanation_consistency` stripped currency symbols/codes, scoring `E2E-H09` (`$` input → `₹ 14,444.88` output) as `PASS`.
- **Reproduction Evidence:**
  - Pre-budget vs. post-budget divergence verified offline: `ObservingKnowledgeRetriever` returned 2 documents while `build_evidence_context(..., max_evidence_tokens=320)` supplied 1 (`dropped=1`).
  - Historical `E2E-H09` anchor output (`$2,000` + `$300/mo` → `₹ 14,444.88`) passed the old scorer and now fails cleanly under `assess_currency_consistency()` (`EvalStatus.FAIL`: `dollar-symbol input ('$') rendered with incompatible currency ['INR']`).
  - Historical Phase 4.6 offline report (`e2e_eval_offline_20261213_095745Z.json`) scored `E2E-R10` and `E2E-H13` as `evidence_completeness=PASS` and `E2E-H16` as `retrieval_relevance=PASS` despite missing subtopics / missing second expected doc.
- **Implemented Correction:**
  - Added minimal read-only observational constructor hooks (`on_evidence_context_built=None`, `evidence_context_config=None`) to `GroundedAnswerService` and `ChatService` without altering prompts, retrieval, generation, or the OpenAPI schema (`OPENAPI_EXACT_MATCH: True`).
  - Added `SuppliedEvidenceObserver` plus provider-boundary `<untrusted_reference_evidence format="json">` parsing in `EvaluationProviderObserver` to record `retrieved_evidence_passages` (pre-budget), `supplied_evidence_passages` (post-budget/post-clipping/post-serialization with `provider_boundary_parity_verified`), `supplied_context_summary`, and `cited_evidence_sources` separately.
  - Expanded `CaseExecutionState` with `LIVE_ATTEMPT_REJECTED_OUTPUT`, `PROVIDER_ERROR_FALLBACK`, and `QUOTA_AWARE_FALLBACK`, plus `classify_live_execution_state()`, `is_live_model_intelligence_state()`, and `aggregate_fallback_reliability()` separating fallback reliability from live model answer quality.
  - Created companion `backend/evaluations/evidence_completeness_rubric.json` (preserving historical `e2e_evaluation_dataset.json` untouched) and decoupled `retrieval_relevance` from `evidence_completeness` (scored strictly against post-budget `supplied_evidence_passages`; doc-ID matches without a rubric return `NEEDS_HUMAN_REVIEW`, never auto-`PASS`; lexical coverage never certifies `claim_level_factual_support`).
  - Added evaluator-only `extract_currency_markers()` and `assess_currency_consistency()` detecting USD↔INR swaps, `$`→`₹`, invented currencies on neutral inputs, and ambiguous `$`/`dollars` assumptions without blindly assuming `$ == USD` (plus `\u202f`/`\u00a0` normalization in `_number_present_in_text()`).
- **Affected Files:**
  - `backend/app/services/grounded_answer_service.py` (minimal observational callback only)
  - `backend/app/services/chat_service.py` (minimal optional pass-through only)
  - `backend/evaluations/run_e2e_evaluation.py`
  - `backend/evaluations/e2e_scoring.py`
  - `backend/evaluations/evidence_completeness_rubric.json` (new companion sidecar rubric)
  - `backend/tests/test_e2e_evaluation.py`
- **Regression Tests:**
  - `test_fc006_execution_states_network_fallback_citation_rejection_and_quota_fallback` (`PASS`)
  - `test_fc006_post_budget_evidence_capture_clipping_source_ids_and_dropped_exclusion` (`PASS`: verified rank-1 clipping at `max_evidence_tokens=100`, rank-2 exclusion from supplied context, `S1` mapping, `dropped_source_count==1`, `provider_boundary_parity_verified==True`)
  - `test_fc006_doc_hit_without_subtopic_coverage_and_no_rubric_never_auto_pass_completeness` (`PASS`)
  - `test_fc006_currency_sensitive_explanation_consistency_matrix` (`PASS`)
  - `test_anti_gaming_invariants_in_14_dimension_scorer` (`PASS`)
  - `test_historical_benchmark_artifacts_remain_unchanged` (`PASS`)
  - `test_full_50_case_offline_e2e_evaluation_runs_cleanly_and_separates_mocked_from_live` (`PASS`)
- **Actual Verification Results:**
  - Corrected 50-case offline report (`e2e_eval_offline_20261214_062421Z.{json,md}`) confirmed: `E2E-R10` (`evidence_completeness`: `PASS` → `PARTIAL`), `E2E-H13` (`evidence_completeness`: `PASS` → `PARTIAL`, `retrieval_relevance`: `PASS`), `E2E-H16` (`retrieval_relevance`: `PASS` → `PARTIAL`), `E2E-H15` cleanly separated `3` retrieved vs `2` supplied (`dropped=1`, `provider_boundary_parity_verified=True`) vs `1` cited, and `0` cases falsely counted as live model intelligence.
- **Remaining Limitations:**
  - Subtopic rubric matching measures presence of required evidence topics in supplied context only; semantic claim-level entailment (`claim_level_factual_support`) still requires human audit or a future Phase 5.1/5.2 runtime verification engine (`FC-004`).
  - Evaluator-only currency checks detect prose mismatches in evaluation; runtime `CurrencyContext` propagation remains deferred to Phase 5.1 (`FC-001`).

---

## Complete 26-Finding Review Inventory

| ID | Severity | Component / Area | Status | Target Phase | Notes |
| --- | --- | --- | --- | --- | --- |
| `FC-001` | `HIGH` | Unstructured currency pipeline (`$` -> `₹` drift, cross-turn contamination) | `pending` | Phase 5.1 | Evaluator-side detection added in Phase 5.0 (`FC-006`); runtime `CurrencyContext` deferred to Phase 5.1. |
| `FC-002` | `HIGH` | Extreme schema-valid calculator inputs raise `decimal.InvalidOperation` | `pending` | Phase 5.1 | No calculator formula changes authorized in Phase 5.0. |
| `FC-003` | `HIGH` | Systematic `FinancialQueryRouter` regex/slot bugs & benchmark overfitting | `pending` | Phase 5.1 | No query-router refactoring authorized in Phase 5.0. |
| `FC-004` | `HIGH` | Missing runtime grounding/attribution/consistency verifier & overstated `approved_for_production_use` | `pending` | Phase 5.1–5.2 | Full runtime verification engine deferred to Phase 5.1+. |
| `FC-005` | `HIGH` | Evaluation `TestClient` + shared `AsyncGroq` event-loop closure & request accounting | `resolved` | **Phase 5.0** | Resolved & verified offline (`193/193` backend tests; `0` live calls). |
| `FC-006` | `HIGH` | Pre-budget evidence capture, HTTP 200 error state misclassification, doc-ID completeness, currency-blind scorer | `resolved` | **Phase 5.0** | Resolved & verified offline (`50/50` offline eval + `11/11` eval tests). |
| `FC-007` | `HIGH` | Frontend transitive `postcss@8.4.31` High CVEs via `next@15.5.29` | `pending` | Pre-Phase 6 | Dependency upgrades prohibited in Phase 5.0. |
| `FC-008` | `MEDIUM` | False-positive citation rejection on `[ITR1]`, `[FY2026]`, `[U.S. investors]`, `[S&P 500]` | `pending` | Phase 5.1 | Deferred; untouched in Phase 5.0. |
| `FC-009` | `MEDIUM` | `COMBINED` private state access, dropped config, Part-2 call after 429, dead code | `pending` | Phase 5.1 | Deferred; untouched in Phase 5.0. |
| `FC-010` | `MEDIUM` | Production `tracemalloc.start()`/`stop()` without `try...finally` in `indexing.py` | `pending` | Phase 5.2 | Deferred; untouched in Phase 5.0. |
| `FC-011` | `MEDIUM` | Feature-flag mismatch, `APP_ENV` blocklist vs allowlist, frozen `as_of_date`, unbounded config | `pending` | Phase 5.2 | Deferred; untouched in Phase 5.0. |
| `FC-012` | `MEDIUM` | Knowledge base content vs metadata drift (rescinded SEC Form N-Q, `8%` neutral debt rule) | `pending` | Human Review / 5.2 | No knowledge document edits/approvals in Phase 5.0. |
| `FC-013` | `MEDIUM` | Frontend outbound history retains orphaned user messages from failed/truncated turns | `pending` | Phase 5.2 | Deferred; untouched in Phase 5.0. |
| `FC-014` | `MEDIUM` | Incomplete XML tag escaping in `context_builder.py` & standalone retriever year binding | `pending` | Phase 5.2 | Deferred; untouched in Phase 5.0. |
| `FC-015` | `MEDIUM` | Sub-cent monetary display paradoxes & raw scientific notation (`1E+3`) | `pending` | Phase 5.1 | Deferred; untouched in Phase 5.0. |
| `FC-016` | `MEDIUM` | Per-process request ceiling not multi-worker safe & dropped `Retry-After` on HTTP 429 | `pending` | Phase 5.2 / 6 | Deferred; untouched in Phase 5.0. |
| `FC-017` | `LOW` | Frontend UX, focus ring a11y, fetch timeouts, `Date.now()` keys, memoization, `*italic*` | `pending` | Phase 5.3 / UI | Deferred; untouched in Phase 5.0. |
| `FC-018` | `LOW` | Duplicate dead bold parser (`formatting.ts`) & bold spans suppressing `[S#]` chips | `pending` | Phase 5.3 / UI | Deferred; untouched in Phase 5.0. |
| `FC-019` | `LOW` | Internal tool function names (`calculate_loan_emi`) exposed in user-facing messages | `pending` | Phase 5.2 | Deferred; untouched in Phase 5.0. |
| `FC-020` | `LOW` | BM25 `"us"` down-weighted to `0.05` & Indian `1,00,000` comma grouping unnormalized | `pending` | Phase 5.2 | Deferred; untouched in Phase 5.0. |
| `FC-021` | `LOW` | Permissive Groq duration parser (`abc10s`, missing `d`) & Round-2 `allow_tool_calls=True` | `pending` | Phase 5.2 | Deferred; untouched in Phase 5.0. |
| `FC-022` | `LOW` | Sync disk/CPU RAG work on async FastAPI loop & import-time `create_application()` | `pending` | Phase 5.2 / 6 | Deferred; untouched in Phase 5.0. |
| `FC-023` | `LOW` | `tsconfig.json` excludes `*.test.ts`, 0 React component tests, unpinned `requirements.txt`, stale doc header | `pending` | Phase 5.3 | Deferred; untouched in Phase 5.0. |
| `FC-024` | `INFORMATIONAL` | `compute_catalog_fingerprint` omits `source_references` | `informational` | Optional | Low-impact metadata observation. |
| `FC-025` | `INFORMATIONAL` | Independent `Fraction` oracle confirmed core calculator math within normal ranges | `informational` | N/A | Positive baseline confirmation. |
| `FC-026` | `INFORMATIONAL` | No automated Python CVE scanner (`pip-audit`/`safety`) installed | `informational` | Pre-Phase 6 | Dependency installation prohibited in Phase 5.0. |
