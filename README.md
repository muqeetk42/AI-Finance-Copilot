# Finance Copilot

An AI-powered financial assistant built with a modular, reliability-first architecture to help users explore concepts and calculations across:

- Personal finance
- Savings and budgeting
- Investments
- Loans and credit
- Retirement planning
- Taxation
- General financial planning

> **Financial Safety Disclaimer:** Finance Copilot provides general financial information strictly for educational purposes. It does not offer personalized financial, investment, tax, or legal advice. In **Phase 1**, all assistant replies are **clearly labeled mock responses** used solely to verify the frontend-to-backend communication pipeline.

---

## Current Status: Phase 1 — Minimal Working Application

- **Backend (`backend/`)** — Python + FastAPI server exposing `GET /health` and `POST /chat` with Pydantic validation, CORS support for local frontend development, separated route and chat service layers, structured JSON error handling, and automated `pytest` coverage.
- **Frontend (`frontend/`)** — Next.js + React + TypeScript minimal responsive chat UI maintaining conversation history in local React state, showing loading/error states, displaying mock badges on placeholder replies, and rendering a persistent financial safety disclaimer.
- **API Contract (`shared/contracts/openapi.json`)** — Generated directly from FastAPI's OpenAPI 3.1 schema (also served live at `http://127.0.0.1:8000/openapi.json` and `http://127.0.0.1:8000/docs`).
- **Deferred for Future Phases** — Live open-weight LLM integration (`backend/app/llm/`), deterministic Python financial calculators (`backend/app/finance/`), RAG/trusted sources (`backend/app/knowledge/`), and tool definitions (`backend/app/tools/`) remain intentionally unimplemented in Phase 1.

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

# 4. Copy environment template if backend/.env is empty (optional — defaults work out of the box)
Copy-Item .env.example .env -Force

# 5. Run backend automated tests
pytest -v

# 6. Start the FastAPI development server on http://127.0.0.1:8000
uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

Once running, you can verify:
- **Health check:** `http://127.0.0.1:8000/health`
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

# 3. Start the Next.js development server on http://localhost:3000
npm run dev
```

Open **http://localhost:3000** in your browser, type a test message, and click **Send** to verify end-to-end communication with the FastAPI backend.

---

## Environment & Secrets Policy

Never commit real secrets or API keys. Both `backend/.env` and `frontend/.env.local` are excluded in [.gitignore](./.gitignore).

- **`backend/.env`** — Server-side settings and future LLM API keys (never exposed to the browser).
- **`frontend/.env.local`** — Public frontend settings only (`NEXT_PUBLIC_API_BASE_URL`). **Never place secret API keys in `NEXT_PUBLIC_` variables.**

---

## Project Log

Architectural decisions, testing milestones, and future model evaluations are tracked in [AI_log.md](./AI_log.md).
