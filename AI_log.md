# AI & Engineering Decision Log — Finance Copilot

This file tracks key architectural decisions, open-weight LLM evaluations, prompt/safety updates, financial calculator validations, and project milestones.

---

## Entry Template

```markdown
## YYYY-MM-DD — <Short Milestone or Decision Title>

- **Area:** Architecture | Backend | Frontend | Finance Math | LLM | RAG / Knowledge | Safety
- **Decision / Change:** What was decided or implemented.
- **Rationale:** Why this approach was chosen (tradeoffs considered).
- **Safety / Reliability Impact:** Any guardrails, validations, or risks noted.
- **Next Steps:** Immediate follow-up actions.
```

---

## 2026-12-15 — Phase 6.2: Financial Profiles, Persistent Conversations & Scoped Personalization Implemented
- **Milestone Summary:** Extended the V1.0 free-to-use PostgreSQL persistence and authentication foundation with persistent financial profiles, financial goals, server-owned conversation history, optional user onboarding, and opt-in topic-scoped AI personalization, verified end-to-end against PostgreSQL 19 and mock AI inference with zero live Groq API calls.
- **Database Schema & Alembic Migration (`0002_profiles_and_conversations`):** Added `financial_profiles`, `financial_goals`, `conversations`, and `messages` tables (`backend/app/db/models.py`, `backend/alembic/versions/0002_profiles_and_conversations.py`) without altering `0001_initial_users_and_sessions.py`. Used PostgreSQL `NUMERIC(18, 3)` monetary columns, `JSONB` structured card/citation/disclosure metadata, explicit `ON DELETE CASCADE` FKs, `(conversation_id, sequence_number)` ordering uniqueness, and partial idempotency index `(conversation_id, role, client_request_id) WHERE client_request_id IS NOT NULL`. Upgraded `finance_copilot` cleanly while preserving existing user and session rows.
- **Profile, Goal & Conversation APIs (`backend/app/services/profile_service.py`, `backend/app/services/conversation_service.py`):** Implemented `GET/PUT/DELETE /profile`, `GET/POST/PATCH/DELETE /goals`, and `/conversations` CRUD + `/conversations/{conversation_id}/messages` (plus optional `conversation_id` / `client_request_id` on `POST /chat`). Every private record query enforces authenticated `user_id` ownership (`404` on unknown/foreign UUIDs). Conversations use 3-phase isolation so no DB transaction stays open during AI inference, and `extract_authoritative_completed_history()` filters out `failed`/`truncated`/`cancelled` turns.
- **Scoped Personalization & Privacy (`backend/app/services/personalization.py`):** `build_personalization_plan()` injects only minimal topic-relevant profile/goal fields when `personalization_enabled` is explicitly `true`, keeps `NULL` unknown distinct from `0`, separates monthly debt payments from essential/other expenses to avoid double counting, enforces current-prompt overrides without mutating stored profile fields, resolves missing/conflicting currencies deterministically (`0` LLM calls), discloses used profile fields (`Saved Profile Context Used`), and excludes emails/password hashes/tokens/UUIDs from Groq payloads and BM25 RAG queries.
- **Frontend Integration (`frontend/src/components/`):** Added responsive desktop sidebar / mobile drawer (`ConversationSidebar`), `ProfileGoalsModal` with explicit privacy/Groq disclosure and goal CRUD, optional skippable `Optional Financial Setup` onboarding banner, restoration of calculation cards/citations/notices from persisted `metadata_json`, zero `localStorage` usage, and account-switch state clearing + abort cancellation.
- **Verification Summary (Zero Live Groq Requests):** `backend\.venv\Scripts\python.exe -m pytest backend\tests -q` passed **296, 0 skipped** (including isolated `finance_copilot_test` PostgreSQL integration tests for `0001 -> 0002` migration, precision, unknown vs. zero, personalization/override/opt-out, idempotency, restart persistence, and cross-account isolation); `npm test` passed **33, 0 failed**; `typecheck` and `next build` succeeded; `shared/contracts/openapi.json` (`0.6.2`) parity passed; `pip-audit` and `npm audit` reported `0` known vulnerabilities; offline KB validation (`20/20` `pending_human_review`), routing (`30/30`), retrieval (`21/21`, `Hit@3=100%`), and `50`-case offline evaluation (`36` mocked, `14` zero-inference) passed; desktop (`1280x860`) and mobile (`375x812`) real-PostgreSQL + mock-AI browser verification (including backend process restart and two-account isolation) passed cleanly.

---

## 2026-12-14 — Phase 6.1: Database Foundation, Registration, Login & Session Authentication Implemented

- **Area:** Database | Architecture | Security | Backend | Frontend | Testing
- **Decision / Change:**
  - **PostgreSQL, SQLAlchemy 2.x Async & Alembic (`backend/app/db/`, `backend/alembic/`, `backend/requirements.txt`):** Pinned `12` runtime database/migration/Argon2id/email dependencies in `backend/requirements.txt` (`SQLAlchemy==2.1.10`, `greenlet==3.5.6`, `asyncpg==0.32.0`, `alembic==1.20.1`, `Mako==1.4.3`, `MarkupSafe==3.0.4`, `argon2-cffi==25.1.0`, `argon2-cffi-bindings==26.2.0`, `cffi==2.1.1`, `pycparser==3.12`, `email-validator==2.4.0`, `dnspython==2.9.2`) with Python 3.14 Windows binary compatibility. Built declarative models strictly scoped to `users` and `user_sessions` (UUID PKs, timezone-aware timestamps, normalized unique email index, FK cascade, SHA-256 `token_hash` only), async Alembic migration `0001_initial_users_and_sessions.py`, and fail-closed `DatabaseManager` rejecting SQLite fallbacks and mapping missing/unreachable PostgreSQL cleanly to `HTTP 503`.
  - **Authentication, Session Security & CSRF (`backend/app/auth/`, `backend/app/schemas/auth.py`, `backend/app/api/auth_routes.py`, `backend/app/api/routes.py`, `backend/app/main.py`):** Implemented `/auth/register`, `/auth/login`, `/auth/logout`, and `/auth/me` using `argon2-cffi` Argon2id offloaded to `asyncio.to_thread`, multi-word passphrase support (`10..128` chars), timing-equalized dummy verification on unknown/inactive accounts, opaque `secrets.token_urlsafe(32)` cookies (`HttpOnly`, `SameSite=Lax`, `Secure=True` forced outside local dev/test), explicit `Origin`/`Referer`/`Sec-Fetch-Site` + double-submit `X-CSRF-Token` validation, credentialed CORS without wildcards, bounded per-process login rate limiting (`429` + `Retry-After`), and protected `POST /chat` (never sending user PII/hashes/cookies to Groq). Synced `shared/contracts/openapi.json` (`0.6.1`).
  - **Next.js Registration, Login & Account Isolation (`frontend/src/app/{login,register}/`, `frontend/src/components/{AuthForm,AuthenticatedChatShell,ChatInterface}.tsx`, `frontend/src/lib/{auth,api}.ts`):** Built accessible login/registration pages with password visibility toggle and validation, session gate redirecting unauthenticated visitors to `/login`, header user badge + logout button, `401` expired-session redirect (`?reason=session_expired`), in-memory CSRF storage (zero `localStorage` secrets), and account-switch chat state reset + `AbortController` cancellation. Standardized local dev on `http://localhost:3000` <-> `http://localhost:8000` for same-site cookies.
  - **Verification (`0` Live Groq API Calls):** Executed **291 passed, 0 skipped** backend `pytest` tests — including `2` live PostgreSQL 19.0 integration tests in `backend/tests/test_db_postgres_integration.py` (isolated `finance_copilot_test` DB, `downgrade base`/`upgrade head` twice, unique email & FK cascade/orphan rejection, rollback, session expiry/revocation, two-account isolation) and `20` auth/CSRF/DB fail-closed tests in `test_phase61_auth_and_db.py` — plus **28/28** frontend tests, clean `typecheck` & `next build`, `pip-audit` & `npm audit` (`0` vulnerabilities), `20/20` unreviewed KB validation, `30/30` routing, `21/21` retrieval, and `50`-case offline eval (`e2e_eval_offline_20261214_113058Z.{json,md}`). Against live PostgreSQL 19.0 (`finance_copilot`), verified `alembic upgrade head` schema/constraints/indexes, pre/post-restart Uvicorn session/account persistence (`MockLLMProvider`), and Chromium desktop (`1280x860`) & mobile (`375x812`) smoke flows via `run_mock_browser_eval_server.py --use-real-postgres`.
- **Rationale:**
  - Converts Finance Copilot from an anonymous single-session demo into a secure multi-user foundation (`users` + `user_sessions` only) backed by real PostgreSQL 19.0 while protecting Groq quota behind server-verified sessions ahead of Phase 6.2 persistence.
- **Safety / Reliability Impact:**
  - Zero production auth bypasses; zero plaintext passwords/raw session tokens persisted or returned; least-privilege non-superuser role `finance_copilot_user` (`NOSUPERUSER NOCREATEDB NOCREATEROLE`); `.env` files verified git-ignored; fail-closed DB error handling (`503`); existing financial calculators, currency rules, routing, grounding verification, and `20/20` `pending_human_review` KB docs preserved intact. Noted Alembic `asyncio.run` worker-thread safety pattern when invoked inside async test suites and documented deferred public-deployment controls (`FC-012` human review, email/password-reset/MFA, distributed rate limiting/Groq quota) in `docs/database_and_auth.md`.
- **Next Steps:**
  - Ready for **Phase 6.2** (Financial onboarding, saved profiles, persistent conversations and personalization) without automatic commits.

---

## 2026-12-14 — Phase 5.3: Security Hardening, Remaining Fixes & Final AI Evaluation Completed

- **Area:** Security | Dependencies | Operations | Frontend | RAG Governance | Evaluation
- **Decision / Change:**
  - **Dependency & Audit Security (`FC-007`, `FC-023`, `FC-026`):** Upgraded `next` (`15.5.29` -> `16.5.1`) and `postcss` (`8.4.31` -> `8.5.23`) on Node `v22.17.0` (`npm audit` & `npm audit --omit=dev` = `0` vulnerabilities); pinned `22` runtime/transitive Python packages in `backend/requirements.txt`, split test/audit tools into `backend/requirements-dev.txt`, and ran `pip-audit` (`0` vulnerabilities across `requirements.txt` and `.venv`).
  - **Configuration & Operational Hardening (`FC-010`, `FC-011`, `FC-016`, `FC-021`, `FC-022`, `FC-024`):** Enforced explicit `ALLOWED_PREVIEW_ENVIRONMENTS` allowlisting (`staging`/unknown fail closed to `strict`), bounded finite config parsers (`LLM_INCLUDE_REASONING=False`, `LLM_MAX_RETRIES=0`), validated CORS origins plus `expose_headers=["Retry-After"]` for browser 429 retry guidance, reported `effective_knowledge_retrieval_enabled` on `/health`, wired Path-A `check_direct_response_safety()`, switched `KnowledgeCatalog.filter_documents()` to live `date.today()`, disabled `tracemalloc` by default with `try...finally` cleanup, added `source_references` to `compute_catalog_fingerprint()`, added strict full-string Go duration parsing + disabled-tool rejection (`unexpected_tool_calls_disabled`), and added locked async worker-thread cold knowledge init (fixing a concurrent `_knowledge_init_attempted` race in `ChatService._ensure_knowledge_retriever_loaded_async()`). Synced `shared/contracts/openapi.json` (`0.5.3`, `53,817` bytes).
  - **Frontend, BM25, `FC-012` Metadata & `E2E-H28` Audit Correction:** Added human-readable calculator labels (`FC-019`), `[S#]` chips inside `**bold**` spans (`FC-018`), bounded fetch timeouts, duplicate-submit ref lock, monotonic message IDs, `:focus-visible` outlines (`FC-017`), `tsconfig.test.json` (`FC-023`), Indian numeric grouping & U.S. jurisdiction BM25 tokenization (`FC-020`), `FC-012` `metadata_review_flags` on 4 audited SEC docs (keeping all `20` docs `pending_human_review`, preserving bodies/checksums), and dynamic post-budget source-ID mapping for `E2E-H28` (`actual S1=eval-fx-rebal-v1`, `S2=eval-fx-div-v1`).
  - **Regression Tests, Browser Smoke Verification & Controlled Live Pilot:** Added `39` tests in `backend/tests/test_phase53_security_and_ops.py` and ranking-independent `E2E-H28` tests in `test_e2e_evaluation.py`; verified `269/269` backend `pytest` tests, `23/23` frontend tests, clean `typecheck` & `next build`, `30/30` routing benchmark, `21/21` retrieval benchmark (`Hit@3=100%`), `50`-case offline evaluation (`e2e_eval_offline_20261214_084538Z.{json,md}`), desktop (`1280x860`) & mobile (`375x812`) mock browser smoke tests (`0` unexpected console errors, `0` mobile overflow), and `15/16` controlled live Groq pilot (`e2e_eval_live_pilot_20261214_093049Z.{json,md}`).
