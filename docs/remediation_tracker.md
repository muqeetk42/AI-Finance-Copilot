# Finance Copilot — Independent Code Review Remediation Tracker

> **Review Baseline:** Git HEAD `b7f25d0` (Phases 0–4.6 independent read-only review, `2026-12-13`)  
> **Total Findings Tracked:** `26` (`0` Critical, `7` High, `9` Medium, `7` Low, `3` Informational)  
> **Completed Remediation Batches:**
> - **Phase 5.0 (`2026-12-14`):** `FC-005` and `FC-006` resolved and verified offline (`0` live Groq API calls).
> - **Phase 5.1 (`2026-12-14`):** `FC-002` and `FC-015` resolved; `FC-001` partially resolved offline (`0` live Groq API calls).
> - **Phase 5.2 (`2026-12-14`):** `FC-003`, `FC-008`, `FC-009`, `FC-013`, and `FC-014` resolved offline; `FC-001` and `FC-004` completed offline (`0` live Groq API calls).
> - **Phase 5.3 (`2026-12-14`):** `FC-001`, `FC-007`, `FC-010`, `FC-011`, `FC-018`, `FC-019`, `FC-020`, `FC-021`, `FC-024`, and `FC-026` resolved; `FC-012`, `FC-016`, `FC-017`, `FC-022`, and `FC-023` partially resolved with deferred Phase 6/7 items explicitly documented; `FC-004` retained `partially_resolved` due to inherent non-numeric semantic entailment limits; verified with `269` backend tests, `23` frontend tests, desktop/mobile mock browser tests, `0` `npm`/`pip-audit` CVEs, and a `15/16` live Groq regression pilot (`e2e_eval_live_pilot_20261214_093049Z.{json,md}`).
> - **Phase 6.1 (`2026-12-15`):** Database & authentication foundation completed and verified against local **PostgreSQL 19.0** (`users` + `user_sessions`, Alembic `0001_initial_users_and_sessions`, least-privilege non-superuser role `finance_copilot_user`, Argon2id, `HttpOnly` cookie sessions, Origin + double-submit CSRF, protected `/chat`, `/login` + `/register` + account-isolated UI, [docs/database_and_auth.md](./database_and_auth.md)). Verified with **291 passed, 0 skipped** backend tests (`2` live PostgreSQL tests on isolated `finance_copilot_test`), `28` passed frontend tests, cross-restart Uvicorn session persistence, `0` audit CVEs, `50`-case offline eval (`e2e_eval_offline_20261214_113058Z.{json,md}`), and real-PostgreSQL + mock-AI desktop (`1280x860`) & mobile (`375x812`) browser smoke tests (`0` live Groq requests). Deferred public-deployment controls (`FC-012` human KB review, email/password-reset/MFA, distributed `FC-016` quota/rate limiting) remain tracked prior to Phase 7.
> - **Phase 6.2 (`2026-12-15`):** Persistent financial profiles, goals, server-owned conversations (`financial_profiles`, `financial_goals`, `conversations`, `messages` via Alembic `0002_profiles_and_conversations`), optional onboarding, and opt-in topic-scoped personalization completed and verified against local **PostgreSQL 19** (`0` live Groq calls). Verified with **296 passed, 0 skipped** backend `pytest` tests (including isolated `finance_copilot_test` PostgreSQL integration tests for migration `0001 -> 0002`, exact `NUMERIC(18, 3)` precision, `NULL` unknown vs. `0`, override without mutation, disabled personalization, idempotency, restart persistence, and cross-account `404` isolation), **33 passed** frontend tests, clean `typecheck` & `next build`, exact `openapi.json` (`0.6.2`) parity, `0` `pip-audit`/`npm audit` vulnerabilities, `20/20` valid `pending_human_review` KB docs, `30/30` routing, `21/21` retrieval, `50`-case offline eval (`36` mocked + `14` zero-inference), and desktop (`1280x860`) + mobile (`375x812`) real-PostgreSQL + mock-AI + post-restart browser verification.
> - **Phase 6.3 (`2026-12-15`):** Deterministic `GET /dashboard` overview (zero new tables), Charcoal-Black & Champagne-Gold theme, unified navigation & `Account Settings`, single-flight concurrent `client_request_id` deduplication, `alembic.ini` `path_separator = os` warning cleanup, `*italic*` + `[S#]` citation support + `React.memo` message rows (`FC-017` resolved), and Vitest + React Testing Library component test suite (`FC-023` resolved) completed and verified against local **PostgreSQL 19** (`0` live Groq calls). Verified with **301 passed, 0 skipped, 1 third-party Starlette warning** backend `pytest`, **48 passed** frontend tests (`37` unit + `11` component), clean `typecheck` & `next build`, `openapi.json` (`0.6.3`) parity, `0` `pip-audit`/`npm audit` CVEs, full offline benchmarks, desktop (`1280x860`) & mobile (`375x812`) real-PostgreSQL + post-restart browser verification (5 host-verified screenshots), and [docs/phase7_deployment_checklist.md](./phase7_deployment_checklist.md).
> - **Phase 7 (`2026-12-15`):** Completed Finance Copilot V1.0 deployment readiness & final verification: implemented PostgreSQL-backed shared per-user/global inference quotas, bounded concurrency leases, and restart-persistent auth rate limits (`0003_shared_quota_and_limits`, **`FC-016` resolved**), authenticated JSON data export (`GET /account/export`) and reauthenticated cascade account deletion (`POST /account/delete`), `ProfileGoalsModal` active-tab fix, Vitest `isolate: true` + `setup.ts` state hygiene, fail-closed production startup validation + `asyncpg` `sslmode=require` normalization + same-origin `/api` proxy support, 20-document human-review checklist ([docs/knowledge_human_review_checklist.md](./knowledge_human_review_checklist.md), all `20` docs preserved `pending_human_review`), and free-tier deployment guide ([docs/deployment_guide.md](./deployment_guide.md), `render.yaml`). Verified with **306 passed, 0 skipped** backend tests, **49 passed** frontend tests (`37` unit + `12` isolated component), clean `typecheck` & `next build`, `openapi.json` (`1.0.0`) parity, `0` `npm`/`pip-audit` CVEs, full offline benchmarks, live PostgreSQL verification, and `13/16` controlled live Groq evaluation (`phase7_live_eval_20261215_133613Z.{json,md}`).

