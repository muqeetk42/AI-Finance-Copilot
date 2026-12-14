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

## Current Status: Phase 4.6 — End-to-End Financial Intelligence, Routing & RAG Evaluation

- **Phase 4.6 50-Case Integrated Evaluation Suite & 14-Dimension Scorer (`backend/evaluations/e2e_evaluation_dataset.json`, `e2e_scoring.py`, `run_e2e_evaluation.py`)** — Evaluates the frozen Phase 4.5 FastAPI `/chat` + `ChatService` pipeline without tuning production prompts or routing rules. Separates `15` existing regression cases from `35` newly authored held-out cases, scores all `14` quality dimensions independently (`PASS` / `PARTIAL` / `FAIL` / `NOT_APPLICABLE` / `NEEDS_HUMAN_REVIEW`, never one inflated overall `%`), enforces anti-gaming invariants (valid `[S#]` syntax never auto-passes `claim_level_factual_support`; exact numerical output never auto-passes `parameter_extraction`), caps live runs programmatically (`<= 16` attempted Groq calls, zero auto-retries), tracks pacing separately from inference latency, and saves timestamped JSON + Markdown artifacts in `backend/evaluations/results/`.
- **Human-Review Packet & Prioritized Phase 5 Verification Requirements (`docs/human_review_packet_neutral.md`, `docs/knowledge_base.md`)** — Prepares a detailed human-review packet for the four `jurisdiction_neutral` SEC documents (`sec-budgeting-finances-v1`, `sec-compound-interest-v1`, `sec-high-interest-debt-v1`, `sec-asset-allocation-diversification-v1`) flagging real content/jurisdiction subtleties while keeping all `20` real documents in `pending_human_review`. Prioritizes Phase 5 verification requirements directly from observed Phase 4.6 empirical findings (currency drift in Round-2 prose, cross-source citation misattribution, uncited parametric additions, and held-out routing keyword gaps).
- **Integrated Routing, Deterministic Calculators & Local BM25 RAG (`backend/` + `frontend/`)** — Connects `FinancialQueryRouter`, `FinancialQueryService`, `FinancialToolOrchestrator` (five 50-digit `Decimal` calculators), and `GroundedAnswerService` (`20` authoritative docs, `61` searchable chunks, `109.85 KB` disk, `1.542 MB` incremental RAM) into `ChatService` behind explicit opt-in defaults (`ENABLE_INTELLIGENT_ROUTING=false`, `ENABLE_KNOWLEDGE_RETRIEVAL=false`, `KNOWLEDGE_RETRIEVAL_POLICY=strict`). Frontend renders separated `CalculationCard`s, backend-resolved `https:`-only `KnowledgeSources` cards, XSS-safe `[S#]` inline chips, governance warnings, and verified `375x812` mobile layout. Passes **185 offline backend tests**, **14 offline frontend tests**, `tsc --noEmit`, and `next build`.
- **Known Frontend Security Blocker Preserved Honestly:** `npm audit` reports `2` vulnerabilities (`1` moderate, `1` high) in `postcss <=8.5.22` via `next@15.5.29` (fix requires breaking upgrade to `next@16.5.1`). Preserved as a pre-deployment blocker without performing an unrelated breaking upgrade during evaluation.
- **Planned Phase 6 Future Product Requirements (Recorded Only — Intentionally Unimplemented):**
  - Relational database foundation (**MySQL versus PostgreSQL remains undecided**).
  - User registration and login.
  - Customer financial onboarding.
  - Persistent user financial profiles.
  - Saved conversations.
  - Consent-controlled personalization.
  - Financial dashboards and goals.
  - Customer privacy and authorization.
  - Subscription and billing management.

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
