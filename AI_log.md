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
