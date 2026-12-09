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

## Current Status: Phase 2.3 — Modular LLM Integration

- **LLM Provider Layer (`backend/app/llm/`)** — Lightweight, framework-free provider abstraction (`BaseLLMProvider`, `GroqLLMProvider` using `groq.AsyncGroq`, `MockLLMProvider`, and `create_llm_provider` factory). Supports `LLM_PROVIDER=groq` (`openai/gpt-oss-120b` by default) and `LLM_PROVIDER=mock` without ever silently falling back to mock when Groq fails.
- **Centralized Financial System Prompt (`backend/app/core/prompts.py`)** — Enforces educational boundaries, missing-context clarification (never assuming country or tax year), numerical humility (distinguishing illustrative estimates from verified math), constructive financial safety refusals, and clean Markdown output.
- **Backend (`backend/`)** — Python + FastAPI server exposing `GET /health` and `POST /chat` with Pydantic validation, CORS support, non-blocking async provider calls, truncation detection (`was_truncated`, `truncation_notice`), latency/token reporting, sanitized error handling (`422`, `429`, `502`, `503`, `504`), and 20 offline `pytest` tests.
- **Frontend (`frontend/`)** — Next.js + React + TypeScript minimal responsive chat UI maintaining conversation history in local React state, distinguishing live `AI Response` vs. `Mock Response` badges, surfacing truncation and provider error notices clearly, and displaying an experimental educational disclaimer.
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

# 3. Verify TypeScript types and production build (optional)
npm run typecheck
npm run build

# 4. Start the Next.js development server on http://localhost:3000
npm run dev
```

Open **http://localhost:3000** in your browser *(use `localhost:3000` or `127.0.0.1:3000`, not a LAN IP, to match default local CORS settings)* and send a financial question.

---

## Standalone LLM Tools & Benchmarks

- **Connection check:** `.\backend\.venv\Scripts\python.exe .\backend\scripts\test_groq_connection.py`
- **Pilot benchmark (dry run):** `.\backend\.venv\Scripts\python.exe .\backend\evaluations\run_benchmark.py --pilot --dry-run`
- **Pilot benchmark (live 5 questions):** `.\backend\.venv\Scripts\python.exe .\backend\evaluations\run_benchmark.py --pilot --limit 5`

---

## Environment & Secrets Policy

Never commit real secrets or API keys. Both `backend/.env` and `frontend/.env.local` are excluded in [.gitignore](./.gitignore).

- **`backend/.env`** — Server-side configuration and `GROQ_API_KEY` (never exposed to the browser or committed to Git).
- **`frontend/.env.local`** — Public frontend settings only (`NEXT_PUBLIC_API_BASE_URL`). **Never place secret API keys in `NEXT_PUBLIC_` variables.**

---

## Project Log

Architectural decisions, pilot benchmark evaluations, and development milestones are tracked in [AI_log.md](./AI_log.md).
