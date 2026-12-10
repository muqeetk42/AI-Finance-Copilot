# Finance Copilot

An experimental AI-powered financial education assistant built with a modular, reliability-first architecture to help users explore concepts across:

- Personal finance
- Savings and budgeting
- Investments
- Loans and credit
- Retirement planning
- Taxation concepts
- General financial planning

> **Experimental Financial Safety Disclaimer:** Finance Copilot is an experimental financial education assistant. Responses are strictly for general educational purposes, do not constitute personalized financial, investment, tax, or legal advice, and any numerical estimates or calculations are **not independently verified**. Always confirm critical financial figures with a dedicated calculator, official government/tax guidance, or a licensed professional.

---

## Current Status: Phase 2.4 — Multi-Turn Conversation Context & Behaviour Refinement

- **Stateless Multi-Turn Conversation Context (`frontend/` + `backend/`)** — Conversation turns remain strictly in local React state (`useState`, zero `localStorage`, zero database). Follow-up requests send up to `5` prior completed turns (`10` messages) bounded by an `8,000`-character context budget, preserving chronological order, excluding errors/loading states/truncated replies, preventing latest-message duplication, and providing a **New Chat** button with `AbortController` + session-counter guards so stale in-flight replies never leak into a newly reset chat.
- **Role Security & Backend Authority (`backend/app/schemas/chat.py`, `backend/app/services/chat_service.py`)** — `ChatRequest.history` accepts only `user` and `assistant` roles (rejecting client-supplied `system`, `developer`, and `tool` roles with `HTTP 422`), enforces individual message, array length, and total payload limits, and keeps `FINANCIAL_COPILOT_SYSTEM_PROMPT` controlled exclusively by the backend.
- **Refined Plain-Prose Financial System Prompt (`backend/app/core/prompts.py`)** — Supports follow-ups and user corrections to prior assumptions, avoids speculative allocation splits for essential near-term expenses, avoids unsupported probability estimates or unverified current interest/tax figures, and formats responses in readable plain prose without raw Markdown or LaTeX symbols.
- **Swappable LLM Provider Layer (`backend/app/llm/`)** — Framework-free async abstraction (`BaseLLMProvider`, `GroqLLMProvider` via `groq.AsyncGroq`, `MockLLMProvider`, `create_llm_provider`) supporting `LLM_PROVIDER=groq` (`openai/gpt-oss-120b`) and `LLM_PROVIDER=mock` with zero silent fallback from Groq to mock.
- **API Contract (`shared/contracts/openapi.json`)** — Exported directly from FastAPI's generated OpenAPI 3.1 schema (also served live at `http://127.0.0.1:8000/openapi.json` and `http://127.0.0.1:8000/docs`).
- **Deferred for Future Phases** — Deterministic Python financial calculators (`backend/app/finance/`), tool calling (`backend/app/tools/`), RAG & trusted sources (`backend/app/knowledge/`), persistent memory, authentication, databases, and dashboards remain intentionally unimplemented.

---

## Prerequisites

- **Python** 3.11+ (verified on Python 3.14.0)
- **Node.js** 20+ and **npm** 10+ (verified on Node.js v22.17.0 / npm 10.9.2)

---

## Local Setup & Startup Instructions

### 1. Backend Setup & Startup (FastAPI)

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

# 5. Run the offline automated backend test suite (makes zero live API calls)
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

Open **http://localhost:3000** in your browser *(use `localhost:3000` or `127.0.0.1:3000`, not a LAN IP, to match default local CORS settings)*. Ask a question, try follow-ups in the same conversation, or click **New Chat** to start fresh.

---

## Standalone LLM Tools & Benchmarks

- **Connection check:** `.\backend\.venv\Scripts\python.exe .\backend\scripts\test_groq_connection.py`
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