---

## Summary Counts by Status

| Severity | Total | Resolved | Partially Resolved | Pending | Informational |
| --- | ---: | ---: | ---: | ---: | ---: |
| **CRITICAL** | 0 | 0 | 0 | 0 | 0 |
| **HIGH** | 7 | 6 | 1 | 0 | 0 |
| **MEDIUM** | 9 | 8 | 1 | 0 | 0 |
| **LOW** | 7 | 6 | 1 | 0 | 0 |
| **INFORMATIONAL** | 3 | 2 | 0 | 0 | 1 |
| **Total** | **26** | **22** | **3** | **0** | **1** |

---

## Phase 5.3–6.3 Completed Remediations & Phase 7 Deployment Blockers

- **Dependency & Build Security (`FC-007`, `FC-023`, `FC-026`):** Upgraded `next` (`15.5.29` -> `16.5.1`) and `postcss` (`8.4.31` -> `8.5.23`) with `npm audit` reporting `0` vulnerabilities; pinned runtime Python dependencies in `backend/requirements.txt` and verified `pip-audit` = `0` vulnerabilities; added Vitest + React Testing Library component tests (`FC-023` resolved).
- **Configuration & Operational Hardening (`FC-010`, `FC-011`, `FC-016`, `FC-021`, `FC-022`, `FC-024`):** Enforced explicit `ALLOWED_PREVIEW_ENVIRONMENTS` allowlist (staging/unknown fail closed to `strict`), bounded config parsers, validated CORS origins with `expose_headers=["Retry-After"]`, effective RAG health reporting, dynamic `date.today()`, safe `tracemalloc` cleanup, `source_references` fingerprinting, strict duration parsing, locked async cold knowledge init, and per-process single-flight deduplication for concurrent duplicate `client_request_id` requests.
- **Frontend, UX, BM25 & Evaluation Fixes (`FC-017`, `FC-018`, `FC-019`, `FC-020`, `FC-012`, `E2E-H28`):** Completed bounded fetch timeouts, duplicate-submit locking, monotonic IDs, `:focus-visible` outlines, `*italic*` + `**bold**` + `[S#]` citation rendering, `React.memo` message rows (`FC-017` resolved), human-readable calculator labels, BM25 Indian/U.S. tokenization, `FC-012` review flags (all `20` docs remain `pending_human_review`), and `E2E-H28` dynamic mapping.
- **Public Deployment Blockers (Tracked in [docs/phase7_deployment_checklist.md](./phase7_deployment_checklist.md) for Phase 7):**
  1. **Human Knowledge Review (`FC-012`):** All `20` documents remain `pending_human_review`; priority evergreen docs must be manually reviewed and signed off before `STRICT` mode serves live regulatory/educational RAG answers.
  2. **Distributed / Account-Wide Quota & Multi-Worker Rate Limiting (`FC-016`):** Current `llm_max_session_live_requests` and `InMemoryAuthRateLimiter` are single-process only; shared PostgreSQL/edge rate limiting and account-wide Groq quota enforcement are required before public multi-worker deployment.
  3. **Privacy, Account Lifecycle & Data-Deletion Controls:** Self-service account deletion (cascading all user records), user-data export, and production hosting/backup controls remain required before public launch.
  4. **Inherent Non-Numeric Grounding Bounds (`FC-004`):** Conservative runtime checks remain paired with explicit UI honesty footers and disclaimers.

