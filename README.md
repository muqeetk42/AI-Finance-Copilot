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

## Current Status: Phase 6.1 — Database, Registration, Login and Authentication

- **Phase 6.1 Account & Persistence Foundation (`users` + `user_sessions`):**
  - **PostgreSQL + SQLAlchemy 2.x Async + Alembic ([backend/app/db/](./backend/app/db/), [backend/alembic/](./backend/alembic/)):** Added `users` and `user_sessions` tables (UUID primary keys, normalized unique `email`, timezone-aware timestamps, foreign-key cascade, SHA-256 `token_hash` only), strict PostgreSQL URL validation (`asyncpg`, rejecting SQLite fallbacks and failing closed with `HTTP 503` when PostgreSQL is unconfigured or unreachable), and initial Alembic migration (`0001_initial_users_and_sessions`).
  - **Argon2id Passwords, HttpOnly Cookie Sessions & CSRF ([backend/app/auth/](./backend/app/auth/), [backend/app/api/auth_routes.py](./backend/app/api/auth_routes.py)):** Added `POST /auth/register`, `POST /auth/login`, `POST /auth/logout`, and `GET /auth/me` with `argon2-cffi` password hashing (`asyncio.to_thread`), multi-word passphrase support (`10..128` chars), opaque `secrets.token_urlsafe(32)` cookies (`HttpOnly`, `SameSite=Lax`, `Secure` forced outside local dev/test), explicit `Origin`/`Referer`/`Sec-Fetch-Site` + double-submit `X-CSRF-Token` validation, credentialed CORS without wildcards, and bounded per-process login rate limiting (`HTTP 429` + `Retry-After`).
  - **Protected `/chat` & Session-Aware Frontend ([frontend/src/components/](./frontend/src/components/)):** Protected `POST /chat` via server-validated sessions (blocking unauthenticated Groq quota use and isolating PII from Groq), built `/login` and `/register` pages with show/hide password toggles and validation, and gated `/` with `AuthenticatedChatShell` + `ChatInterface` logout, expired-session redirects, and account-switch state isolation (zero `localStorage` usage).
  - **Verified Live-PostgreSQL & Offline Baseline (Zero Live Groq Calls):** **291 passed, 0 skipped** backend `pytest` tests (including `2` live PostgreSQL 19.0 integration tests on isolated `finance_copilot_test` covering reproducible Alembic migrations, constraints, rollbacks, `ON DELETE CASCADE`, expiration, revocation, and two-account isolation), verified `alembic upgrade head` schema on `finance_copilot`, cross-restart Uvicorn session/account persistence, real-PostgreSQL + mock-AI desktop (`1280x860`) & mobile (`375x812`) browser smoke tests, **28 passed** frontend tests, clean `typecheck` & `next build` (`/` + `/login` + `/register`), exact [shared/contracts/openapi.json](./shared/contracts/openapi.json) parity (`0.6.1`), `pip-audit` & `npm audit` = `0` vulnerabilities, `20/20` valid `pending_human_review` KB docs, `30/30` routing benchmark, `21/21` retrieval benchmark (`Hit@3=100%`), and `50`-case offline evaluation (`e2e_eval_offline_20261214_113058Z.{json,md}`, `0` `FAIL`s).
- **Phase 5.0–5.3 Foundations Preserved:** All deterministic financial calculators (`11` currencies), query routing, local BM25 RAG, grounding verification, and unreviewed `pending_human_review` knowledge governance (`20/20` docs) remain intact.
- **Active Free-to-Use V1.0 Roadmap (Subscriptions, Billing & Monetization Removed / Deferred Indefinitely):**
  - **Phase 6.1 (Completed & Verified Against PostgreSQL 19.0):** Database, registration, login and authentication.
  - **Phase 6.2 (Next — Planned):** Financial onboarding, saved profiles, persistent conversations and personalization.
  - **Phase 6.3 (Planned):** Basic dashboard, UI polish and final integration testing.
  - **Phase 7 (Planned):** Deployment and final product verification.

---

## Prerequisites

- **Python** 3.11+ (verified on Python 3.14.0)
- **Node.js** 20+ and **npm** 10+ (verified on Node.js v22.17.0 / npm 10.9.2)
- **PostgreSQL** 16+ (optional for offline unit tests; **required** for running the full authenticated backend locally via `DATABASE_URL` and running real PostgreSQL integration tests via `TEST_DATABASE_URL` — see [docs/database_and_auth.md](./docs/database_and_auth.md))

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
#   - PostgreSQL database URL (required for /auth/* and /chat):
#       DATABASE_URL=postgresql+asyncpg://finance_copilot_user:<pw>@localhost:5432/finance_copilot
#   - For live Groq inference: set LLM_PROVIDER=groq, GROQ_API_KEY=<your_key>, GROQ_MODEL=openai/gpt-oss-120b
#   - For offline mock mode:   set LLM_PROVIDER=mock
#   - Optional Phase 4.5 opt-in (both disabled by default to preserve Phase 3.4B behaviour):
#       ENABLE_INTELLIGENT_ROUTING=true
#       ENABLE_KNOWLEDGE_RETRIEVAL=true
#       KNOWLEDGE_RETRIEVAL_POLICY=strict   # or "development_preview" in non-prod local dev only
#   - Optional context caps:   LLM_MAX_HISTORY_TURNS=5, LLM_MAX_CONTEXT_CHARS=8000

# 5. Apply PostgreSQL database migrations (once PostgreSQL is installed & running)
.\.venv\Scripts\alembic.exe upgrade head

# 6. Run all offline backend tests (auth + routing + RAG + tools + finance engine + API + LLM; zero live API calls)
pytest -v

# 7. Start the FastAPI server on http://localhost:8000 (keep `localhost` matching frontend for cookies)
uvicorn app.main:app --reload --host localhost --port 8000
```

Once running, you can verify:
- **Health check (public; shows `llm_connected`, `database_configured`, routing, and RAG status):** `http://localhost:8000/health`
- **Interactive Swagger UI:** `http://localhost:8000/docs`
- **Live OpenAPI JSON:** `http://localhost:8000/openapi.json`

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

Open **http://localhost:3000** in your browser *(use `localhost:3000` with `NEXT_PUBLIC_API_BASE_URL=http://localhost:8000` so SameSite=Lax HttpOnly session cookies stay same-site)*.

---

## Standalone Tools, Benchmarks & Documentation

- **Phase 6.1 Database, Windows PostgreSQL setup, Alembic migrations, Auth/CSRF architecture & debugging guide:** [docs/database_and_auth.md](./docs/database_and_auth.md)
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
