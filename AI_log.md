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