---

## Phase 5.2 Remediated Findings (`FC-001`, `FC-003`, `FC-004`, `FC-008`, `FC-009`, `FC-013`, `FC-014`)

- **`FC-001` (`HIGH`, `partially_resolved` — complete offline, awaiting Phase 5.3 live Groq pilot):** Added conservative deterministic calculator-explanation verification (`backend/app/finance/explanation_verifier.py`) checking role-labeled monetary amounts, rates, durations, swapped financial fields, target-status contradictions, ambiguous `'¥'` minor-unit sensitivity, and false calculator-execution claims on Round-1/Round-2 paths (`FinancialToolOrchestrator`). On failure, preserves structured calculator outputs, discards misleading prose, serves deterministic summary with `0` extra LLM calls, and surfaces `calculator_verification_status`.
- **`FC-003` (`HIGH`, `resolved` offline):** Hardened `FinancialQueryRouter` (`backend/app/services/query_router.py`): generalized credit-card / high-interest debt knowledge routing (`E2E-H12`), prioritized live market/FX conversion requests before currency conflicts (`E2E-H26`), fixed US income tax detection, prevented `$2025`/`₹2025` monetary figures from being misread as tax years, scoped numeric-choice ambiguity strictly to calculation intent, supported bare-number calculator inputs, prevented existing savings from masking missing savings targets, validated slots across ALL calculators in multi-calculator prompts, and isolated multi-jurisdiction statutory tax requests cleanly. Verified `30/30` routing benchmark + `49/49` applicable `route_selection=PASS` (`0 FAIL`) on the 50-case offline evaluation.
- **`FC-004` (`HIGH`, `partially_resolved` — complete offline, awaiting Phase 5.3 live Groq pilot):** Added conservative runtime grounding verifier (`backend/app/knowledge/grounding_verifier.py`) wired into `GroundedAnswerService` strictly over exact post-budget supplied passages (`built_context.sources`). Detects cross-source misattribution (including historical ETF vs. index-fund swap), unsupported numbers/percentages (including Rule-of-72 `6%–10%` range), contradictions, unsupported investment guarantees, uncited material assertions, and missing evidence (`E2E-H29` rejected at runtime -> `EVIDENCE_ONLY_FALLBACK`). Added `sources_human_approved`, explicit `grounding_verification_status`, narrowed `approved_for_production_use`, synced `shared/contracts/openapi.json` (`53,817` bytes) and updated frontend `KnowledgeSources.tsx` / `ChatInterface.tsx`.
- **`FC-008` (`MEDIUM`, `resolved` offline):** Scoped citation syntax validation (`backend/app/knowledge/citations.py`) to exact backend-assigned source prefixes so legitimate financial brackets (`[ITR1]`, `[FY2026]`, `[U.S. investors]`, `[S&P 500]`) pass cleanly while fabricated/malformed tokens (`[S99]`, `[S0]`, `[S-1]`, `[S]`, `[S1a]`, `[Source 1]`, `[1]`) remain strictly rejected; verified frontend parity in `frontend/src/lib/citations.test.ts`.
- **`FC-009` (`MEDIUM`, `resolved` offline):** Added public `FinancialToolOrchestrator.with_limits()` so `FinancialQueryService` never touches private `_registry`/`_dispatcher` or drops configured limits, removed dead ternary code, added a rate-limit/quota short-circuit skipping Part-2 upstream LLM calls after Part-1 429/quota exhaustion while still retrieving eligible local evidence with `0` extra calls (`retrieve_evidence_only_without_inference`), and preserved partial calculation/evidence results and error reasons under the hard `<= 2` inference ceiling.
- **`FC-013` (`MEDIUM`, `resolved` offline):** Updated `frontend/src/lib/conversation.ts` to pair user+assistant turns and exclude BOTH sides of failed, truncated, or `retrieval_error` exchanges plus abandoned unpaired user turns, and added defensive consecutive-user orphan stripping in `ChatService.prepare_context_history()`.
- **`FC-014` (`MEDIUM`, `resolved` offline):** JSON-escaped `<user_question format="json">` in `backend/app/knowledge/context_builder.py` preventing case-variant or injected tags (`</USER_QUESTION>`, `<grounding_constraints>`) from breaking framing, accounted for complete prompt framing overhead in `estimated_overhead_tokens`, and bound explicit query tax years into standalone `LocalKnowledgeRetriever.retrieve()` for historical-year matching.
- **Verification (`0` live Groq calls):** `229/229` backend `pytest` tests (`10` new in `backend/tests/test_phase52_verification.py`), `17/17` frontend tests, `tsc --noEmit` (`0` errors), `next build`, `OPENAPI_EXACT_MATCH: True`, `20/20` valid unreviewed KB docs (`pending_human_review`), `30/30` routing benchmark, `21/21` retrieval benchmark (`Hit@3=100%`), and 50-case offline report (`e2e_eval_offline_20261214_073309Z.{json,md}`).
- **Pending for Phase 5.3:** Controlled live Groq regression pilot (`FC-001`/`FC-004` live check), remaining security/runtime hardening (`FC-007` `postcss` CVE, `FC-010`, `FC-011`, `FC-016`, `FC-019`, `FC-021`), and human review of the `20` knowledge documents (`FC-012`).

