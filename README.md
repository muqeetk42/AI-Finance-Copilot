# Finance Copilot

An experimental AI-powered financial education assistant built with a modular, reliability-first architecture to help users explore concepts across:

- Personal finance
- Savings and budgeting
- Investments
- Loans and credit
- Retirement planning
- Taxation concepts
- General financial planning

> **Experimental Financial Safety Disclaimer:** Finance Copilot is an experimental financial education assistant. Responses are strictly for general educational purposes and do not constitute personalized financial, investment, tax, or legal advice. Deterministic financial calculator outputs are clearly separated from AI-generated explanations, and neither AI prose nor LLM-extracted inputs are independently verified against your real-world financial records. Always confirm critical figures with a dedicated calculator, official guidance, or a licensed professional.

---

## Current Status: Phase 5.2 — Financial AI Verification and Reliability

- **Phase 5.2 Verification & Reliability (`FC-001`, `FC-003`, `FC-004`, `FC-008`, `FC-009`, `FC-013`, `FC-014`)** — Added conservative runtime calculator-explanation verification (`backend/app/finance/explanation_verifier.py`), conservative runtime RAG grounding verification strictly over post-budget supplied passages (`backend/app/knowledge/grounding_verifier.py`), explicit `sources_human_approved` / `grounding_verification_status` / `calculator_verification_status` fields (narrowing `approved_for_production_use`), hardened `FinancialQueryRouter` (`100%` `49/49` applicable `route_selection` PASS on the 50-case offline evaluation), paired-exchange conversation sanitization (`conversation.ts` + `ChatService`), active-prefix citation parsing allowing `[ITR1]`/`[FY2026]`/`[U.S. investors]`/`[S&P 500]`, JSON-escaped `<user_question>` + complete overhead budgeting + standalone historical-year binding, rate-limit short-circuiting on `COMBINED` routes, and cross-route direct-LLM safety guardrails.
- **Phase 5.1 Decimal Safety, Currency Integrity & Input Validation (`FC-001`, `FC-002`, `FC-015`)** — Hardened the five deterministic calculators to `64`-digit `Decimal` precision with explicit output bounds (`10^24` monetary cap, `120,000`-month cap), `0`/`2`/`3` minor-unit precision enforcement, fixed-point serialization, backend-owned 11-currency `CurrencyContext`, and pre-execution input contradiction validation.
- **Phase 5.0 Evaluation Harness Reliability & Measurement Integrity (`FC-005`, `FC-006`)** — Single persistent `asyncio` loop with `httpx.AsyncClient(ASGITransport)`, explicit FastAPI lifespan cleanup, fine-grained request accounting, post-budget supplied-evidence capture, and currency-sensitive evaluation scoring.
- **Verified Offline Baseline (`0` live Groq calls in Phases 5.0–5.2):** Passes **229 offline backend tests**, **17 offline frontend tests**, `tsc --noEmit`, `next build`, exact `shared/contracts/openapi.json` parity (`53,817` bytes), `20/20` valid unreviewed knowledge documents (`pending_human_review`), `30/30` routing benchmark, `21/21` retrieval benchmark (`Hit@3=100%`), and the 50-case offline integrated evaluation (`e2e_eval_offline_20261214_073309Z.{json,md}`).
- **Known Frontend Security Blocker Preserved Honestly:** `npm audit` reports `2` vulnerabilities (`1` moderate, `1` high) in `postcss <=8.5.22` via `next@15.5.29` (`FC-007`), scheduled for Phase 5.3 security & dependency remediation.
- **Active Free-to-Use V1.0 Roadmap (Subscriptions, Billing & Monetization Removed / Deferred Indefinitely):**
  - **Phase 5 (Active):** Financial accuracy, verification, reliability, and security (`5.0`–`5.2` verified offline; `5.3` remaining security/dependency hardening and controlled live AI pilot next).
  - **Phase 6 (Planned):** Relational database, user login, saved financial profiles, persistent conversations, consent-controlled personalization, and essential user-facing functionality.
  - **Phase 7 (Planned):** Final security review, end-to-end testing, and free public release.

