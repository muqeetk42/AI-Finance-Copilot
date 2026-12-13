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

## Current Status: Phase 4.3 — Standalone Grounded Answer Generation & Citation Handling

- **Standalone Grounded Answer Generation & Citation Validation (`backend/app/knowledge/grounding_models.py`, `context_builder.py`, `citations.py`, `backend/app/services/grounded_answer_service.py`)** — Connects `LocalKnowledgeRetriever` to GPT-OSS 120B (`openai/gpt-oss-120b` via Groq) through a standalone, single-inference-call grounded workflow (NOT yet wired into `/chat` or the frontend). Retains `STRICT` as the default policy (abstaining with `0` LLM calls while all 20 real documents remain `pending_human_review`), enforces separate heuristic budgets for chunk text (`650` est. tokens) and JSON metadata framing (`420` est. tokens), escapes `<`/`>` inside JSON-serialized untrusted reference data, strictly validates backend-assigned `[S1]`/`[S2]` inline citations (rejecting fabricated, malformed, unverified-URL, or missing citations without silent stripping), falls back safely to deterministic evidence-only summaries on citation or provider failures, and adds an opt-in `min_relative_score_ratio` retrieval experiment parameter (default `None`). Verified with 20 offline tests (`155/155` backend `pytest` passing) and a controlled 6-scenario live-preview / zero-inference pass (`3/4` Groq calls). See [docs/knowledge_base.md](./docs/knowledge_base.md).
- **Deterministic Heading-Aware Chunking & Local BM25 Retrieval Engine (`backend/app/knowledge/`)** — Standalone, provider-independent local retrieval engine over our 20-document curated knowledge base (`66,367` bytes -> `65` chunks, `avg=266.62` est. tokens, `1,765` normalized terms, `~105 ms` build, `~1.27 MB` estimated RAM, `<1 ms` avg query latency, zero additional dependencies or vector databases). Features heading-aware Markdown chunking with exact line provenance, pure-Python Okapi BM25 ranking preserving financial terminology and negations, strict metadata-first pre-filtering, two explicit review-status policies (`strict` vs. `development_preview`), overlap pruning, and `400–700` estimated context-token budgeting. Evaluated offline against a 21-query labelled benchmark (`backend/evaluations/knowledge_retrieval_benchmark.json`) and standalone CLI (`backend/scripts/test_knowledge_retrieval.py`).
- **Curated Authoritative Financial Knowledge Base (`backend/app/knowledge/` & `backend/data/knowledge/`)** — Standalone, versioned, offline-validated local catalog of **20 authoritative documents** acquired from 5 official portals (US SEC Investor.gov, US IRS, Reserve Bank of India, SEBI Investor Education, and Income Tax Department of India) covering budgeting, emergency funds, compounding, inflation/purchasing power, loans/borrowing, mutual funds, ETFs, index/passive vs. active investing, diversification, risk/horizons, investment fraud, retirement basics, and India/US tax jurisdiction & tax-year terminology. Includes strict Pydantic metadata models, approved-domain and sovereign-jurisdiction enforcement, explicit `"unknown"` date tracking, `metadata_review_flags`, expiration/historical-year applicability checks, SHA-256 checksums, path-traversal protection, transparently logged acquisition failures, a 20-document human-review checklist, and standalone CLI validator (`backend/scripts/validate_knowledge_base.py`).
- **Phase 3.5 50-Case Benchmark Suite & Multi-Dimensional Scoring Engine (`backend/evaluations/`)** — Evaluates the real `ChatService` + `ChatRequest` pipeline (`ENABLE_FINANCIAL_TOOLS=true`) across 50 curated cases: Stage A (`financial_questions.json`, 20 original Phase 2.2 questions preserved verbatim), Stage B (`financial_tools_benchmark.json`, 15 independently verified calculator cases — 3 per registered calculator), and Stage C (`financial_reliability_benchmark.json`, 15 reliability, multi-turn, safety, and deterministic adversarial/failure scenarios). Includes non-LLM-self-grading 9-dimension deterministic scoring (`scoring.py`), rate-limit header pacing, hard live request budgets (`max 20` requests), and timestamped JSON + Markdown evaluation reports (`backend/evaluations/results/`).
- **Tool-Enabled Multi-Turn Chat Pipeline (`backend/` + `frontend/`)** — `ChatService` integrates `FinancialToolOrchestrator` behind the configurable `ENABLE_FINANCIAL_TOOLS` feature flag (enabled by default in local development; set `ENABLE_FINANCIAL_TOOLS=false` to return to direct non-tool chat). Preserves `POST /chat`, stateless multi-turn history (`5` turns / `8,000` chars), `New Chat` reset (`AbortController` + session guard), swappable `LLM_PROVIDER=groq|mock` abstraction, and synchronized OpenAPI contract ([shared/contracts/openapi.json](./shared/contracts/openapi.json)).
- **Structured Financial Calculation Cards & Safe UI (`frontend/src/components/CalculationCard.tsx`, `SafeFormattedText.tsx`, `lib/formatting.ts`)** — Renders dedicated responsive cards for all five deterministic calculators directly from backend structured exact-`Decimal` outputs (never scraped from AI prose), preserves exact precision via pure string formatting (zero JS floating-point conversion), stays currency-neutral unless an unambiguous currency is present, resolves `**bold**` markers safely without `dangerouslySetInnerHTML`, and displays deterministic fallback summaries and sanitized tool failure notices cleanly.
- **Optimized Bounded Native Tool Orchestrator (`backend/app/services/tool_orchestrator.py`) & Rate-Limit-Aware Provider Layer (`backend/app/llm/`)** — Uses Groq-hosted `openai/gpt-oss-120b` (`reasoning_effort="low"`, `include_reasoning=False`, `max_retries=0`, `max 2` inference calls / `1` tool round / `3` calculator calls per turn, invoked-only Round-2 schemas with `tool_choice="none"`, sanitized `x-ratelimit-*` / `retry-after` header capture, and automatic deterministic formatter fallback when Round 2 fails, truncates, or lacks quota).
- **Provider-Independent Financial Tools & Deterministic Calculation Engine (`backend/app/tools/` & `backend/app/finance/`)** — Five 50-digit `Decimal` calculators (`calculate_compound_interest`, `calculate_recurring_investment`, `calculate_loan_emi`, `calculate_emergency_fund`, `calculate_savings_goal`), flat JSON schema exporter, secure allowlisted dispatcher, and provider-independent deterministic formatter. See [docs/financial_calculators.md](./docs/financial_calculators.md).
- **Deferred for Future Phases** — Phase 4.4+ integration of grounded RAG + citations into `/chat` and the frontend UI, human sign-off promotion of knowledge documents, persistent conversation memory, authentication, databases, charting libraries, and dashboards remain intentionally unimplemented.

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
#   - Optional context caps:   LLM_MAX_HISTORY_TURNS=5, LLM_MAX_CONTEXT_CHARS=8000