---

## Phase 5.1 Remediated Findings (`FC-002`, `FC-015`, `FC-001`)

### `FC-002` — Decimal Overflow & Numerical Safety (Milestone 5.1A)
- **Severity:** `HIGH`
- **Status:** `resolved` (Verified offline in Phase 5.1; `219/219` backend `pytest` passing)
- **Original Root Cause:** `INTERNAL_DECIMAL_PRECISION = 50` caused unhandled `decimal.InvalidOperation` during `quantize(0.01)` on extreme schema-valid inputs (`CI_MAX_DAILY` ~`2.69e55`, `SIP_MAX` ~`5.1e53`, `SG_MAX` ~`5.1e53`, and `EF_TINY_CONTRIB` `1e-40` -> `1.2e54` months).
- **Implemented Correction:** Raised working precision to `64` digits (`INTERNAL_DECIMAL_PRECISION = 64`), enforced explicit output bounds (`MAX_OUTPUT_MONETARY_AMOUNT = 10^24`, `MAX_ESTIMATED_MONTHS_OUTPUT = 120,000` months), added separate input precision/exponent guards for money (`<= 3dp`, exponent `[-12, 18]`), rates (`<= 8dp`), and durations (`<= 6dp`), wrapped arithmetic/quantization in controlled `FinancialNumericalBoundsError` / `FinancialPrecisionError`, and mapped them cleanly in `ToolDispatcher` (`numerical_bounds_exceeded` / `unsupported_monetary_precision`).
- **Files Affected:** `backend/app/finance/models.py`, `compound_interest.py`, `recurring_investment.py`, `loan.py`, `emergency_fund.py`, `savings_goal.py`, `backend/app/finance/__init__.py`, `backend/app/tools/dispatcher.py`, `backend/tests/test_finance.py`.
- **Verification:** All 4 reproduced overflow cases now raise controlled domain errors (`test_fc002_all_four_reported_decimal_overflows_raise_controlled_domain_errors`), while valid maximum bounds and near-zero rates (`0.0001%`, `0.000001%`) compute accurately (`test_fc002_maximum_accepted_bounds_and_near_zero_rates_succeed_accurately`).