---

## Prerequisites

- **Python** 3.11+ (verified on Python 3.14.0)
- **Node.js** 20+ and **npm** 10+ (verified on Node.js v22.17.0 / npm 10.9.2)

---

## Local Setup & Startup Instructions

### 1. Backend Setup, Offline Tests & Startup (FastAPI)

Open a terminal in the project root (`AI Finance Copilot/`):

```powershell
cd backend

# 1. Create an isolated virtual environment (first-time setup only)
python -m venv .venv
# Note (Windows): If the Microsoft Store python alias blocks `python`, run:
# & "$env:LOCALAPPDATA\Python\pythoncore-3.14-64\python.exe" -m venv .venv

# 2. Activate the virtual environment (PowerShell)
.\.venv\Scripts\Activate.ps1

# 3. Install dependencies
pip install -r requirements.txt

# 4. Configure environment variables (copy template if backend/.env does not exist)
Copy-Item .env.example .env
# Edit backend/.env locally:
#   - For live Groq inference: set LLM_PROVIDER=groq, GROQ_API_KEY=<your_key>, GROQ_MODEL=openai/gpt-oss-120b
#   - For offline mock mode:   set LLM_PROVIDER=mock
#   - Optional Phase 4.5 opt-in (both disabled by default to preserve Phase 3.4B behaviour):
#       ENABLE_INTELLIGENT_ROUTING=true
#       ENABLE_KNOWLEDGE_RETRIEVAL=true
#       KNOWLEDGE_RETRIEVAL_POLICY=strict   # or "development_preview" in non-prod local dev only
#   - Optional context caps:   LLM_MAX_HISTORY_TURNS=5, LLM_MAX_CONTEXT_CHARS=8000

# 5. Run all offline backend tests (routing + RAG + tools + finance engine + API + LLM; zero live API calls)
pytest -v

# 6. Start the FastAPI server on http://127.0.0.1:8000
uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

Once running, you can verify:
- **Health check (shows `llm_connected`, `financial_tools_enabled`, `intelligent_routing_enabled`, `knowledge_retrieval_enabled`, `knowledge_retrieval_policy`):** `http://127.0.0.1:8000/health`
- **Interactive Swagger UI:** `http://127.0.0.1:8000/docs`
- **Live OpenAPI JSON:** `http://127.0.0.1:8000/openapi.json`

---

### 2. Frontend Setup & Startup (Next.js)

Open a **second terminal** in the project root (`AI Finance Copilot/`):

```powershell
cd frontend

# 1. Install Node.js dependencies
npm install

# 2. Ensure local non-secret API URL config exists
Copy-Item .env.example .env.local -Force

# 3. Run offline frontend unit tests, type checks, and production build (optional)
npm test
npm run typecheck
npm run build

# 4. Start the Next.js development server on http://localhost:3000
npm run dev
```

Open **http://localhost:3000** in your browser *(use `localhost:3000` or `127.0.0.1:3000`, not a LAN IP, to match default local CORS settings)*.

---

## Standalone Tools, Benchmarks & Documentation