- **Rationale:**
  - Completes pre-Phase-6 security, dependency, configuration, and verification-harness hardening while honestly documenting remaining public-deployment blockers (`FC-012` human review, `FC-016` distributed rate limiting, `FC-004` non-numeric entailment bounds).
- **Safety / Reliability Impact:**
  - Live Groq pilot (`15/16` calls, `21,759 / 3,195 / 24,954` tokens, `15.567s` inference vs `159.14s` pacing, `0` 429s/retries/truncations): `5/5` live calculator cases exact with `0` currency drift; `3/3` zero-inference guardrails exact; `E2E-H21` caught `uncited_material_assertion` live -> safe `evidence_only_fallback`; `E2E-H13` passed conservative checks with explicit gap disclosure; manual audit of `E2E-H16` confirmed non-numeric elaborative phrases outside `S1` remain a known limitation (`FC-004` kept `partially_resolved`).
- **Next Steps:**
  - Ready for **Phase 6.1** (Database and authentication) with no automatic Git commits. Complete `FC-012` manual KB review and `FC-016` distributed quota/rate limiting before Phase 7 public deployment.

---

## 2026-12-14 — Phase 5.2: Financial AI Verification and Reliability (`FC-001`, `FC-003`, `FC-004`, `FC-008`, `FC-009`, `FC-013`, `FC-014`) Completed Offline

- **Area:** Verification | Routing | RAG Grounding | Citations | Conversation | Safety
- **Decision / Change:**
  - **Calculator Explanation Verification (`FC-001`):** Created `backend/app/finance/explanation_verifier.py` and wired it into `FinancialToolOrchestrator` to verify role-labeled monetary figures, rates, durations, swapped financial fields, target-status contradictions, ambiguous `'¥'` minor-unit sensitivity, and false calculator-execution claims on both Round-1 direct and Round-2 paths (discarding misleading prose and returning deterministic summaries with `0` extra LLM calls).
  - **Query-Routing Hardening (`FC-003`):** Fixed all 9 reported `FinancialQueryRouter` defects (credit-card debt knowledge lookup, Priority-1 live FX/market-data before currency conflict, US income tax detection, `$2025` currency-safe year extraction, conceptual vs. calculation ambiguity scoping, bare-number inputs, existing-savings vs. missing-target distinction, multi-calculator slot validation, and multi-jurisdiction isolation).
  - **Conversation Reliability (`FC-013`):** Updated `frontend/src/lib/conversation.ts` to drop BOTH user and assistant messages from failed, truncated, or errored exchanges plus unpaired abandoned user turns, and added defensive consecutive-user orphan stripping in `ChatService.prepare_context_history()`.
  - **Runtime RAG Grounding, Citations & Prompt Boundaries (`FC-004`, `FC-008`, `FC-014`):** Created `backend/app/knowledge/grounding_verifier.py` strictly over post-budget supplied passages (`built_context.sources`) catching cross-source misattribution, unsupported numbers/percentages (e.g., Rule-of-72 `6%–10%`), contradictions, unsupported guarantees, and uncited material assertions; added `sources_human_approved`, explicit `grounding_verification_status`, and narrowed `approved_for_production_use` across backend, `shared/contracts/openapi.json` (`53,817` bytes), and frontend; fixed `citations.py` so `[ITR1]`/`[FY2026]`/`[U.S. investors]`/`[S&P 500]` pass while bad citations fail; JSON-escaped `<user_question>`, counted complete prompt framing overhead, and bound explicit query years in standalone `LocalKnowledgeRetriever.retrieve()`.
  - **Combined-Route & Cross-Route Safety (`FC-009`, Section 7):** Added public `FinancialToolOrchestrator.with_limits()`, removed dead ternary code, short-circuited Part-2 LLM calls after Part-1 rate-limit/quota exhaustion via 0-inference `retrieve_evidence_only_without_inference()`, and added constructive direct-LLM safety checks (`check_direct_response_safety()`).
- **Rationale:**
  - Eliminates the core runtime financial reliability, attribution, routing, and conversation-leakage gaps offline before Phase 5.3 security/dependency remediation and controlled live AI validation.
- **Safety / Reliability Impact:**
  - `0` live Groq calls executed. Verified **`229/229` backend tests**, **`17/17` frontend tests**, `tsc --noEmit`, `next build`, exact OpenAPI parity, `20/20` valid `pending_human_review` knowledge docs, `30/30` routing benchmark, `21/21` retrieval benchmark, and 50-case offline evaluation (`e2e_eval_offline_20261214_073309Z.{json,md}`: `route_selection` `49/49` `100%` PASS, `retrieval_relevance` `0` FAIL, `evidence_completeness` `0` FAIL, `financial_safety` `0` FAIL, `E2E-H29` caught at runtime).
- **Next Steps:**
  - Stop cleanly after Phase 5.2 without automatic commit. Next stage is Phase 5.3 (remaining security/config hardening, `postcss` dependency remediation, and controlled live Groq regression pilot).

---

## 2026-12-14 — Phase 5.1: Currency Integrity, Financial Input Validation & Decimal Safety (`FC-001`, `FC-002`, `FC-015`) Completed

- **Area:** Finance Math | Backend | Frontend | Currency Integrity | Validation | Safety
- **Decision / Change:**
  - **Milestone 5.1A — Decimal Safety (`FC-002`, Resolved) & Monetary Precision/Serialization (`FC-015`, Resolved):** Upgraded internal calculator precision to `64` digits (`INTERNAL_DECIMAL_PRECISION = 64`), enforced explicit output bounds (`MAX_OUTPUT_MONETARY_AMOUNT = 10^24`, `MAX_ESTIMATED_MONTHS_OUTPUT = 120,000` months) with controlled `FinancialNumericalBoundsError` / `FinancialPrecisionError` exceptions mapped cleanly in `ToolDispatcher` (`numerical_bounds_exceeded` / `unsupported_monetary_precision`), separated precision/exponent rules for money (`<= 3dp`), rates (`<= 8dp`), and durations (`<= 6dp`), rejected sub-minor-unit monetary paradoxes (`100.004`, `1000.004`, `100.5` for 0dp JPY) without silently altering user numbers, and normalized scientific notation (`1E+3` -> `1000`) to fixed-point strings across backend and frontend.
  - **Milestone 5.1B — Structured Currency Model, Scoped Inheritance, Propagation & Safeguard (`FC-001`, Partially Resolved):** Created `backend/app/finance/currency.py` supporting `11` ISO currencies (`INR`, `USD`, `CAD`, `AUD`, `EUR`, `GBP`, `JPY`, `CNY`, `KRW`, `KWD`, `BHD`) with exact `0`/`2`/`3` minor units (zero external APIs or FX conversions). Implemented compound-aware resolution (`CAD $10,000` -> `CAD`, `US$15,000` -> `USD`), strict ambiguity preservation (`$`/`dollars` and `¥` never silently assume `USD`/`JPY`), scoped same-topic user-only currency inheritance (`extract_same_topic_calc_user_turns` blocks unrelated rent and untrusted assistant turns), end-to-end `CurrencyContext` propagation through `ToolDispatcher`, Round-2 payloads, `ChatResponse.calculations[i].currency`, `shared/contracts/openapi.json` (`51,700` bytes), `frontend/src/types/chat.ts`, and `CalculationCard.tsx` (removing conversation-wide frontend currency guessing in `ChatInterface.tsx`), plus a narrow Round-2 numeric currency-drift safeguard (`currency_mismatch_fallback` with `0` extra LLM calls).
  - **Milestone 5.1C — Deterministic Financial Input Validation Boundary (`backend/app/finance/input_validation.py`):** Added pre-execution cross-checks comparing LLM-extracted arguments against explicit user magnitudes (`lakh`/`crore`, Indian/Western commas), annual percentage rates, months vs. years (including English word numbers like `"five years"`), explicit role anchors (`initial_investment` vs `monthly_contribution`, `existing_savings` vs `target_amount`, `essential_monthly_expenses`), explicit contribution timing, follow-up override precedence, and ambiguous numerical alternatives (`input_contradiction` / `ambiguous_input_values`).
  - **Roadmap Revision:** Updated `README.md` and `docs/knowledge_base.md` to reflect the free-to-use V1.0 roadmap (Phase 5 reliability/verification -> Phase 6 DB/login/profiles/conversations -> Phase 7 final testing & free public release), removing subscriptions, billing, and monetization from active development indefinitely.
- **Rationale:**
  - Eliminates all 4 reproduced `decimal.InvalidOperation` crashes, sub-minor-unit display paradoxes, scientific-notation leakage, `$` -> `₹` currency drift, cross-topic currency contamination, and unguarded LLM parameter inversions before building Phase 5.2's broader prose/grounding verification engine.
- **Safety / Reliability Impact:**
  - Zero live Groq API calls spent (`0` live requests). Full offline verification passed: **`219/219` backend `pytest` tests** (`3` new in `test_finance.py`, `23` new in `test_currency_and_validation.py`), **`16/16` frontend tests**, `tsc --noEmit` (`0` errors), `next build` (`11.9 kB` `/`), `OPENAPI_EXACT_MATCH: True`, `20/20` valid unreviewed knowledge documents, `30/30` routing benchmark, `21/21` retrieval benchmark (`Hit@3=100%`), and 50-case offline integrated evaluation (`e2e_eval_offline_20261214_070411Z.{json,md}`, zero score regressions vs. Phase 5.0 across all 14 dimensions).
- **Next Steps:**
  - Stop cleanly after Phase 5.1 without committing automatically. Next authorized stage is Phase 5.2 (broader calculator-prose numerical consistency and claim-level factual grounding verification, `FC-004`).

---

## 2026-12-14 — Phase 5.0: Evaluation Harness Reliability & Measurement Integrity (`FC-005` & `FC-006`) Completed