### `FC-015` — Sub-Minor-Unit Precision Paradoxes & Scientific Notation Serialization (Milestone 5.1A)
- **Severity:** `MEDIUM`
- **Status:** `resolved` (Verified offline in Phase 5.1; `219/219` backend + `16/16` frontend tests passing)
- **Original Root Cause:** Inputs like `100.004` (Emergency Fund) and `1000.004` (Savings Goal) displayed as `100.00` / `1000.00` while driving `600.02` / `req=0.01` paradoxes; `str(Decimal("1E+3"))` leaked raw scientific notation into `validated_inputs`, deterministic summaries, and `CalculationCard`.
- **Implemented Correction:** Added `validate_monetary_input_precision()` rejecting non-zero digits beyond the active currency's minor-unit precision (`0` for JPY/KRW, `2` default / USD/INR/etc., `3` for KWD/BHD) with `FinancialPrecisionError` while accepting exact trailing-zero values (`100.000`). Added `normalize_fixed_decimal()` + `format_decimal_fixed()` in backend (`models.py`, `tools/models.py`, `tools/formatter.py`) and `normalizeFixedPointString()` in `frontend/src/lib/formatting.ts`.
- **Verification:** `test_fc015_sub_minor_unit_precision_rejected_and_fixed_point_serialization_eliminates_sci_notation` (`PASS`) and frontend `normalizeFixedPointString` test (`PASS`).

### `FC-001` — Structured Currency Integrity, Scoped Inheritance, Propagation & Input Validation (Milestones 5.1B & 5.1C)
- **Severity:** `HIGH`
- **Status:** `partially_resolved` (Core structured currency pipeline, scoped inheritance, narrow drift safeguard, frontend/OpenAPI sync, and Milestone 5.1C input validation boundary completed & verified offline; remaining live Groq verification, full calculator-prose semantic verifier (`FC-004` / Phase 5.2), and broader router/history refactoring (`FC-003` / Phase 5.3) remain tracked)
- **Implemented Correction:**
  - Created `backend/app/finance/currency.py` with an 11-currency registry (`INR`, `USD`, `CAD`, `AUD`, `EUR`, `GBP`, `JPY`, `CNY`, `KRW`, `KWD`, `BHD`) with exact ISO minor units (`0`/`2`/`3`), compound-aware resolution (`CAD $10,000` -> `CAD`, `US$15,000` -> `USD`), strict ambiguity preservation (`$`/`dollars` and `¥` never assume `USD`/`JPY`), scoped same-topic user-only inheritance (`extract_same_topic_calc_user_turns` blocks unrelated rent & assistant leakage), end-to-end `CurrencyContext` propagation (`ToolDispatcher` -> Round-2 JSON -> `ChatCalculationItem` -> `shared/contracts/openapi.json` -> `CalculationCard.tsx`), removal of conversation-wide frontend guessing in `ChatInterface.tsx`, and narrow Round-2 numeric currency-drift safeguard (`currency_mismatch_fallback` with `0` extra LLM calls).
  - Created `backend/app/finance/input_validation.py` cross-checking LLM-extracted arguments against explicit user magnitudes (`lakh`/`crore`, Indian/Western commas), annual percentage rates, months vs. years (including English word numbers), role anchors (`initial_investment` vs `monthly_contribution`, `existing_savings` vs `target_amount`, `essential_monthly_expenses`), explicit timing, follow-up overrides, and ambiguous alternatives before calculator execution (`input_contradiction` / `ambiguous_input_values`).