- **Authoritative knowledge base, retrieval, grounding, routing, Phase 4.5–5.0 evaluation & debugging guide:** [docs/knowledge_base.md](./docs/knowledge_base.md)
- **Independent code review remediation tracker (`FC-001`–`FC-026`; Phase 5.0 resolved `FC-005` & `FC-006`):** [docs/remediation_tracker.md](./docs/remediation_tracker.md)
- **Human-review packet for the 4 jurisdiction-neutral SEC documents (Phase 4.6):** [docs/human_review_packet_neutral.md](./docs/human_review_packet_neutral.md)
- **Run Phase 5.0 hardened 50-case offline integrated evaluation (0 live calls):** `.\backend\.venv\Scripts\python.exe .\backend\evaluations\run_e2e_evaluation.py --mode offline`
- **Run Phase 5.1 Decimal safety, currency integrity & input validation tests (offline):** `.\backend\.venv\Scripts\python.exe -m pytest backend\tests\test_finance.py backend\tests\test_currency_and_validation.py -v`
- **Run Phase 5.0 evaluation lifecycle & measurement regression suite (11 offline tests):** `.\backend\.venv\Scripts\python.exe -m pytest backend\tests\test_e2e_evaluation.py -v`
- **Run controlled live evaluation pilot (hard max 16 Groq calls, 0 auto-retries, persistent async loop):** `.\backend\.venv\Scripts\python.exe .\backend\evaluations\run_e2e_evaluation.py --mode live-pilot --max-live-requests 16`
- **Start offline mocked FastAPI server for zero-quota browser UI & mobile evaluation:** `.\backend\.venv\Scripts\python.exe .\backend\scripts\run_mock_browser_eval_server.py`
- **Validate local financial knowledge base (offline, 0 live calls):** `.\backend\.venv\Scripts\python.exe .\backend\scripts\validate_knowledge_base.py --as-of 2026-12-12`
- **Run 21-query local BM25 retrieval benchmark (offline, 0 live calls):** `.\backend\.venv\Scripts\python.exe .\backend\scripts\test_knowledge_retrieval.py`
- **Run 30-case deterministic query routing benchmark (offline, 0 live calls):** `.\backend\.venv\Scripts\python.exe .\backend\scripts\test_query_routing.py`
- **Run standalone grounded answer verification (offline mock dry-run, 0 live calls):** `.\backend\.venv\Scripts\python.exe .\backend\scripts\test_grounded_answers.py --mode offline-mock`
- **Run controlled live grounded preview verification (max 3 Groq calls):** `.\backend\.venv\Scripts\python.exe .\backend\scripts\test_grounded_answers.py --mode live-preview --max-live-requests 3`
- **Financial calculators, tool layer & Phase 3.3 orchestration reference:** [docs/financial_calculators.md](./docs/financial_calculators.md)
- **Standalone tool-calling verification (dry run, 0 live calls):** `.\backend\.venv\Scripts\python.exe .\backend\scripts\test_financial_tool_calling.py --dry-run`
- **Standalone tool-calling verification (live, max 6 Groq calls):** `.\backend\.venv\Scripts\python.exe .\backend\scripts\test_financial_tool_calling.py`
- **Groq connection check:** `.\backend\.venv\Scripts\python.exe .\backend\scripts\test_groq_connection.py`
- **Phase 3.5 integrated benchmark (dry run, 0 live calls):** `.\backend\.venv\Scripts\python.exe .\backend\evaluations\run_integrated_benchmark.py --dry-run`
- **Phase 3.5 offline Stage C mocked guardrail suite (`REL-11`..`REL-15`, 0 live calls):** `.\backend\.venv\Scripts\python.exe .\backend\evaluations\run_integrated_benchmark.py --mock-reliability`
- **Phase 3.5 integrated live 10-case pilot (max 20 Groq calls, rate-limit paced):** `.\backend\.venv\Scripts\python.exe .\backend\evaluations\run_integrated_benchmark.py --pilot --max-requests 20`
- **Phase 2.2 historical pilot benchmark (dry run):** `.\backend\.venv\Scripts\python.exe .\backend\evaluations\run_benchmark.py --pilot --dry-run`
- **Phase 2.2 historical pilot benchmark (live 5 questions):** `.\backend\.venv\Scripts\python.exe .\backend\evaluations\run_benchmark.py --pilot --limit 5`

---

## Environment & Secrets Policy

Never commit real secrets or API keys. Both `backend/.env` and `frontend/.env.local` are excluded in [.gitignore](./.gitignore).

- **`backend/.env`** — Server-side configuration and `GROQ_API_KEY` (never exposed to the browser or committed to Git).
- **`frontend/.env.local`** — Public frontend settings only (`NEXT_PUBLIC_API_BASE_URL`, optional `NEXT_PUBLIC_MAX_HISTORY_TURNS`, `NEXT_PUBLIC_MAX_CONTEXT_CHARS`). **Never place secret API keys in `NEXT_PUBLIC_` variables.**

---

## Project Log

Architectural decisions, pilot benchmark evaluations, and development milestones are tracked in [AI_log.md](./AI_log.md).
