# Finance Copilot

An experimental AI-powered financial education assistant built with a modular, reliability-first architecture to help users explore concepts across:

- Personal finance
- Savings and budgeting
- Investments
- Loans and credit
- Retirement planning
- Taxation concepts
- General financial planning

> **Experimental Financial Safety Disclaimer:** Finance Copilot is an experimental financial education assistant. Responses are strictly for general educational purposes, do not constitute personalized financial, investment, tax, or legal advice, and chat responses are **not yet wired to the deterministic tool layer**. Always confirm critical financial figures with a dedicated calculator, official government/tax guidance, or a licensed professional.

---

## Current Status: Phase 3.2 — Financial Tools Registry & Execution Layer

- **Provider-Independent Financial Tools Layer (`backend/app/tools/`)** — Lightweight, framework-free tool registry (`registry.py`), flat LLM-compatible JSON schema exporter (eliminating `$ref`/`$defs`/`anyOf`/`ge`/`le` constructs and representing `Decimal` arguments as exact decimal strings), Decimal-safe argument parser and dispatcher (`dispatcher.py`, using `json.loads(..., parse_float=Decimal)` and rejecting `NaN`, `Infinity`, duplicate JSON keys, oversized payloads, and unknown tools), and explicit registration of all five calculators (`financial_tools.py`). Returns structured `ToolExecutionResult` envelopes tagged `source="deterministic_calculator"`. *(Not yet connected to the LLM or `/chat` endpoint.)*
- **Deterministic Financial Calculation Engine (`backend/app/finance/`)** — Standalone, currency-agnostic Python `Decimal` (50-digit internal precision, `ROUND_HALF_UP` to 2 decimal places, upward-rounded actionable savings goal deposits to prevent shortfalls) calculation library across:
  1. `calculate_compound_interest`
  2. `calculate_recurring_investment`
  3. `calculate_loan_emi`
  4. `calculate_emergency_fund`
  5. `calculate_savings_goal`
  See [docs/financial_calculators.md](./docs/financial_calculators.md) for complete formulas, transport/precision policy, supported bounds, assumptions, and limitations.
- **Stateless Multi-Turn Chat Pipeline (`frontend/` + `backend/`)** — Local React state (`useState`, zero `localStorage`, zero database), bounded chronological context window (`5` turns / `8,000` chars), **New Chat** reset with `AbortController` + session guard, swappable async LLM abstraction (`backend/app/llm/` supporting `LLM_PROVIDER=groq` and `LLM_PROVIDER=mock`), and OpenAPI contract ([shared/contracts/openapi.json](./shared/contracts/openapi.json)).
- **Deferred for Future Phases** — Live LLM tool calling connecting `backend/app/tools/` to `ChatService`, RAG & trusted sources (`backend/app/knowledge/`), persistent memory, authentication, databases, and dashboards remain intentionally unimplemented.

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

- **Financial calculators & tool layer reference:** [docs/financial_calculators.md](./docs/financial_calculators.md)
- **Groq connection check:** `.\backend\.venv\Scripts\python.exe .\backend\scripts\test_groq_connection.py`
- **Pilot benchmark (dry run):** `.\backend\.venv\Scripts\python.exe .\backend\evaluations\run_benchmark.py --pilot --dry-run`
- **Pilot benchmark (live 5 questions):** `.\backend\.venv\Scripts\python.exe .\backend\evaluations\run_benchmark.py --pilot --limit 5`

---

## Environment & Secrets Policy

Never commit real secrets or API keys. Both `backend/.env` and `frontend/.env.local` are excluded in [.gitignore](./.gitignore).

- **`backend/.env`** — Server-side configuration and `GROQ_API_KEY` (never exposed to the browser or committed to Git).
- **`frontend/.env.local`** — Public frontend settings only (`NEXT_PUBLIC_API_BASE_URL`, optional `NEXT_PUBLIC_MAX_HISTORY_TURNS`, `NEXT_PUBLIC_MAX_CONTEXT_CHARS`). **Never place secret API keys in `NEXT_PUBLIC_` variables.**

---

## Project Log

Architectural decisions, pilot benchmark evaluations, and development milestones are tracked in [AI_log.md](./AI_log.md).