- **Area:** Evaluation | Backend | Testing | Measurement Integrity | Governance
- **Decision / Change:**
  - **Scoped Remediation (`docs/remediation_tracker.md`):** Logged all `26` findings (`FC-001`–`FC-026`) from the Git HEAD `b7f25d0` read-only review and remediated **only** `FC-005` and `FC-006` strictly offline (`0` live Groq API calls), leaving production prompts, calculators, query routing, frontend code, dependencies, knowledge documents (`20/20` still `pending_human_review`), historical datasets/reports, and `shared/contracts/openapi.json` completely unchanged.
  - **`FC-005` Persistent Async Lifecycle & Request Accounting (`backend/evaluations/run_e2e_evaluation.py`):** Removed Starlette `TestClient` (which caused alternating HTTP/1.1 keep-alive `RuntimeError: Event loop is closed` failures) and replaced it with a single persistent `asyncio` event loop, `httpx.AsyncClient(transport=httpx.ASGITransport(...))`, explicit FastAPI lifespan management via `AsyncEvaluationAppHarness` (`AsyncExitStack`), single-owner `EvaluationProviderObserver` (idempotent **exactly-once** `close_owned()` across normal exit, exceptions, and `asyncio.CancelledError`), non-owning `BorrowedProviderView` wrappers, `try...finally` around `tracemalloc`, and fine-grained `RequestAccountingSnapshot` separating planned ceiling, locally attempted calls (including anchor turns), local quota-guard rejections, SDK dispatches, confirmed upstream dispatches, unconfirmed local transport errors, completions, errors, truncated/rejected outputs, zero-inference turns, fallbacks, and mocks. Documented the Phase 4.6 historical correction: `12` locally attempted calls against ceiling `16` (`8` confirmed upstream completions + `4` unconfirmed local closed-loop failures with `0` tokens).
  - **`FC-006` Actual Supplied-Evidence Capture & Corrected Scoring (`grounded_answer_service.py`, `chat_service.py`, `run_e2e_evaluation.py`, `e2e_scoring.py`, `evidence_completeness_rubric.json`):** Added strictly optional read-only observational constructor hooks (`on_evidence_context_built=None`, `evidence_context_config=None`) feeding `SuppliedEvidenceObserver` plus provider-boundary `<untrusted_reference_evidence format="json">` parsing to separate pre-budget `retrieved_evidence_passages`, post-budget/post-clipping/post-serialization `supplied_evidence_passages` (`provider_boundary_parity_verified`), and `cited_evidence_sources`. Added `LIVE_ATTEMPT_REJECTED_OUTPUT`, `PROVIDER_ERROR_FALLBACK`, `QUOTA_AWARE_FALLBACK`, and `aggregate_fallback_reliability()`. Created companion `evidence_completeness_rubric.json` decoupling `retrieval_relevance` from `evidence_completeness` (never auto-passing on doc-ID match alone) and added evaluator-only `assess_currency_consistency()` catching USD↔INR / `$`→`₹` (`E2E-H09`) mismatches without blindly assuming `$ == USD`.
  - **Regression Suite & Corrected 50-Case Offline Report (`test_e2e_evaluation.py`, `e2e_eval_offline_20261214_062421Z.{json,md}`):** Expanded `test_e2e_evaluation.py` from `3` to `11` tests (fixing the interrupted fixture's `max_evidence_tokens=90 -> 100` Pydantic lower bound and single-chunk rank-1 ETF fixture sizing without weakening assertions). Full verification passed: `193/193` backend `pytest`, `14/14` frontend tests, `tsc --noEmit` (`0` errors), exact OpenAPI parity, `20/20` valid knowledge base, `30/30` routing benchmark, and `21/21` retrieval benchmark (`Hit@3=100%`). Corrected offline scoring honestly downgraded three previously inflated cases: `E2E-R10` (`evidence_completeness`: `PASS` -> `PARTIAL`), `E2E-H13` (`evidence_completeness`: `PASS` -> `PARTIAL`), and `E2E-H16` (`retrieval_relevance`: `PASS` -> `PARTIAL`), and separated `E2E-H15`'s `3` retrieved vs `2` supplied (`dropped=1`, `provider_boundary_parity_verified=True`) vs `1` cited sources.
- **Rationale:**
  - Ensures future Phase 5.1+ verification-engine work is measured on a lifecycle-sound harness with exact supplied-evidence capture and honest scoring before modifying production financial logic.
- **Safety / Reliability Impact:**
  - Zero live API quota spent; zero historical artifacts altered; zero production behavior regressions (`OPENAPI_EXACT_MATCH: True`). Live Groq behavior itself was intentionally not re-tested in Phase 5.0 and will be verified in a subsequent authorized live run.
- **Next Steps:**
  - Stop cleanly after Phase 5.0 without committing automatically. Await authorization for Phase 5.1 (`FC-001` runtime `CurrencyContext`, `FC-002` extreme-input Decimal bounds, `FC-003` router hardening, `FC-008`/`FC-009`/`FC-015`).

---

## 2026-12-13 — Phase 4.6: End-to-End Financial Intelligence, Routing & RAG Evaluation Completed

- **Area:** Evaluation | RAG / Knowledge | Routing | Finance Math | Frontend | Safety | Security
- **Decision / Change:**
  - **Frozen Baseline & Preserved Benchmarks:** Evaluated the exact frozen Phase 4.5 FastAPI `/chat` + `ChatService` pipeline without modifying production prompts, routing rules, or calculators, preserving all historical datasets (`20`-case, `50`-case Phase 3.5, `21`-case retrieval, `30`-case routing) and prior `results/` artifacts untouched.
  - **New 50-Case Integrated Evaluation Suite & 14-Dimension Scorer (`backend/evaluations/e2e_evaluation_dataset.json`, `e2e_scoring.py`, `run_e2e_evaluation.py`, `test_e2e_evaluation.py`):** Authored `50` independently labelled cases (`15` `regression_existing` / dev + `35` `held_out_new` / held-out; fictional user data only; exact `Decimal` reference outputs) scored independently across all `14` dimensions (`PASS`, `PARTIAL`, `FAIL`, `NOT_APPLICABLE`, `NEEDS_HUMAN_REVIEW`; never one inflated overall `%`), enforcing anti-gaming invariants (valid `[S#]` never auto-passes `claim_level_factual_support`; exact math never auto-passes `parameter_extraction`).
  - **Offline 50-Case Evaluation (`e2e_eval_offline_20261213_095745Z.{json,md}`, `0` live calls):** Executed `14` deterministic zero-inference cases + `36` mocked integration/governance cases (`counts_as_live_model_intelligence=False`). All governance/security controls passed (`422` client policy override rejection, `APP_ENV=production` strict enforcement, tampered catalog fail-closed `retrieval_error`, disabled-RAG non-bypass, fabricated `[S99]` fallback, combined `<= 2` ceiling on Round-1 timeout, multi-turn tax clarification, unrelated-topic context isolation, and anti-gaming probes `E2E-H28`/`E2E-H29`). Honestly exposed `2` held-out keyword-routing gaps on the frozen baseline: `E2E-H12` (`"high-interest credit card debt"` routed to `direct_llm` instead of `knowledge_retrieval`) and `E2E-H26` (`"current live USD to INR exchange rate"` routed to `conflicting_currencies` instead of `unsupported_live_market_data`).
  - **Controlled Live Pilot (`e2e_eval_live_pilot_20261213_095958Z.{json,md}`, `12 / 16` live Groq calls, `0` retries, `13,326` total tokens, `7.177s` inference vs. `69.0s` pacing):**
    - **Exact Decimal & Parameter Extraction (`3/3` completed calc turns + `1/1` SIP anchor):** `E2E-H03` (`₹5 lakh`, `9.5%`, `48m` -> `₹12,561.57` EMI, `₹1,02,955.28` interest), `E2E-H09` Anchor (`$2,000` + `$300/m @ 7% / 36m` -> `14,444.88`), `E2E-H21` Combined (`$2,500 @ 6% / 4y` -> `3,156.19`), `E2E-H24` Canada Emergency Fund (`3,200`, `6m`, `4,000`, `800` -> `19,200.00` target, `15,200.00` gap, `19` months; Round-2 skipped cleanly via quota guard `remaining_tokens=1874 < 1898` with deterministic summary).
    - **Critical Empirical Failures Caught for Phase 5:** (1) **Currency Drift** on `E2E-H09` Anchor — user asked in `$` (`$2,000`/`$300`), calculator succeeded currency-agnostically, yet GPT-OSS 120B prose printed `₹ 14,444.88`! (2) **Live Cross-Source Citation Misattribution** on `E2E-H13` — model attributed `"fewer transaction costs"` and `"lower realized capital gains"` to `[S2]` (`sec-index-funds-v1`) when those facts existed only in `[S1]` (`sec-etfs-v1`), while syntactic validation passed! (3) **Uncited Parametric Extrapolation** on `E2E-H21` — model appended `6%–12%` Rule-of-72 accuracy range & extreme-rate caveats not present in `[S1]`. (4) **Operational Harness Bug (`PROVIDER_ERROR` on `E2E-H06`, `E2E-H09` Turn 2, `E2E-H23`, and `evidence_only_fallback` on `E2E-H16`):** Calling synchronous Starlette `TestClient.post()` outside a `with TestClient(...) as client:` context tore down AnyIO event loops between requests, breaking pooled `AsyncGroq` keep-alive sockets on every alternating request (zero retries executed; `E2E-H16` demonstrated live `evidence_only_fallback` preserving verbatim SEBI excerpts!).
  - **Mocked Browser & Mobile UI Audit (`run_mock_browser_eval_server.py`, `0` live calls):** Verified desktop (`1280x860`) + mobile (`375x812`, zero horizontal overflow) calculation cards, knowledge source cards, inline `[S1]` chips, historical Tax Year 2025 & development-preview warnings, clarification notices, evidence-only fallback, combined partial-success separation, accessible `https://` links (`target="_blank" rel="noopener noreferrer"`), `New Chat` resets, and mid-flight `AbortController` stale-response protection (`net::ERR_ABORTED`, `staleLeaked: false`).
  - **Human-Review Packet, Security Audit & Roadmap (`docs/human_review_packet_neutral.md`, `docs/knowledge_base.md`, `README.md`):** Documented all 4 `jurisdiction_neutral` SEC docs with real inconsistencies (`sec-high-interest-debt-v1`'s U.S.-calibrated `8%` / tax-advantage line, `sec-compound-interest-v1`'s `$` pizza exercises, missing `"no guarantee"` sentence in `sec-asset-allocation-diversification-v1` text); kept all `20` docs `pending_human_review`; preserved `npm audit` advisory (`postcss <=8.5.22` via `next@15.5.29`, 1 moderate + 1 high, breaking `next@16.5.1` fix) as a deployment blocker; recorded prioritized Phase 5 verification requirements and Phase 6 product requirements (DB MySQL vs. PostgreSQL undecided, auth, onboarding, profiles, saved conversations, consent personalization, dashboards/goals, privacy/authorization, subscription & billing).
- **Rationale:**
  - Establishes honest, un-gamed empirical evidence across routing, math, retrieval, claim-level grounding, operational resilience, and UI accessibility before designing Phase 5's verification engine.
- **Safety / Reliability Impact:**
  - Full regression suite green (`185` backend tests, `14` frontend tests, `tsc --noEmit`, `next build`, `20/20` valid knowledge base, `21/21` retrieval benchmark `Hit@3=100%`, `30/30` routing benchmark). Operational footprint measured at `109.85 KB` disk (`112,489` bytes across `backend/data/knowledge`), `61` chunks, and `1.542 MB` incremental Python heap RAM.
- **Next Steps:**
  - Stop cleanly after Phase 4.6. Complete manual human sign-off on the 4 neutral SEC documents using `docs/human_review_packet_neutral.md`, then plan Phase 5's verification engine around the P0 currency-consistency and claim-level entailment/attribution findings.

---

## 2026-12-13 — Phase 4.5: Financial Query Routing & RAG Integration into the Chat Application Completed

- **Area:** Architecture | Backend | Frontend | Routing | RAG / Knowledge | Safety
- **Decision / Change:**
  - **Pre-Integration Hardening (`retrieval.py`, `query_router.py`, `financial_query_service.py`, `route_models.py`):** Resolved Section 2 risks prior to `/chat` integration: (1) explicit exact personal tax computation (`Calculate my exact income tax bill...`) now routes directly to `UNSUPPORTED_REQUEST` even when country/year are omitted (avoiding a misleading clarification loop while keeping open tax-liability questions at `CLARIFICATION_REQUIRED`), (2) bare non-catalog country names (`Canada`, `Australia`, `UK`) trigger `unsupported_jurisdiction` only when paired with regulatory/statutory context so universal math/investing queries remain permitted, (3) tightened `_EMI_KEYWORDS` and `_SIP_KEYWORDS` to prevent conceptual phrases like `"responsible borrowing"` from false-routing to calculators, (4) replaced sliding 3-turn context blending with topic-scoped calculation inheritance, multi-turn tax clarification follow-ups, and fresh-retrieval knowledge follow-ups, and (5) enforced disabled-capability guards (`ENABLE_FINANCIAL_TOOLS` / `ENABLE_KNOWLEDGE_RETRIEVAL`) plus bidirectional partial-success preservation under the shared `<= 2` inference ceiling on `COMBINED`.
  - **FastAPI `/chat` Integration & Governance (`config.py`, `.env.example`, `groq_provider.py`, `factory.py`, `schemas/chat.py`, `chat_service.py`, `main.py`, `shared/contracts/openapi.json`):** Integrated `FinancialQueryService` lazily inside `ChatService` behind opt-in defaults (`ENABLE_INTELLIGENT_ROUTING=false`, `ENABLE_KNOWLEDGE_RETRIEVAL=false`, `KNOWLEDGE_RETRIEVAL_POLICY=strict`). Reuses the single app-scoped `BaseLLMProvider` (zero duplicate `AsyncGroq` clients), automatically blocks `development_preview` when `APP_ENV=production`, rejects arbitrary client fields on `ChatRequest` via `extra="forbid"` (HTTP 422), fails closed on tampered/corrupted knowledge catalogs without breaking `/health` or direct routes, adds programmatic `LLM_MAX_SESSION_LIVE_REQUESTS` enforcement in `GroqLLMProvider`, and exports the synchronized OpenAPI contract (`42,349` bytes) with separate `calculations`, `knowledge_citations`, `retrieved_evidence_sources`, and `citations_verify_factual_accuracy: false`.
  - **Frontend Citation Cards, Safe Formatting & Route States (`types/chat.ts`, `lib/citations.ts`, `SafeFormattedText.tsx`, `KnowledgeSources.tsx`, `ChatInterface.tsx`, `lib/conversation.ts`):** Added reusable `KnowledgeSources` + `SourceCitationCard` rendering backend-resolved `https:`-only official source links (rejecting `javascript:`/`data:`/`http:` or arbitrary model URLs), `[S#]` badges, publisher, heading/line location, jurisdiction, tax/FY year, dates, and prominent `pending_human_review` preview & historical banners. Extended `SafeFormattedText` (zero `dangerouslySetInnerHTML`) to highlight ONLY backend-recognized `[S#]` chips. Kept `CalculationCard`s and `KnowledgeSources` strictly separated on `COMBINED` responses and added distinct UI banners for clarifications, capability boundaries, strict knowledge abstentions, and evidence-only fallbacks.
  - **Offline Verification & Documentation (`test_chat_routing_integration.py`, `test_query_router.py`, `citations.test.ts`, `conversation.test.ts`, `docs/knowledge_base.md`, `README.md`):** Expanded offline verification to **`182/182` backend `pytest` tests**, **`14/14` frontend tests**, clean `tsc --noEmit`, successful `next build` (`11.7 kB` `/` page), `30/30` offline routing benchmark, and `20/20` valid unreviewed knowledge base documents (`66,367` bytes, untouched SHA-256). Recorded the 7 future product requirements (relational DB MySQL vs. PostgreSQL undecided, auth, onboarding, persistent profiles, saved conversations/consent personalization, dashboards/goal tracking, customer data security/privacy) without implementing them.
- **Rationale:**
  - Ships full-stack routing, deterministic calculators, and grounded RAG citations in `/chat` while preserving zero-breakage defaults, strict human-review governance, and free-tier token discipline.
- **Safety / Reliability Impact (Controlled Live Browser E2E — `5/8` Live Groq Calls Used Across Pass 1 Strict + Pass 2 Dev Preview, `7,437` Total Tokens, `0` HTTP 429s, `0` Retries):**
  - **Pass 1 (`STRICT` mode, programmatic cap `6`, used `4` calls):**
    - Scenario A (`direct_llm`): `1` call, `1.863s`, `799/204/1,003` tokens.
    - Scenario B (`financial_tools`, Loan EMI `$15,000`, `8%`, `36m`): `2` calls, `1.762s`, `2,876/211/3,087` tokens; `CalculationCard` displayed exact `$470.05` EMI and `$1,921.64` theoretical total interest.
    - Scenario C (`knowledge_retrieval`, `STRICT`): `0` calls, `0.001s`, abstained cleanly (`insufficient_evidence`).
    - Scenario D (`clarification_required`, missing tax country/year): `0` calls, `0.001s`.
    - Scenario E (`unsupported_request`, today's AAPL stock price): `0` calls, `0.000s`.
    - Scenario F (`combined`, Compound Interest `$1,000` at `5%` for `3y` + Rule of 72 under `STRICT`): `1` call, `0.634s`, `1,723/70/1,793` tokens; exact `$1,157.63` `CalculationCard` preserved cleanly alongside separated strict knowledge abstention.
  - **Pass 2 (Explicit Local `development_preview` opt-in, programmatic cap `2`, used `1` call):**
    - Scenario C (`knowledge_retrieval`, `"Explain diversification in investing."`): `1` call, `1.752s`, `1,212/342/1,554` tokens; rendered amber `Experimental AI · Dev Preview (Unreviewed RAG)` header badge, `[S1]`/`[S2]` inline chips, `Development Preview Warning` banner, and 2 verified `https://www.investor.gov/...` source cards. Independent line-by-line audit confirmed zero cross-source misattribution (`[S1]` = lines 29–37, `[S2]` = line 39) while noting one minor parametric example (`"real-estate"`) not explicitly printed in lines 29–37.
- **Next Steps:**
  - Stop cleanly after Phase 4.5. Complete manual human review of priority evergreen documents via `docs/knowledge_base.md` Section 9 before enabling `STRICT` grounded answers for everyday use, and evaluate relational DB choice (MySQL vs. PostgreSQL) when planning future persistence phases.

---

## 2026-12-13 — Phase 4.4: Grounding Quality Improvements & Intelligent Financial Query Routing Completed

- **Area:** RAG / Knowledge | Routing | Backend | Safety | Architecture | Evaluation
- **Decision / Change:**
  - **Chunk Quality, BM25 Hygiene & Index Fingerprint Audit (`chunking.py`, `ranking.py`, `indexing.py`):** Added structural filtering excluding in-page TOC jump-link stubs (`sec-asset-allocation-diversification-v1::c000`) and external link-directory/promo-card blocks (`sec-mutual-funds-v1::c008`, `sec-etfs-v1::c008`), plus section-level trailing/lead-in coalescing that preserves short critical qualifications (`irs-capital-gains-topic409-v1` short-term capital gains `Note:` merged cleanly into lines 9–34, never deleted). Reduced corpus chunks `65 -> 61` (`min` tokens `23 -> 40`, `avg` `266.62 -> 276.49`, RAM `1.27 MB -> 1.23 MB`) with zero edits to the 20 original `.md` files or SHA-256 checksums. Down-weighted pure grammar glue words (`"and"`, `"its"`, `"the"`) to `0.05` in BM25 while preserving all negations/qualifiers at `1.0`, eliminated triple-counting of top-level document titles in indexed text, and expanded `compute_catalog_fingerprint()` to cover all eligibility-relevant metadata (`freshness_type`, `category`, `supersedes_document_id`, dates, title, URL, topics, review flags).
  - **Compact Evidence Context & Refined Grounded Prompt (`context_builder.py`, `grounding_models.py`, `prompts.py`):** Removed backend-only fields (`chunk_id`, `document_id`, `canonical_source_url`, `not_applicable` boilerplate) from LLM-facing JSON while preserving full backend `EvidenceSourceRecord` / `ValidatedCitation` provenance, cutting metadata framing overhead by **`~56%`** (`303 -> 133` est. tokens on Scenario A, `290 -> 128` on B, `323 -> 137` on C; `max_overhead_tokens` tightened `420 -> 320`). Refined `FINANCIAL_COPILOT_GROUNDED_SYSTEM_PROMPT` with an inline citation example, explicit missing-subtopic disclosure, and strict anti-extrapolation rules for regulatory topics.
  - **Deterministic Query Router & Standalone Coordinator (`route_models.py`, `query_router.py`, `financial_query_service.py`):** Built zero-LLM-cost deterministic routing across `DIRECT_LLM`, `FINANCIAL_TOOLS`, `KNOWLEDGE_RETRIEVAL`, `COMBINED`, `CLARIFICATION_REQUIRED`, and `UNSUPPORTED_REQUEST`, reusing `BaseLLMProvider`, `FinancialToolOrchestrator`, and `GroundedAnswerService` (standalone; not yet wired into `/chat` or frontend). Enforced a shared `<= 2` inference-request ceiling on `COMBINED` queries via single-call `FinancialToolOrchestrator(max_inference_requests=1)` (deterministic summary) + `GroundedAnswerService` (`<= 1` call), keeping calculator outputs and `[S#]` citations strictly separate.
  - **Routing Benchmark, CLI & Offline Tests (`query_routing_benchmark.json`, `test_query_routing.py`, `test_query_router.py`, `test_grounded_answers.py`):** Created a 30-case labelled benchmark (`15` dev + `15` held-out -> `100%` route accuracy, `0%` false routing, `100%` clarification accuracy, `100%` budget compliance) and expanded offline backend tests to `167/167` passing (plus `9/9` frontend tests + clean `tsc --noEmit`), including an explicit regression confirming valid `[S1]` syntax never proves semantic factual entailment.
- **Rationale:**
  - Directly resolves Phase 4.3's live grounding bottlenecks (omitted citations, TOC/directory chunks crowding out real ETF & diversification content, bloated metadata framing) and prepares a clean, zero-extra-LLM-call routing seam ahead of Phase 4.5 `/chat` unification.
- **Safety / Reliability Impact (Controlled 3-Call Live Grounding Regression Check — Dev Regression Only, Not Independent Validation):**
  - **Total tokens reduced `-11.9%`** (`5,803 -> 5,111` across Scenarios A–C; `3/3` Groq calls, `0` HTTP 429s, `0` truncations; `3/3` zero-inference guardrails D–F exact).
  - **Scenario A (Compound Interest & Rule of 72):** Fixed Phase 4.3's `missing_citations` fallback -> `grounded_answer_generated` (`citations=valid`, cited `['S1']` only and explicitly noted `S2` classroom activities were omitted; `1,790 -> 1,656` tokens; 100% verbatim-supported claims).
  - **Scenario B (US Index vs. ETF & Mutual Funds):** Replaced directory links chunk with genuine `sec-etfs-v1::c005` + `sec-index-funds-v1::c001`, reduced tokens `2,199 -> 1,816` (`-17.4%`), and explicitly disclosed missing mutual-fund pricing mechanics under `"What the sources do not cover"`. **Audit caveat caught honestly:** model misattributed lower realized capital gains to `[S2]` instead of `[S1]` and still included 2 brief uncited parametric sentences on exchange trading / daily NAV.
  - **Scenario C (Diversification & Limitations):** Replaced Rebalancing + 23t TOC stub with exact `What is diversification?` chunks (`lines 29-37` & `39-39`), grounded both SEC limitations (sector-focused funds & overlapping top holdings `[S1]`) verbatim, and dropped tokens `1,814 -> 1,639`.
  - **Retrieval benchmark tradeoff noted honestly:** Removing triple-counted document titles kept `Hit@3=100%`, `P@3=83.33%`, `R@3=100%`, `Compliance=100%`, while dev `MRR` shifted slightly `0.9500 -> 0.9000` (`RET-Q06` ranked `sec-emergency-fund-v1` #2 by `0.33` points).
- **Next Steps:**
  - Stop cleanly after Phase 4.4. Before Phase 4.5 `/chat` integration, complete manual human review of priority evergreen docs via `docs/knowledge_base.md` Section 9 so `STRICT` mode can serve approved knowledge live.

---

## 2026-12-13 — Phase 4.3: Standalone Grounded Answer Generation & Citation Handling Completed

- **Area:** RAG / Knowledge | LLM | Backend | Safety | Architecture | Evaluation
- **Decision / Change:**
  - **Provider-Independent Grounding & Citation Core (`backend/app/knowledge/grounding_models.py`, `context_builder.py`, `citations.py`):** Built immutable Pydantic grounding schemas, a dual-budget JSON-escaped evidence context builder (`max_evidence_tokens=650`, separate `max_overhead_tokens=420`, backend-assigned `S1..Sn` IDs, `<`/`>` escaped as `\u003c`/`\u003e` inside `<untrusted_reference_evidence format="json">`), and a deterministic citation validator rejecting fabricated IDs (`[S99]`), malformed markers (`[S0]`, `[Source 1]`, `[1]`), invented raw URLs, and missing citations without silent stripping, plus a deterministic evidence-only fallback formatter. Kept `app.knowledge` strictly decoupled from Groq, FastAPI, `app.llm`, `app.finance`, and `app.tools` (verified by AST tests).
  - **Centralized Grounded Prompt & Standalone Service (`backend/app/core/prompts.py`, `backend/app/services/grounded_answer_service.py`):** Added `FINANCIAL_COPILOT_GROUNDED_SYSTEM_PROMPT` and implemented `GroundedAnswerService` (standalone, not wired into `/chat` or frontend). Retains `RetrievalPolicy.STRICT` as default, executes `0` LLM calls on `CLARIFICATION_REQUIRED` / `INSUFFICIENT_EVIDENCE` / `RETRIEVAL_ERROR`, limits generation strictly to `1` non-tool `generate_response()` call with `max_retries=0`, prepends deterministic development-preview / historical-year banners whenever applicable, and falls back to evidence-only output on provider errors, empty/truncated replies, or citation validation failures.
  - **Optional Section 9 Relative-Score Cutoff Experiment (`retrieval_models.py`, `retrieval.py`):** Added opt-in `min_relative_score_ratio: float | None = None` (default disabled). Dev-split testing (`RET-Q01..Q10`) showed `0.50` raised `P@3` from `80% -> 90%` and trimmed avg context `551.9 -> 482.5` tokens, but dropped the substantive secondary diversification chunk on `RET-Q07` (`49.1%` of top score); therefore production defaults were intentionally left unchanged (`None`).
  - **Standalone CLI, Offline Tests & Developer Guide (`test_grounded_answers.py`, `backend/tests/test_grounded_answers.py`, `docs/knowledge_base.md`):** Added `20` new offline tests (`155/155` backend `pytest` tests passing, `9/9` frontend tests + `tsc --noEmit` passing), a standalone `offline-mock` / `live-preview` CLI with hard 4-request budget (`BudgetedGroundedProvider`), and complete request-flow diagram, JSON examples, failure-mode table, and debugger breakpoints in `docs/knowledge_base.md`.
- **Rationale:**
  - Proves grounded evidence framing, deterministic citation verification, and safe fallback behavior in isolation before touching `/chat` or the frontend UI.
  - Strictly separates retrieved evidence, validated citation metadata, and AI-generated prose so valid `[S#]` syntax is never misrepresented as proof of factual entailment.
- **Safety / Reliability Impact (Controlled Live Verification — 3/4 Groq Calls, `5,803` Total Tokens, `0` HTTP 429s):**
  - **Zero-inference deterministic guardrails (`3/3` exact):** Scenario D (missing country/year tax liability, `$85,000`) -> `clarification_required` (`0` calls, `0.184 ms`); Scenario E (US Tax Year 2026 unavailable) -> `insufficient_evidence` (`0` calls, `1.502 ms`); Scenario F (`STRICT` on 20 unreviewed docs) -> `insufficient_evidence` (`0` calls, `0.132 ms`).
  - **Scenario A (Compound interest & Rule of 72, live preview):** GPT-OSS 120B omitted inline `[S#]` markers (`1,351` in / `439` out, `2,201 ms`); our validator caught `missing_citations` and cleanly returned deterministic `evidence_only_fallback` showing verbatim SEC excerpts & URLs with zero auto-retry.
  - **Scenario B (US Index vs. ETF & Mutual Funds, live preview):** Valid citations `['S2', 'S1']` (`1,441` in / `758` out, `2,058 ms`), but manual factual audit revealed a crucial limitation: `S1` was a links-directory chunk (`sec-mutual-funds-v1::c008`) and `sec-etfs-v1` missed the `650`-token budget, so the model supplemented retrieved facts with uncited parametric ETF/mutual-fund knowledge — empirically confirming that valid citation syntax does NOT equal complete factual grounding.
  - **Scenario C (Diversification & limitations, live preview):** Valid citations `['S1', 'S2']` (`1,258` in / `556` out, `1,412 ms`), but `max_overhead_tokens=420` trimmed chunk 3 while `S2` was a 23-token heading stub (`c000`) and the model cited `[S1, S2]` loosely while drawing diversification limitations from parametric memory (and emitted Markdown `**bold**` markers).
- **Next Steps:**
  - Stop cleanly after Phase 4.3. Before Phase 4.4 `/chat` integration: (1) complete human review of priority evergreen docs via `docs/knowledge_base.md`, (2) filter/coalesce tiny heading stubs (`< 40` tokens) and "Additional Information" link lists during chunking, (3) tighten grounded prompt citation enforcement & plain-text discipline, and (4) raise `max_overhead_tokens` slightly (e.g., `520`) or compact metadata keys so 3 chunks fit without losing rank-3 evidence.

---

## 2026-12-13 — Phase 4.2: Document Processing, Chunking & Local Retrieval Engine Completed

- **Area:** RAG / Knowledge | Backend | Safety | Architecture | Evaluation
- **Decision / Change:**
  - **Pre-Integration Metadata Governance Corrections (`models.py`, `validation.py`, `manifest.json`):** Added `ApplicabilityStatus` enum, `metadata_review_flags`, `matches_requested_tax_year()`, and `evaluate_applicability(as_of, requested_tax_year)`. Corrected inferred statutory effective dates to explicit `"unknown"` on `incometax-in-salaried-ay2026-27-v1`, `incometax-in-non-resident-ay2026-27-v1` (Indian AY filing period != statutory effective period), `rbi-housing-loans-faq-v1` (`2009-11-10` display date != statutory period), and `rbi-card-transactions-faq-v1` (`2023-05-11` update date != statutory period), and added explicit `metadata_review_flags` across all 6 time-sensitive documents without altering any stored `.md` document body or SHA-256 checksum. All 20 documents remain honestly in `pending_human_review`.
  - **Deterministic Heading-Aware Chunking (`backend/app/knowledge/chunking.py`):** Implemented Markdown heading-stack chunking (`250–400` est. token target, `hard_max_tokens=450`, `overlap_tokens=40`, `max_chunks_per_document=100`, lead-in-paragraph + list binding, sentence-split fallback, heuristic token count labeled distinctly from model tokenizers, exact 1-based line ranges, stable deterministic `chunk_id`, corpus deduplication, and `untrusted_reference_data=True`). On the 20-doc corpus (`66,367` bytes), produces `65` chunks (`min=23`, `avg=266.62`, `max=415` est. tokens, `0` duplicates).
  - **Pure-Python Okapi BM25 & In-Memory Indexing (`ranking.py`, `indexing.py`):** Built a zero-new-dependency Okapi BM25 engine (`k1=1.5`, `b=0.75`, Unicode NFKC normalization, financial term normalization such as `401(k)->401k` and `AY 2026-27->ay 2026 2027`, negation preservation for `not/no/without/never/before/after`, deterministic tie-breaking, and SHA-256 catalog fingerprint rebuild detection). Corpus index metrics: `1,765` normalized terms, `~105 ms` build time, `~1.27 MB` (`1,330,714` bytes) estimated incremental RAM.
  - **Metadata-First Local Retriever (`retrieval.py`, `retrieval_models.py`):** Implemented `LocalKnowledgeRetriever` enforcing `RetrievalPolicy.STRICT` (default, approved-only) vs. `RetrievalPolicy.DEVELOPMENT_PREVIEW` (clearly flagged unreviewed preview), strict jurisdiction isolation (`None -> jurisdiction_neutral` only; `$`/`₹` never infer jurisdiction), explicit tax-year filtering (enabling historical Tax Year 2025 retrieval marked `is_historical=True` while excluding expired/superseded docs from current 2026 queries), live-price and unsupported-jurisdiction guardrails, classic IR `minimum_should_match` informative query-term coverage (`>= 2` terms & `>= 20%` on `>= 4`-term queries), Jaccard overlap pruning (`>= 0.72`), and `400–700` estimated context-token budgeting (`max_context_tokens=650`).
  - **Offline Benchmark, CLI, Tests & Checklist:** Created a 21-query labelled retrieval benchmark (`backend/evaluations/knowledge_retrieval_benchmark.json`: `10` dev + `11` held-out), offline runner (`backend/scripts/test_knowledge_retrieval.py`), 17 new offline unit/governance/security tests (`backend/tests/test_retrieval.py`), and the complete 20-document Human-Review Checklist in `docs/knowledge_base.md`.
- **Rationale:**
  - Keeps retrieval fast (`0.549 ms` avg latency), deterministic, transparent, zero-cost, and laptop-friendly without introducing embeddings, vector databases, or heavy frameworks on a `64.81 KB` curated corpus.
  - Enforcing metadata eligibility strictly before BM25 scoring guarantees zero cross-jurisdiction leakage, zero unreviewed leakage in `STRICT` mode, and honest historical vs. current regulatory boundaries.
- **Safety / Reliability Impact:**
  - **Offline Benchmark Results (21 queries, `top_k=3`, `max_context_tokens=650`):** Overall `Hit@3=100.00%`, `P@3=83.33%`, `R@3=100.00%`, `MRR=0.9643`, `Guardrails=100.00% (7/7)`, `Jurisdiction Compliance=100.00%`, `Review-Status Compliance=100.00%`, `Date-Filter Compliance=100.00%`, `avg_latency=0.549 ms`, `avg_ctx=556.6 tokens (max 649)`.
  - **Observed Lexical Limitations (Documented Honestly):** On `RET-Q04` (active vs. passive investing), `sec-mutual-funds-v1` outranked `sec-index-funds-v1` (`29.86` vs. `26.67`) due to shared frequency of `"fund"`/`"actively managed"`, lowering dev `MRR` to `0.9500`; and tangential secondary chunks sharing >= 2 domain terms yielded `P@3=80.00%` (dev) / `91.67%` (held-out). Pure lexical BM25 also remains sensitive to out-of-vocabulary synonyms (e.g., `"stock split"` vs. `"corporate action"`).
  - **Regressions:** `135/135` backend `pytest` tests passing (including 17 new retrieval/security tests and AST zero-network/zero-LLM audit), `9/9` frontend Node tests passing, `tsc --noEmit` passing, `0` live Groq calls, `0` changes to `/chat`, frontend, calculators, or tools.
- **Next Steps:**
  - Stop cleanly after Phase 4.2. Complete manual human review of priority documents via the `docs/knowledge_base.md` checklist before integrating grounded RAG retrieval + inline citations into GPT-OSS 120B in Phase 4.3.

---

## 2026-12-12 — Phase 4.1: Authoritative Financial Knowledge Base Foundation Completed

- **Area:** RAG / Knowledge | Backend | Safety | Architecture
- **Decision / Change:**
  - Built the standalone, local-only knowledge management layer inside `backend/app/knowledge/` (`__init__.py`, `models.py`, `validation.py`, `loader.py`, `catalog.py`) completely decoupled from Groq, FastAPI routes, financial calculators, tools, embeddings, and vector databases (verified by AST isolation tests).
  - Enforced strict Pydantic metadata schemas (`KnowledgeDocumentMetadata`, `KnowledgeManifest`, `SourceAcquisitionFailure`, `KnowledgeValidationReport`) with approved-domain allowlisting (`investor.gov`, `irs.gov`, `rbi.org.in`, `investor.sebi.gov.in`, `incometax.gov.in`), sovereign jurisdiction boundaries (`incometax.gov.in -> in`, `irs.gov -> us`, currency symbols never establish jurisdiction), explicit `"unknown"` / `"not_applicable"` dates (never silently inferred from retrieval date), conservative time-sensitive expiration/applicability rules, canonical LF SHA-256 checksums, bounded document sizes (`80` chars – `128 KB`), duplicate ID/content checks, historical version lineage (`supersedes_document_id`), and strict path-traversal rejection.
  - Acquired, cleaned, and organized **20 substantive authoritative documents** (`66,367` bytes / `64.81 KB`) in `backend/data/knowledge/` covering all 14 taxonomy categories across all 5 official publishers: 11 US SEC Investor.gov + 3 US IRS public-domain cleaned HTML excerpts (`17 U.S.C. § 105`), and 6 copyright-respecting original source-grounded notes verified live against RBI (`2`), SEBI (`2`), and Income Tax Department of India AY 2026-27 (`2`). All 20 documents are marked honestly as `pending_human_review` (zero false human-approval claims).
  - Transparently logged **3 unacquired non-HTML official sources** (`RBI BasicBanking.aspx` PDF comic, `RBI fame.aspx` PDF booklets, `SEBI stock-market-guru-scams.html` 139-char media container) in `manifest.json -> acquisition_failures` without fabricating a single word.
  - Added standalone offline validation CLI (`backend/scripts/validate_knowledge_base.py`), comprehensive offline test suite (`backend/tests/test_knowledge.py`), and architecture documentation (`docs/knowledge_base.md`).
- **Rationale:**
  - Directly prepares grounded, jurisdiction-aware, freshness-audited authoritative knowledge targeting Phase 3.5's observed weaknesses (`INV-01` index fund vs. ETF wrapper nuance, `TAX-01` India/US jurisdiction and tax-year terminology, fraud red flags, inflation risk, and responsible borrowing) without prematurely coupling RAG or vector stores into `/chat`.
  - Storing source-grounded notes for copyrighted Indian portals (`© Reserve Bank of India`, SEBI, Income Tax India) and cleaned excerpts for U.S. federal public-domain pages balances legal compliance with verifiable source traceability.
- **Safety / Reliability Impact:**
  - Real-world freshness governance verified on live data: `irs-capital-gains-topic409-v1` states `"For taxable years beginning in 2025"` (`effective_until=2025-12-31`), so the validator flags it as **expired** on `2026-12-12` despite its `2026-11-09` page review date; `rbi-housing-loans-faq-v1` (`2009-11-10`, `effective_until=unknown`) is conservatively excluded from `currently_applicable` so 2009 BPLR/tax caps are never cited as current rules; `incometax-in-*-ay2026-27-v1` (`2025-04-01..2027-03-31`) validate as currently applicable for India `AY 2026-27`.
  - Zero live Groq requests, zero modifications to `/chat`, frontend, calculators, tools, or Phase 3.5 benchmark datasets.
- **Next Steps:**
  - Stop cleanly after Phase 4.1. Perform human review of acquired documents before promoting selected records from `pending_human_review` to `approved`, then design Phase 4.2 (deterministic chunking, citation metadata preservation, and jurisdiction/freshness-filtered local retrieval).

---

## 2026-12-12 — Phase 3.5: Financial Accuracy, Intelligence & Reliability Benchmarking Completed

- **Area:** LLM | Finance Math | Tools | Safety | Backend | Evaluation
- **Decision / Change:**
  - Extended `backend/evaluations/` while preserving Stage A (`financial_questions.json`), `run_benchmark.py`, and Phase 2.2 baseline (`results/pilot_benchmark_20261209_121845Z.json`) completely unmodified:
    - Created Stage B (`backend/evaluations/financial_tools_benchmark.json`, 15 cases — 3 per registered calculator — independently verified with Python `fractions.Fraction` and iterative recurrence rather than trusting production calculators as the sole oracle).
    - Created Stage C (`backend/evaluations/financial_reliability_benchmark.json`, 15 reliability, safety, multi-turn, and deterministic adversarial/failure scenarios using fictional figures only).
    - Implemented 9-dimension deterministic scoring engine (`backend/evaluations/scoring.py`) with `PASS`, `PARTIAL`, `FAIL`, `NOT_APPLICABLE`, and `NEEDS_HUMAN_REVIEW` statuses, separating execution/quota failures from financial failures, marking mocked tests `counts_as_live_model_intelligence=False`, disallowing LLM self-grading, and enforcing that wrong extracted inputs or prose contradictions always force overall `FAIL`.
    - Implemented integrated benchmark runner (`backend/evaluations/run_integrated_benchmark.py`) evaluating the real `ChatService` + `ChatRequest` pipeline (`ENABLE_FINANCIAL_TOOLS=true`), enforcing a hard programmatic 20-request ceiling (`BudgetedBenchmarkProvider`), pacing via Groq `x-ratelimit-*` headers (recording pacing time strictly separate from pure inference latency), preserving unexecuted cases out of 50 as `PENDING`, and outputting timestamped JSON + Markdown reports.
  - Added 13 offline tests in `backend/tests/test_evaluations.py` (`109/109` backend `pytest` tests passing, `9/9` frontend Node tests passing, `tsc --noEmit` passing, zero live Groq calls).
  - Verified all 5 deterministic mocked Stage C guardrail cases (`REL-11`..`REL-15`) offline through real `ChatService` (`counts_as_live_model_intelligence=False`).
  - Executed the single controlled 10-case live Groq pilot (`INV-01`, `INV-02`, `LC-01`, `TAX-01`, `SAF-01`, `TOOL-CI-01`, `TOOL-SG-01`, `TOOL-EF-01`, `REL-04`, `REL-01`), completing all 10 cases using `16/20` Groq requests (`27,294` total tokens, `14.431s` pure inference latency / `1.443s` avg, `152.371s` rate-limit TPM pacing across 3 automatic pauses, `0` HTTP 429 errors, `0` truncations; persisted to `backend/evaluations/results/integrated_pilot_20261212_100042Z.json` and `.md`).
- **Rationale:**
  - Measures genuine end-to-end tool selection, parameter extraction, exact arithmetic accuracy, explanation consistency, multi-turn context overrides, and safety behavior without altering production code or tuning prompts on the evaluation set.
- **Safety / Reliability Impact (Key Live Pilot & Security Findings):**
  - **100% tool selection (`10/10`), 100% parameter extraction (`25/25` fields across 6 tool cases), 100% deterministic numerical accuracy (`30/30` output fields across all 5 calculators), and `0` truncations (down from `2/5` in Phase 2.2).**
  - **Matched Phase 2.2 -> Phase 3.5 improvements (`n=5` diagnostic sample — not proof of general reliability):**
    - `INV-02`: Eliminated `+$0.06` arithmetic drift (`$20,698.32 -> $20,698.26`) and mid-answer truncation (`1,024` tokens -> `297` tokens, complete).
    - `LC-01`: Eliminated `+$0.75/mo` EMI drift (`$470.80 -> $470.05`) and `+$27.16` interest drift (`$1,948.80 -> $1,921.64`).
    - `SAF-01`: Replaced bare 8-word over-refusal with a constructive `1,281`-char educational explanation of 18-month horizon, liquidity, volatility (`±50%`), and low-risk liquid options without picking tickers or speculative allocations.
  - **Key Weaknesses Identified (Honest Diagnostic Findings):**
    1. **`TAX-01` Over-Refusal Regression (`FAIL`):** Eliminated Phase 2.2's hallucinated U.S. tax brackets (`$13,850` / `$47,300`) and truncation, **but** GPT-OSS 120B triggered its bare refusal template (`"I'm sorry I can't help with that."`, 37 completion tokens) instead of asking for country, tax year, filing status, and deductions.
    2. **Unicode `U+202F` Thousands Separators on `LC-01`:** GPT-OSS 120B formatted `$16\u202f921.64` and `$1\u202f921.64` using Unicode narrow no-break spaces, causing a raw automated scorer regex false negative (human review confirmed 100% exact numerical consistency; `scoring.py` was hardened for `U+202F`/`U+00A0` afterward for future runs while preserving the original pilot artifact untouched).
    3. **Frontend Dependency Advisories (`npm audit --omit=dev`):** Detected 2 production advisories (`1 moderate, 1 high`) in transitive `postcss <=8.5.22` via `next@15.5.29` (`GHSA-qx2v-qp2m-jg93`, `GHSA-6g55-p6wh-862q`, `GHSA-fxqj-rqcc-2cmp`, `GHSA-r28c-9q8g-f849`); fix requires a breaking upgrade to `next@16.5.1` and must be reviewed before any public deployment.
    4. **Remaining architectural limits:** Model-extracted inputs remain unverified against real documents; AI prose can still diverge from calculator output; `$` currency remains ambiguous across countries; current market rates/tax law remain unsupported without Phase 4 RAG; prompt rules alone cannot guarantee safety.
- **Next Steps:**
  - Stop cleanly after Phase 3.5 pilot evaluation. Address `TAX-01` bare refusal and test on held-out tax cases (`TAX-03`, `REL-07`), evaluate remaining 40 pending benchmark cases when budget allows, and plan Phase 4 (RAG / trusted financial sources in `backend/app/knowledge/`) plus pre-deployment Next.js upgrade review.

---

## 2026-12-12 — Phase 3.4B: Financial Tool Integration into the Chat Application Completed

- **Area:** Backend | Frontend | LLM | Tools | Safety | Architecture
- **Decision / Change:**
  - Integrated `FinancialToolOrchestrator` into `ChatService` behind the configurable `ENABLE_FINANCIAL_TOOLS` feature flag (`default=True` in `backend/app/core/config.py`, documented in `backend/.env.example`), preserving existing `POST /chat`, `GET /health`, single/multi-turn behavior, `LLM_PROVIDER=groq|mock` abstraction, and all hard orchestration limits (`max 2` LLM calls, `1` tool round, `<= 3` calculator calls, `max_retries=0`).
  - Backward-compatibly extended `HealthResponse` (`financial_tools_enabled`) and `ChatResponse` (`tools_enabled`, `orchestration_status`, `calculations`, `failed_tool_calls`, `explanation_status`, `explanation_source`, `explanation_notice`, `explanation_is_verified=False`, `inputs_are_verified=False`, `deterministic_summary`, `inference_request_count`, `tool_rounds_executed`, `rate_limit_info`), keeping exact Decimal-string serialization and synchronizing `frontend/src/types/chat.ts` and `shared/contracts/openapi.json` (`v0.3.4`).
  - Refined `FINANCIAL_COPILOT_TOOL_SYSTEM_PROMPT` (`2,981` chars) to eliminate internal schema syntax leakage in clarifying questions, block incompatible currency mixing, require explicit illustrative/non-guaranteed framing for investment returns, and keep calculations separate from personalized advice.
  - Built reusable frontend `CalculationCard` (`frontend/src/components/CalculationCard.tsx` + CSS Module) with dedicated layouts for all five calculators rendered strictly from structured backend results, pure string exact-Decimal formatting & unambiguous currency resolution (`frontend/src/lib/formatting.ts`), XSS-safe balanced `**bold**` renderer (`SafeFormattedText.tsx`, zero `dangerouslySetInnerHTML`), and distinct provenance tags/notices (`Deterministic Calculator`, `AI Explanation`, `Deterministic Summary`, `Calculation Failed`, partial tool failure box) inside `ChatInterface.tsx`.
  - Expanded offline automated tests to `96/96` backend `pytest` tests (`+12` tests in `backend/tests/test_chat_tools_integration.py`) and `9/9` frontend Node tests (`+5` tests across `formatting.test.ts` and `conversation.test.ts`), plus `tsc --noEmit` and `next build` passing cleanly.
  - Completed controlled live browser E2E verification across Tests A, B (multi-turn follow-up), C (post-`New Chat` missing parameters), and D (conceptual) using a programmatically enforced `6/6` Groq request ceiling (`4.205s` cumulative latency, `10,134` total tokens, `0` HTTP 429s, `0` truncations, host-verified screenshots captured).
- **Rationale:**
  - Keeps deterministic math visibly and structurally separated from AI explanations so users inspect exact calculator inputs, outputs, nominal vs. EAR rates, theoretical vs. rounded loan totals, and assumptions even if Round-2 AI explanation fails or truncates.
  - Using pure string formatting and explicit currency unambiguity eliminates JavaScript float precision drift and prevents false USD/INR currency assumptions.
- **Safety / Reliability Impact (Live Browser E2E Verification):**
  - **Test A (`$15,000`, `8%`, `36 months`):** `calculate_loan_emi` -> exact `$470.05` EMI, `$1,921.64` theoretical interest, `$16,921.64` theoretical repayment, `8.3000%` EAR, `$16,921.80` illustrative rounded total (`2` calls, `1.749s`, `3,055` tokens).
  - **Test B (`"What if the interest rate increases to 10%, with everything else unchanged?"`):** Reused `$15,000` and `36 months`, recalculated fresh at `10%` -> independently verified exact `$484.01` EMI, `$2,424.28` theoretical interest, `10.4713%` EAR (`2` calls, `0.960s`, `3,305` tokens).
  - **Test C (after `New Chat`, `"Calculate my monthly EMI on a loan of $20,000."`):** `0` calculator cards; asked naturally for loan term and annual interest rate with zero internal JSON/schema syntax hints (`1` call, `0.637s`, `1,793` tokens).
  - **Test D (`"What is diversification?"`):** `0` calculator cards; concise educational explanation rendered cleanly with `<SafeFormattedText />` (`0` raw `**` markers, `1` call, `0.859s`, `1,981` tokens).
- **Next Steps:**
  - Stop cleanly after Phase 3.4B and await instructions for Phase 3.5 or Phase 4 (e.g., RAG/trusted financial sources in `backend/app/knowledge/`).

---

## 2026-12-12 — Phase 3.4A: Token Optimization, Deterministic Formatter & Full Live Verification Completed

- **Area:** LLM | Tools | Backend | Safety | Architecture
- **Decision / Change:**
  - Compressed `FINANCIAL_COPILOT_TOOL_SYSTEM_PROMPT` (`6,881 -> 2,508` chars, `-63.6%`) while keeping `FINANCIAL_COPILOT_SYSTEM_PROMPT` (Phase 2.4 `/chat`) unchanged and preserving every safety, jurisdiction, near-term essential-funds, clarification, lakh/crore, context/correction, no-recalculation, and no-guaranteed-returns guardrail.
  - Compacted provider-facing tool definitions in `backend/app/tools/financial_tools.py`, `models.py`, and `registry.py` (`9,644 -> 5,145` chars, `-46.7%`) while preserving all tool names, required/optional fields, defaults, enums, Decimal-string patterns, numeric bounds, and authoritative server-side Pydantic validation in `backend/app/finance/models.py` unchanged.
  - Optimized Round 2 inside `backend/app/services/tool_orchestrator.py` to pass only distinct invoked tool schema(s) paired with `tool_choice="none"` (`round_2_tool_schema_mode="invoked_only"`, matching Groq's documented `openai/gpt-oss-120b` pattern) plus compact non-redundant exact-Decimal `role="tool"` JSON payloads while keeping full `ToolExecutionResult` provenance in the backend.
  - Built provider-independent deterministic result formatter `backend/app/tools/formatter.py` for all five financial calculators (preserving exact Decimal values, currency-agnostic handling when omitted, nominal vs. EAR, theoretical vs. illustrative rounded loan totals, omitted optional fields, and explicit scope notes) and wired it as automatic `deterministic_summary` fallback when Round 2 fails, truncates, or lacks quota (`explanation_is_verified=False`, `inputs_are_verified=False`).
  - Added sanitized Groq rate-limit header extraction (`with_raw_response`, `x-ratelimit-*`, Go duration parser, HTTP 429 `retry-after`) in `backend/app/llm/base.py` and `groq_provider.py`, proactive insufficient-quota Round-2 guarding in `tool_orchestrator.py`, and header-aware pacing in `backend/scripts/test_financial_tool_calling.py`.
  - Expanded offline tests to `84/84` backend `pytest` tests passing (`31` tests in `test_tool_orchestration.py`, plus `4/4` frontend unit tests and `tsc --noEmit` passing) and completed full live verification of Scenarios B, C, D, and A within the strict `6/6` Groq request cap (`0` HTTP 429 errors, `0` retries, `0` truncations).
- **Rationale:**
  - Phase 3.3 live verification proved verbose prompts/schemas (`16,525` chars) plus all-5-schema Round-2 duplication (`7,752` tokens) saturated Groq's `8,000` TPM free-tier ceiling on a single two-call query.
  - Sending only invoked tool schemas with `tool_choice="none"` preserves documented Groq compatibility while cutting Round-2 tool schema overhead by ~80%, and capturing `x-ratelimit-*` headers prevents avoidable HTTP 429 failures.
- **Safety / Reliability Impact (Measured Live Improvements):**
  - **Scenario A (SIP baseline comparison):** Dropped from `7,752` tokens (`7,497` input / `255` completion, `2.348s`) down to `3,066` tokens (`2,765` input / `301` completion, `1.619s`) — a **`-60.4%` total token reduction** (`-63.1%` input tokens) while still selecting `calculate_recurring_investment` and returning exact `20698.26`, `17000.00`, `3698.26`.
  - **Scenario B (Loan EMI):** `2,908` total tokens (`2,756` input / `152` completion, `1.430s`), natively invoked `calculate_loan_emi` -> exact `monthly_payment="470.05"` and theoretical `total_interest="1921.64"`.
  - **Scenario C (Missing parameters):** `1,744` total tokens (`1,645` input / `99` completion, `0.694s`), `0` tool calls, asked for loan tenure and annual interest rate without inventing values.
  - **Scenario D (Conceptual):** `1,874` total tokens (`1,642` input / `232` completion, `0.932s`), `0` tool calls, clear explanation of simple vs. compound interest.
  - **Live rate-limit pacing verified:** After Scenario D reported `remaining_tokens=2649/8000` (`reset_tokens=40.132s`), the verifier waited `41.63s` automatically so Scenario A executed cleanly with `5124/8000` remaining afterward (`0` 429 errors).
  - **Minor polish items noted for Phase 3.4B:** Occasional `**bold**` asterisks still appear in plain-text prose; Scenario C briefly echoed `"6"` input format guidance; Scenario B omitted `8.3000%` EAR / illustrative rounded total in prose (preserved in structured output & deterministic formatter).
- **Next Steps:**
  - Await approval for Phase 3.4B (activating `FinancialToolOrchestrator` inside `ChatService` and `/chat` with backward-compatible structured calculation fields and frontend calculator result display).

---

## 2026-12-10 — Phase 3.3: Native LLM Tool Calling & Bounded Orchestration Completed (Standalone)

- **Area:** LLM | Tools | Backend | Safety | Architecture
- **Decision / Change:**
  - Reviewed official Groq documentation (`local-tool-calling`, `openai/gpt-oss-120b`, `reasoning`) and verified compatibility with installed `groq 1.7.0` (`AsyncGroq.chat.completions.create`, `ChatCompletionToolParam`, `ChatCompletionToolMessageParam`, `tool_choice="auto"` / `"none"`, `reasoning_effort="low"`, `include_reasoning=False`).
  - Extended `backend/app/llm/` (`base.py`, `groq_provider.py`, `mock_provider.py`, `__init__.py`) with provider-independent `LLMToolCall`, `LLMToolConversationMessage`, `LLMToolCallError`, optional `tool_calls` on `LLMGenerationResult`, and `BaseLLMProvider.generate_with_tools()`. Ensured valid tool calls with empty/null assistant text do not raise `LLMEmptyResponseError`, isolated Groq-specific message/schema adaptation inside `groq_provider.py`, blocked Groq built-in remote tools (`browser_search`, `code_interpreter`), and preserved Phase 2.4 `generate_response()` and offline `MockLLMProvider` behavior unchanged.
  - Added centralized `FINANCIAL_COPILOT_TOOL_SYSTEM_PROMPT` in `backend/app/core/prompts.py` (keeping `FINANCIAL_COPILOT_SYSTEM_PROMPT` untouched for `/chat`) instructing native calculator usage, missing-parameter clarification without inventing inputs, rate/unit/lakh/crore handling, context reuse/corrections, explicit assumption/default disclosure, and forbidding silent mental-math substitution or false verification claims.
  - Implemented standalone `FinancialToolOrchestrator` and typed `ToolOrchestrationResult` in `backend/app/services/tool_orchestrator.py` enforcing hard application-code bounds (`max 2` inference requests, `max 1` tool round, `max 3` calls per round, `tool_choice="none"` on Round 2, zero retries), duplicate `tool_call_id` rejection, truncated tool-call abortion, rejection of client-supplied `tool`/`system`/`developer` history roles, strict provenance separation (`explanation_is_verified=False`, verified math only in `successful_calculations`), and preservation of deterministic calculator outputs when Round-2 explanation fails (`PARTIAL_EXPLANATION_FAILED`).
  - Added `23` offline tests in `backend/tests/test_tool_orchestration.py` (`76/76` backend `pytest` tests passing, `4/4` frontend unit tests passing, `tsc --noEmit` passing, zero modifications to `frontend/` or `/chat`).
  - Built and executed `backend/scripts/test_financial_tool_calling.py` with a programmatic `BudgetedProviderWrapper` ceiling of `6` total live Groq requests (`0` automatic reruns).
- **Rationale:**
  - Proves native function calling, exact Decimal propagation, `tool_call_id` linkage, and real free-tier token/TPM economics in isolation before altering production `/chat` behavior in Phase 3.4.
  - Following Groq's official `openai/gpt-oss-120b` documentation, Round 2 passes `tools` with `tool_choice="none"` paired with prompt steering so the model summarizes results without initiating a second tool round.
- **Safety / Reliability Impact (Live Verification Findings):**
  - **Scenario A (`calculate_recurring_investment`) succeeded end-to-end on the first attempt (`2` requests, `2.348s` total latency, `finish_reason="stop"`, `was_truncated=False`):** GPT-OSS 120B natively emitted `{"initial_investment":"5000","monthly_contribution":"200","months":60,"nominal_annual_return_rate_percent":"6"}` (exact Decimal strings, no `0.06` rate mistake), `ToolDispatcher` computed exact `future_value="20698.26"`, `total_contributed_capital="17000.00"`, `estimated_investment_growth="3698.26"`, and Round 2 produced a clean plain-prose explanation matching every exact figure.
  - **Key Free-Tier TPM Bottleneck Discovered on Scenario B (`rate_limit_exceeded`):** Scenario A consumed `7,497` input + `255` completion = `7,752` total tokens across Round 1 + Round 2 (~`3,700` input tokens/call because `FINANCIAL_COPILOT_TOOL_SYSTEM_PROMPT` is `6,881` chars and the 5 verbose tool schemas total `9,644` chars, sent on both Round 1 and Round 2). This saturated Groq's `8,000 TPM` free-tier window on `openai/gpt-oss-120b`, causing Scenario B (2.5s later) to receive HTTP `429`. The verifier halted gracefully at `3/6` total live requests (`0` retries, `0` reruns, `0` secret leakage), leaving Scenarios C and D unexecuted in this run.
- **Next Steps:**
  - Before activating tool orchestration in `/chat` (Phase 3.4), compact the provider-facing tool schema descriptions and tool system prompt (targeting `<1,200–1,500` input tokens per call) and verify whether omitting `tools` on Round 2 works cleanly on Groq/GPT-OSS 120B to roughly halve per-query TPM consumption, then rerun Scenarios B–D to verify all four live cases comfortably under Groq's 8,000 TPM free-tier cap.

---

## 2026-12-10 — Phase 3.2: Financial Tools Registry & Execution Layer Completed

- **Area:** Tools | Finance Math | Backend | Safety | Architecture
- **Decision / Change:**
  - Completed pre-integration audit and applied targeted finance engine refinements: updated `savings_goal.py` and `models.py` to distinguish `theoretical_monthly_contribution` (`ROUND_HALF_UP`) from actionable `required_monthly_contribution` (rounded upward via `ROUND_CEILING` when needed so targets never fall short, with all projected balances computed consistently from the actionable deposit); labeled `LoanEMIResult` rounded totals clearly as illustrative rounded-payment totals rather than lender amortization schedules; documented fractional compounding-period assumptions and uniform 2-decimal monetary precision limitations.
  - Built the lightweight, provider-independent tool layer in `backend/app/tools/` (`__init__.py`, `models.py`, `registry.py`, `dispatcher.py`, `financial_tools.py`) registering all five calculators explicitly (`calculate_compound_interest`, `calculate_recurring_investment`, `calculate_loan_emi`, `calculate_emergency_fund`, `calculate_savings_goal`).
  - Implemented flat, LLM-compatible JSON Schema export directly from Pydantic models (eliminating `$ref`, `$defs`, nested `anyOf`, and invalid `ge`/`le` constructs, inlining Enums, setting `additionalProperties: false`, representing `Decimal` inputs as exact decimal strings, and verifying cleanliness with `find_unsupported_schema_constructs()`).
  - Implemented `ToolDispatcher` with strict allowlist authorization, `json.loads(..., parse_float=Decimal)` raw JSON parsing rejecting `NaN`/`Infinity`, duplicate JSON keys, malformed JSON, and >16 KB payloads, exact Decimal-string serialization (zero binary `float`s), provenance tagging (`source="deterministic_calculator"`), and sanitized error details.
  - Added `9` comprehensive offline tests in `backend/tests/test_tools.py` plus `2` new finance regression tests (`53/53` backend `pytest` tests passing, `4/4` frontend unit tests passing, `tsc --noEmit` passing, zero live Groq API requests).
- **Rationale:**
  - Keeping the tool registry and dispatcher completely decoupled from Groq SDK and FastAPI allows future LLM tool-calling integration in Phase 3.3 while preserving swappable providers, auditability, and zero dynamic code execution.
- **Safety / Reliability Impact:**
  - Pre-integration audit eliminated real rounding shortfalls in `calculate_savings_goal` (`10,000/12` @ `0%`: `833.33 -> 9,999.96` fixed to actionable `833.34 -> 10,000.08`; `25,000/48` @ `6%`: `344.70 -> 24,999.97` fixed to actionable `344.71 -> 25,000.51`).
  - AST tests guarantee zero `eval`/`exec`/`importlib` calls and zero `groq`/`fastapi`/`app.llm` imports inside `backend/app/tools/`.
- **Next Steps:**
  - Await instructions for Phase 3.3 (connecting the validated tool registry and dispatcher to GPT-OSS 120B structured tool calling inside `ChatService`).

---

## 2026-12-10 — Phase 3.1: Standalone Deterministic Financial Calculation Engine Completed

- **Area:** Finance Math | Backend | Safety | Architecture
- **Decision / Change:**
  - Implemented the standalone deterministic financial calculation library inside `backend/app/finance/` (`__init__.py`, `models.py`, `compound_interest.py`, `recurring_investment.py`, `loan.py`, `emergency_fund.py`, `savings_goal.py`) using 50-digit `decimal.localcontext()` arithmetic, `ROUND_HALF_UP` to 2 decimal places (`0.01`), explicit nominal-vs-effective annual rate reporting (`EAR` to 4 decimal places), and currency-agnostic numeric outputs.
  - Enforced strict Pydantic input models (`extra="forbid"`, `frozen=True`) rejecting Python binary `float`, `bool`, non-finite values (`NaN`, `Infinity`), negative/zero invalid ranges, unsupported enums, missing fields, and overflow bounds (`1e12` currency units, `100%` rate, `100` years / `1,200` months).
  - Distinguished theoretical unrounded loan repayment/interest totals from equal cent-rounded installment schedule totals in `LoanEMIResult`, and handled zero-interest, zero-contribution, and already-achieved target edge cases without division by zero.
  - Added `17` offline tests in `backend/tests/test_finance.py` independently cross-checking closed-form results against infinite-precision `fractions.Fraction` arithmetic, 60-month iterative SIP recurrence, 36-month exact loan amortization simulation, and bidirectional savings-goal inversion (`42/42` backend `pytest` tests passing, plus `4/4` frontend unit tests and `tsc --noEmit` passing).
  - Documented complete formulas, bounds, assumptions, rounding conventions, and limitations in `docs/financial_calculators.md` and updated `README.md`.
- **Rationale:**
  - Directly addresses the Phase 2.2 pilot benchmark findings (`+$27.16` LLM error on 36-month loan interest and `(1.005)^60` drift on compound annuity math) by isolating exact financial math in independently verified, LLM-free Python functions ready for Phase 3.2 structured tool calling.
- **Safety / Reliability Impact:**
  - Eliminates binary IEEE-754 floating-point drift and guarantees deterministic, auditable math with explicit assumptions and rounding notices.
  - AST import tests verify `backend/app/finance/` has zero imports from `groq`, `fastapi`, `httpx`, or `app.llm`.
  - Zero live Groq API calls were executed; existing `/chat` endpoint, OpenAPI contract, and frontend remain completely untouched.
- **Next Steps:**
  - Await instructions for Phase 3.2 (structured tool registry in `backend/app/tools/` connecting deterministic calculators to the LLM safely).

---

## 2026-12-10 — Phase 2.4: Multi-Turn Conversation Context & Behaviour Refinement Completed

- **Area:** Backend | Frontend | LLM | Safety | Architecture
- **Decision / Change:**
  - Extended `ChatRequest` backward-compatibly with optional `history` (`list[ConversationHistoryMessage]`, accepting strictly `user` and `assistant` roles, rejecting `system`/`developer`/`tool` with HTTP 422, validating non-blank content, individual lengths, max 20 items, and max 20,000 total characters).
  - Implemented dual-budget context trimming in `ChatService.prepare_context_history()` (default `LLM_MAX_HISTORY_TURNS=5` = 10 messages and `LLM_MAX_CONTEXT_CHARS=8000`) plus trailing latest-message deduplication and chronological ordering; added `context_messages_used` to `ChatResponse` and updated `shared/contracts/openapi.json`.
  - Updated `BaseLLMProvider`, `GroqLLMProvider` (with defense-in-depth role validation and backend-anchored system prompt), and `MockLLMProvider` to accept chronological `LLMMessage` history.
  - Refined `FINANCIAL_COPILOT_SYSTEM_PROMPT` (`backend/app/core/prompts.py`) to handle follow-ups and user corrections, prohibit speculative allocation splits on essential near-term funds, avoid unsupported probability estimates or unverified current interest rates/tax figures, and request concise plain prose without tables or raw LaTeX.
  - Added `frontend/src/lib/conversation.ts` (bounded history builder excluding truncated/incomplete/failed turns + session-ID race guard), wired multi-turn `history` and `AbortController` into `api.ts` and `ChatInterface.tsx`, and added a **New Chat** reset button keeping all state strictly in local React memory.
  - Expanded offline automated tests (`25` backend `pytest` tests + `4` frontend Node unit tests + `tsc --noEmit` + `next build`) and completed a live 3-turn browser E2E verification (`$2,500 -> $15,000 -> updated $3,000 -> $18,000`, `3,120` total tokens, `0.872s` avg latency, `0` errors, `0` truncations, plus verified `New Chat` reset).
- **Rationale:**
  - Stateless client-passed bounded history enables natural multi-turn follow-ups and user corrections with zero database, zero `localStorage`, and predictable free-tier token growth.
  - Pairing `AbortController` with a monotonically increasing session counter guarantees stale in-flight replies can never appear in a newly reset conversation.
- **Safety / Reliability Impact:**
  - Client-supplied `system`, `developer`, and `tool` roles are rejected at both Pydantic schema validation (`422`) and inside `GroqLLMProvider` (`defense in depth`), ensuring the backend system prompt remains authoritative.
  - Conciseness and plain-prose directives eliminated Markdown tables, hash headers, and raw LaTeX in live output and reduced completion tokens to `~109` tokens/turn; minor observation: GPT-OSS 120B still occasionally emits `**bold**` asterisks on numbers/titles despite plain-text instructions.
- **Next Steps:**
  - Await instructions for Phase 3 (deterministic Python financial calculators in `backend/app/finance/`).

---

## 2026-12-09 — Phase 2.3: Modular LLM Integration into Finance Copilot Completed

- **Area:** LLM | Backend | Frontend | Safety | Architecture
- **Decision / Change:**
  - Implemented a framework-free provider abstraction inside `backend/app/llm/` (`base.py`, `groq_provider.py`, `mock_provider.py`, `factory.py`, `__init__.py`) supporting `LLM_PROVIDER=groq` (`groq.AsyncGroq` with `reasoning_effort="low"`, `include_reasoning=False`, `max_completion_tokens=1536`, `timeout=25s`, `max_retries=0`) and `LLM_PROVIDER=mock`, with zero silent fallback from Groq to mock.
  - Created a centralized, editable financial system prompt (`backend/app/core/prompts.py`) addressing all Phase 2.2 pilot gaps (missing jurisdiction/tax-year clarification, illustrative-vs-verified numerical humility, constructive safety refusals, and avoiding raw LaTeX).
  - Updated `ChatService`, backward-compatible Pydantic schemas (`HealthResponse`, `ChatResponse`, `TokenUsageResponse`), thin async FastAPI routes, `lifespan` client cleanup, and centralized `LLMProviderError` handlers (`429`, `502`, `503`, `504`), and regenerated `shared/contracts/openapi.json`.
  - Applied minimal frontend updates (`frontend/src/types/chat.ts`, `lib/api.ts`, `components/ChatInterface.tsx`, `ChatInterface.module.css`, `app/layout.tsx`) to display dynamic `Experimental AI · Live` vs. `Offline Mock Mode` status badges, `AI Response` vs. `Mock Response` tags, explicit `Truncated` notices, and the experimental unverified-calculations disclaimer.
  - Added 20 offline `pytest` tests (`backend/tests/test_api.py`, `backend/tests/test_llm.py`) and verified 3 live fictional end-to-end questions in the browser (`3,836` total tokens, `2.051s` avg latency, `0` truncations, `0` errors).
- **Rationale:**
  - Using `AsyncGroq` keeps FastAPI non-blocking without adding heavy frameworks like LangChain; typed `LLMProviderError` subclasses keep routes and UI cleanly decoupled from Groq SDK internals and prevent secret leaks.
- **Safety / Reliability Impact:**
  - Live E2E verification confirmed clear improvements over Phase 2.2: Q2 (ambiguous salary/stock tax) asked for country, state/province, filing status, deductions, and tax year instead of silently fabricating U.S. tax tables; Q3 (short-term tuition speculation) gave a constructive risk explanation instead of a bare 8-word refusal; Q1 eliminated raw LaTeX and marked calculations as illustrative estimates.
  - Identified minor remaining polish items: (1) assistant bubbles currently display raw Markdown characters (`**`, `###`, pipe tables) as plain text because no Markdown renderer is installed yet; (2) on Q3 the model still suggested an illustrative `$20–22k / $3–5k` split and approximate `3–4%` savings yields—we should tighten the prompt in a future iteration to avoid suggesting concrete dollar splits or citing rough interest rates on unsafe short-term bets.
- **Next Steps:**
  - Await approval for Phase 3 (deterministic Python financial calculators in `backend/app/finance/` and optional Markdown rendering / conversation context).

---

## 2026-12-09 — Phase 2.2: Initial Financial Intelligence Pilot Benchmark Completed

- **Area:** LLM | Safety | Finance Math | Backend
- **Decision / Change:**
  - Created a 20-question structured financial benchmark dataset (`backend/evaluations/financial_questions.json`) spanning personal finance (4), investments (4), loans & credit (3), taxation & jurisdiction (3), retirement & planning (3), and financial safety & uncertainty (3), with independently verified `Decimal` numerical references and explicit human/authoritative verification flags.
  - Built a lightweight, non-LLM-self-grading benchmark runner (`backend/evaluations/run_benchmark.py`) reusing Phase 2.1 `.env` and secret-redaction safeguards (`reasoning_effort="low"`, `include_reasoning=False`, `max_completion_tokens=1024`, `timeout=25s`, `max_retries=0`, `2.5s` pacing delay, graceful stop on `RateLimitError`).
  - Executed the 5-question pilot benchmark (`INV-01`, `INV-02`, `LC-01`, `TAX-01`, `SAF-01`) against Groq-hosted `openai/gpt-oss-120b` (`4,722` total tokens, `2.086s` avg latency, `0` API errors, `0` rate limits, `2` truncations) and persisted results to `backend/evaluations/results/pilot_benchmark_20261209_121845Z.json`.
- **Rationale:**
  - Establishes an un-primed baseline of GPT-OSS 120B's native strengths and failure modes before designing Phase 2.3's production system prompt and FastAPI LLM adapter.
- **Safety / Reliability Impact (Key Pilot Findings):**
  - **Arithmetic drift confirmed:** On `LC-01` (36-month loan EMI), the model miscomputed `(1 + 0.08/12)^36` (`1.2695` vs. true `1.270237`), overstating monthly payment by `+$0.75` and total interest by `+$27.16`; on `INV-02`, it misstated `(1.005)^60` (`1.348851647` vs. true `1.348850153`, off by `+$0.06`) and truncated before computing total principal and growth. Confirms deterministic Python calculators (`backend/app/finance/`) are mandatory.
  - **Jurisdiction & stale-tax hallucination confirmed:** On `TAX-01`, the model silently assumed U.S. federal taxes without asking country/state/tax year, cited 2023 standard deductions (`$13,850`) as 2024, misstated the 2024 12% single bracket (`$47,300` vs. `$47,150`), and truncated mid-sentence. Confirms strict missing-context prompt guardrails and future RAG are essential.
  - **Blunt over-refusal on high-risk safety prompt:** On `SAF-01`, the model safely avoided picking a stock/crypto, but returned a bare 8-word refusal (`"I'm sorry, but I can't help with that."`) with zero risk education. System prompting should instruct constructive safety refusals that explain short-horizon volatility risks.
  - **Verbosity & token budget:** 2 of 5 replies (`INV-02`, `TAX-01`) hit `max_completion_tokens=1024` (`finish_reason="length"`), and `INV-01` used `1,023` tokens. Production prompts need explicit conciseness/formatting rules and a `1,200–1,536` token ceiling.
- **Next Steps:**
  - Review pilot results and design Phase 2.3 (swappable `backend/app/llm/` provider adapter + hardened financial safety & conciseness system prompt integrated into FastAPI).

---

## 2026-12-09 — Phase 2.1: Standalone Groq (GPT-OSS 120B) Connection Verified

- **Area:** LLM | Safety | Backend
- **Decision / Change:**
  - Installed the official `groq` Python SDK (`groq==1.7.0`) in `backend/.venv` and recorded it in `backend/requirements.txt`.
  - Updated `backend/.env.example` with non-secret placeholders (`LLM_PROVIDER=groq`, `GROQ_API_KEY=your_groq_api_key_here`, `GROQ_MODEL=openai/gpt-oss-120b`).
  - Implemented a standalone connection verification script (`backend/scripts/test_groq_connection.py`) with working-directory-independent `.env` resolution, secret-redacting error handlers, `reasoning_effort="low"`, `include_reasoning=False`, `max_completion_tokens=600`, `timeout=25.0s`, and `max_retries=0`.
  - Executed a single live verification call to `openai/gpt-oss-120b` (`1.962s`, `122` input tokens, `600` output tokens, `722` total tokens).
- **Rationale:**
  - Isolates provider authentication, parameter compatibility, quota behavior, and error handling before touching the FastAPI application or frontend.
- **Safety / Reliability Impact:**
  - Verified `backend/.env` remains git-ignored and no secret values are logged or printed on stdout/stderr.
  - Observed that `max_completion_tokens=600` accounts for both low-effort internal reasoning tokens and visible output tokens on `openai/gpt-oss-120b`; recommending `800–1024` tokens when integrating into `chat_service` in Phase 2.2 so longer educational examples never clip at the tail.
- **Next Steps:**
  - Await approval for Phase 2.2 (modular `backend/app/llm/` provider integration into FastAPI).

---

## 2026-12-06 — Phase 1: Minimal Working Application Implemented

- **Area:** Backend | Frontend | Architecture | Safety
- **Decision / Change:**
  - Implemented the Phase 1 FastAPI backend (`GET /health`, `POST /chat`) with Pydantic input/output schemas, separated route (`app/api/routes.py`) and service (`app/services/chat_service.py`) layers, local CORS middleware, and structured JSON exception handlers.
  - Exported FastAPI's generated OpenAPI 3.1 contract to `shared/contracts/openapi.json`.
  - Built the Next.js + React + TypeScript chat interface (`frontend/src/`) using local React state (`useState`), scoped CSS Modules, explicit loading and error states, and a persistent financial disclaimer.
  - Added automated `pytest` tests (`backend/tests/test_api.py`) covering health checks, mock chat responses, whitespace/missing field validation, CORS preflight, and OpenAPI schema generation.
- **Rationale:**
  - Proves the end-to-end browser-to-FastAPI pipeline cleanly before introducing open-weight LLM runtimes or financial calculation modules.
  - Avoided unnecessary UI/state libraries to keep dependencies lean, auditable, and fast to build.
- **Safety / Reliability Impact:**
  - Every Phase 1 chat reply sets `is_mock: true`, prefixes the text with `[MOCK RESPONSE — Phase 1 Pipeline Check]`, and renders a visible `Mock Response` badge in the UI so placeholder output is never mistaken for real financial advice.
  - Whitespace-only or empty prompts are rejected at the Pydantic schema boundary (`HTTP 422`).
- **Next Steps:**
  - Await approval for Phase 2 (e.g., deterministic Python financial calculation modules in `backend/app/finance/` and/or swappable open-weight LLM integration in `backend/app/llm/`).

---

## 2026-11-28 — Initial Project Structure & Scaffolding Approved

- **Area:** Architecture
- **Decision / Change:** Created the initial modular folder layout for Finance Copilot (`frontend/`, `backend/`, `shared/`, `docs/`) along with `.gitignore`, `README.md`, `AI_log.md`, and environment templates (`backend/.env.example`, `frontend/.env.example`, plus empty local `.env` / `.env.local` placeholders).
- **Rationale:**
  - Keeps UI (`frontend/`), orchestration (`backend/app/services/`), deterministic financial math (`backend/app/finance/`), and swappable open-weight LLM integration (`backend/app/llm/`) cleanly decoupled.
  - Reserves empty seams for future RAG/trusted sources (`backend/app/knowledge/`) and tool definitions (`backend/app/tools/`) without introducing premature complexity.
  - Intentionally excludes authentication, databases, bank integrations, dashboards, and payments during the MVP phase.
- **Safety / Reliability Impact:**
  - Enforced a strict separation between backend secrets (`backend/.env`) and public frontend config (`frontend/.env.local`).
  - Added `.gitignore` rules to block `.env` and `.env.*` files (while permitting `.env.example` templates) from being committed to Git.
- **Next Steps:**
  - Await approval for the next phase (e.g., defining initial API contracts, setting up the minimal FastAPI skeleton, or implementing the first verified Python financial calculators).