- **Verification:** `23/23` tests in `backend/tests/test_currency_and_validation.py`, `219/219` total backend tests, `16/16` frontend tests, `tsc --noEmit`, `next build`, `OPENAPI_EXACT_MATCH: True`, `30/30` routing benchmark, `21/21` retrieval benchmark, and 50-case offline report (`e2e_eval_offline_20261214_070411Z.{json,md}`, `0` live Groq calls).
- **Outstanding Scope (Tracked in Phase 5.2 / 5.3):** Live Groq pilot re-verification (`0` live calls permitted in Phase 5.1); full calculator-prose numerical consistency & semantic grounding verifier (`FC-004`, Phase 5.2); broader router & conversation-history refactoring including live FX phrase coverage (`E2E-H26`, `FC-003`, Phase 5.3).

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
| `FC-001` | `HIGH` | Unstructured currency pipeline & calculator-prose consistency | `resolved` | **Phase 5.1–5.3** | Verified offline + `5/5` live calculator cases (`E2E-H03`, `E2E-H06`, `E2E-H09`, `E2E-H21`, `E2E-H24`) with `0` currency drift and `consistent_with_tool_outputs`. |
| `FC-002` | `HIGH` | Extreme schema-valid calculator inputs raise `decimal.InvalidOperation` | `resolved` | **Phase 5.1A** | Resolved & verified offline (`64`-digit Decimal, `10^24` & `120,000m` bounds, `FinancialNumericalBoundsError`). |
| `FC-003` | `HIGH` | Systematic `FinancialQueryRouter` regex/slot bugs & benchmark overfitting | `resolved` | **Phase 5.2–5.3** | Verified `30/30` routing benchmark, `49/49` offline, and `11/11` live/zero-inference pilot routing (`0` misroutes). |
| `FC-004` | `HIGH` | Missing runtime grounding/attribution/consistency verifier & overstated `approved_for_production_use` | `partially_resolved` | **Phase 5.2–5.3** | Runtime verifier caught `E2E-H21` uncited claims live -> safe `evidence_only_fallback`; retained partial because manual audit (`E2E-H16`) showed non-numeric elaborations remain beyond lexical checks. |
| `FC-005` | `HIGH` | Evaluation `TestClient` + shared `AsyncGroq` event-loop closure & request accounting | `resolved` | **Phase 5.0–5.3** | Verified offline + `15/15` sequential live Groq completions on one persistent async loop with `0` loop/transport errors. |
| `FC-006` | `HIGH` | Pre-budget evidence capture, HTTP 200 error state misclassification, doc-ID completeness, currency-blind scorer | `resolved` | **Phase 5.0–5.3** | Resolved in Phase 5.0 + Phase 5.3 `E2E-H28` dynamic post-budget source-ID mapping fix. |
| `FC-007` | `HIGH` | Frontend transitive `postcss@8.4.31` High CVEs via `next@15.5.29` | `resolved` | **Phase 5.3** | Upgraded `next` to `16.5.1` (`postcss@8.5.23`); `npm audit` & `npm audit --omit=dev` report `0` vulnerabilities; `next build` & browser smoke tests pass. |
| `FC-008` | `MEDIUM` | False-positive citation rejection on `[ITR1]`, `[FY2026]`, `[U.S. investors]`, `[S&P 500]` | `resolved` | **Phase 5.2** | Resolved offline with active-prefix citation parsing & backend/frontend parity tests. |
| `FC-009` | `MEDIUM` | `COMBINED` private state access, dropped config, Part-2 call after 429, dead code | `resolved` | **Phase 5.2** | Resolved offline (`with_limits()`, dead code removed, 429/quota short-circuit with 0-inference local evidence fallback). |
| `FC-010` | `MEDIUM` | Production `tracemalloc.start()`/`stop()` without `try...finally` in `indexing.py` | `resolved` | **Phase 5.3** | `enable_memory_profiling=False` by default; explicit profiling wrapped in `try...finally`; verified in `test_phase53_security_and_ops.py`. |
| `FC-011` | `MEDIUM` | Feature-flag mismatch, `APP_ENV` blocklist vs allowlist, frozen `as_of_date`, unbounded config | `resolved` | **Phase 5.3** | Strict `ALLOWED_PREVIEW_ENVIRONMENTS`, bounded finite config, CORS validation + `Retry-After` exposure, effective RAG health reporting, Path-A safety parity, dynamic `date.today()`. |
| `FC-012` | `MEDIUM` | Knowledge base content vs metadata drift (rescinded SEC Form N-Q, `8%` neutral debt rule) | `partially_resolved` | **Phase 5.3 / Human Review** | Added `metadata_review_flags` & review recommendations on all `4` audited SEC docs (participating in validation & fingerprinting); all `20` docs remain `pending_human_review` (public-deployment blocker). |
| `FC-013` | `MEDIUM` | Frontend outbound history retains orphaned user messages from failed/truncated turns | `resolved` | **Phase 5.2** | Resolved offline (paired exchange filtering in `conversation.ts` + defensive consecutive-user stripping in `ChatService`). |
| `FC-014` | `MEDIUM` | Incomplete XML tag escaping in `context_builder.py` & standalone retriever year binding | `resolved` | **Phase 5.2** | Resolved offline (JSON-escaped `<user_question>`, complete overhead budgeting, standalone historical-year binding). |
| `FC-015` | `MEDIUM` | Sub-cent monetary display paradoxes & raw scientific notation (`1E+3`) | `resolved` | **Phase 5.1A** | Resolved in Milestone 5.1A (minor-unit precision validation `0`/`2`/`3` dp + fixed-point serialization eliminating `1E+3`). |
| `FC-016` | `MEDIUM` | Per-process request ceiling not multi-worker safe & dropped `Retry-After` on HTTP 429 | `resolved` | **Phase 5.3 / Phase 7** | HTTP 429 `Retry-After` propagation resolved in Phase 5.3; Phase 7 added PostgreSQL-backed atomic per-user & shared application hourly/daily quotas, short-TTL concurrency leases (`0003_shared_quota_and_limits`), and restart-persistent `PostgresAuthRateLimiter` verified on real PostgreSQL 19 (`test_phase7_production_quota_and_privacy.py`). |
| `FC-017` | `LOW` | Frontend UX, focus ring a11y, fetch timeouts, `Date.now()` keys, memoization, `*italic*` | `resolved` | **Phase 5.3 / Phase 6.3** | Completed bounded timeouts, duplicate-submit lock, monotonic IDs, `:focus-visible` outlines, `*italic*` + `[S#]` citation parsing (`citations.ts`/`SafeFormattedText.tsx`), and `React.memo` message rows (`ChatInterface.tsx`). |
| `FC-018` | `LOW` | Duplicate dead bold parser (`formatting.ts`) & bold spans suppressing `[S#]` chips | `resolved` | **Phase 5.3** | Removed dead parser, supported `[S#]` chips inside `**bold**` spans (`citations.ts` + `SafeFormattedText.tsx`), verified in unit & browser tests. |
| `FC-019` | `LOW` | Internal tool function names (`calculate_loan_emi`) exposed in user-facing messages | `resolved` | **Phase 5.3** | Human-readable display names applied across frontend (`formatCalculatorDisplayName`), `query_router.py`, and `tools/formatter.py`. |
| `FC-020` | `LOW` | BM25 `"us"` down-weighted to `0.05` & Indian `1,00,000` comma grouping unnormalized | `resolved` | **Phase 5.3** | Fixed in `ranking.py` and verified in `test_phase53_security_and_ops.py` & `test_knowledge_retrieval.py` (`21/21`). |
| `FC-021` | `LOW` | Permissive Groq duration parser (`abc10s`, missing `d`) & Round-2 `allow_tool_calls=True` | `resolved` | **Phase 5.3** | Strict full-string duration parser + `d` unit + `unexpected_tool_calls_disabled` rejection when `tool_choice="none"` verified in `test_phase53_security_and_ops.py` & `test_tool_orchestration.py`. |
| `FC-022` | `LOW` | Sync disk/CPU RAG work on async FastAPI loop & import-time `create_application()` | `partially_resolved` | **Phase 5.3 / Phase 6+** | Locked async worker-thread cold knowledge init implemented (concurrent race fixed); import-time `app = create_application()` kept for `uvicorn` (`--factory` optional in Phase 6/7). |
| `FC-023` | `LOW` | `tsconfig.json` excludes `*.test.ts`, 0 React component tests, unpinned `requirements.txt`, stale doc header | `resolved` | **Phase 5.3 / Phase 6.3** | Added `tsconfig.test.json`, pinned runtime deps + `requirements-dev.txt`, synced OpenAPI (`0.6.3`), and added Vitest + React Testing Library component test suite (`11` passing component tests). |
| `FC-024` | `INFORMATIONAL` | `compute_catalog_fingerprint` omits `source_references` | `resolved` | **Phase 5.3** | Added `source_references` to `compute_catalog_fingerprint()` and verified via regression test. |
| `FC-025` | `INFORMATIONAL` | Independent `Fraction` oracle confirmed core calculator math within normal ranges | `informational` | N/A | Positive baseline confirmation. |
| `FC-026` | `INFORMATIONAL` | No automated Python CVE scanner (`pip-audit`/`safety`) installed | `resolved` | **Phase 5.3** | Added `pip-audit>=2.9.0,<3.0.0` to `requirements-dev.txt` and verified `0` vulnerabilities across `requirements.txt` and `.venv`. |