# 5. Run all offline backend tests (tools + finance engine + API + LLM; zero live API calls)
pytest -v

# 6. Start the FastAPI server on http://127.0.0.1:8000
uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

Once running, you can verify:
- **Health check (shows `llm_connected`, `llm_provider`, `model`):** `http://127.0.0.1:8000/health`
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

- **Authoritative knowledge base, retrieval, grounded generation & debugging guide (Phase 4.1–4.3):** [docs/knowledge_base.md](./docs/knowledge_base.md)
- **Validate local financial knowledge base (offline, 0 live calls):** `.\backend\.venv\Scripts\python.exe .\backend\scripts\validate_knowledge_base.py --as-of 2026-12-12`
- **Run 21-query local BM25 retrieval benchmark (offline, 0 live calls):** `.\backend\.venv\Scripts\python.exe .\backend\scripts\test_knowledge_retrieval.py`
- **Run standalone grounded answer verification (offline mock dry-run, 0 live calls):** `.\backend\.venv\Scripts\python.exe .\backend\scripts\test_grounded_answers.py --mode offline-mock`
- **Run controlled live grounded preview verification (max 4 Groq calls):** `.\backend\.venv\Scripts\python.exe .\backend\scripts\test_grounded_answers.py --mode live-preview --max-live-requests 4`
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
