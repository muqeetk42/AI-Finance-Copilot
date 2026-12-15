# Finance Copilot V1.0

Finance Copilot is a free-to-use, reliability-first **AI financial education assistant and personal finance workspace** combining deterministic Python `Decimal` financial calculators, PostgreSQL-backed user accounts, a personal Financial Dashboard, persistent conversations, opt-in scoped personalization, local BM25 RAG with strict governance, and PostgreSQL-backed shared API quota protection.

> **Financial Education & Safety Disclaimer:** Finance Copilot is an experimental financial education assistant. Responses are strictly for general educational purposes and do **not** constitute personalized financial, investment, tax, or legal advice. Deterministic financial calculator outputs are strictly separated from AI-generated explanations, and passing automated verification checks does not certify universal factual accuracy or current legal/tax validity. Always verify important decisions with official guidance or a licensed professional.

---

## Release Status (End of Phase 7 — V1.0 Completion)

| Readiness Stage | Status | Summary |
| --- | --- | --- |
| **Locally Verified V1.0 Application** | **Achieved** | Verified locally against PostgreSQL 19 (`306` backend tests, `49` frontend unit/component tests, clean Next.js `16.5.1` build, `0` `npm`/`pip-audit` CVEs, offline benchmarks, browser verification, and `13/16` controlled live Groq evaluation). |
| **Deployment-Ready Configuration** | **Achieved** | Fail-closed production startup validation, TLS `sslmode=require` normalization, same-origin Next.js `/api` proxy support, PostgreSQL shared quotas & concurrency leases (`0003_shared_quota_and_limits`), account export/deletion, `render.yaml`, and [docs/deployment_guide.md](./docs/deployment_guide.md). |
| **Hosted Controlled Demonstration** | **Pending Owner Provisioning** | Ready to deploy on free-tier **Vercel Hobby + Render Free + Neon Free PostgreSQL** once the project owner creates/authorizes external accounts and sets secrets. |
| **Unrestricted Public Production** | **Blocked by Intentional V1.0 Boundaries** | Requires human review/approval of knowledge documents (`FC-012`), transactional email verification/password recovery, automated multi-day PostgreSQL backups, and hosted smoke verification. |

---

## Key Features

- **Five Deterministic Exact-`Decimal` Financial Calculators** (`64`-digit internal precision, `ROUND_HALF_UP`, zero floating-point drift):
  - Compound Interest (`calculate_compound_interest`)
  - Recurring Investment / SIP (`calculate_recurring_investment`)
  - Amortizing Loan EMI (`calculate_loan_emi`)
  - Emergency Fund Sizing & Funding Gap (`calculate_emergency_fund`)
  - Savings Goal & Upward-Rounded Required Contribution (`calculate_savings_goal`)
- **Structured 11-Currency Engine:** Exact ISO minor-unit validation (`0` dp JPY/KRW, `2` dp USD/INR/EUR/GBP/CAD/AUD/CNY, `3` dp KWD/BHD), Indian lakh/crore notation support, strict ambiguity preservation (`$` / `¥` never silently assumed), and currency-drift verification.
- **Deterministic Financial Dashboard (`GET /dashboard`):** Exact `Decimal` monthly income, non-overlapping outgoings breakdown (essential, other, separate debt payments), surplus/deficit snapshot, lightweight accessible SVG cash-flow visualization, multi-currency goal progress bars, recent conversations, and honest empty states (`NULL` unknown never fabricated as `0`).
- **Secure Multi-User Accounts & Privacy Controls:**
  - Argon2id password hashing (`argon2-cffi`, worker-thread offloaded), 256-bit opaque `HttpOnly` cookie sessions (SHA-256 hashed in PostgreSQL), Origin + double-submit `X-CSRF-Token`, optional `ALLOW_PUBLIC_REGISTRATION=false` controlled-demo gate.
  - Self-service **Export My Data (JSON)** (`GET /account/export`, strictly excluding password hashes & session digests) and reauthenticated **Delete Account Permanently** (`POST /account/delete`, Argon2id password check + `"DELETE MY ACCOUNT"` confirmation cascading all user-owned PostgreSQL records).
- **Persistent Conversations & Opt-In Scoped Personalization:** 3-phase transaction discipline (zero DB transactions held open during AI inference), single-flight deduplication for concurrent duplicate `client_request_id` requests, structured restoration of calculation cards/citations/notices, and explicit opt-in consent injecting only minimal non-PII topic-relevant profile fields.
- **PostgreSQL-Backed Shared Quota Protection (`FC-016`):** Atomic per-user & application-wide hourly/daily inference limits, crash-safe bounded concurrency leases, and shared auth rate limiting persisting across worker restarts with `HTTP 429` + `Retry-After` (no Redis required).
- **Charcoal-Black & Champagne-Gold UI/UX:** Responsive desktop (`1280x860`) and mobile (`375x812`) workspace with safe `*italic*`, `**bold**`, and inline `[S#]` citation rendering without arbitrary HTML injection.

---

## Application Screenshots (Fictional Demo Data Only)

| Login (`1280x860`) | Financial Dashboard (`1280x860`) |
| :---: | :---: |
| ![Login Page](./docs/screenshots/01-login-desktop.png) | ![Financial Dashboard](./docs/screenshots/02-dashboard-desktop.png) |

| AI Chat with Calculation Card & Citations | Profile, Goals & Account Settings | Mobile View (`375x812`) |
| :---: | :---: | :---: |
| ![AI Chat](./docs/screenshots/03-ai-chat-desktop.png) | ![Profile and Goals Modal](./docs/screenshots/04-profile-goals-modal.png) | ![Mobile Dashboard and Chat](./docs/screenshots/05-mobile-view.png) |

---

## Technology Stack

- **Frontend:** Next.js `16.5.1` (App Router, Turbopack), React `19`, TypeScript `5`, CSS Modules (Charcoal-Black & Champagne-Gold design tokens), Node built-in test runner + Vitest `5` & React Testing Library.
- **Backend:** FastAPI, Python `3.14` (compatible with `3.11+`), Pydantic v2, SQLAlchemy `2.1` Async ORM, `asyncpg`, Alembic, Argon2id (`argon2-cffi`), Uvicorn.
- **Database:** PostgreSQL `19` (compatible with `16+`), exact `NUMERIC(18, 3)` monetary columns, `JSONB` structured response metadata.
- **AI Inference & Retrieval:** Groq API (`openai/gpt-oss-120b`, `max_retries=0`, `reasoning_effort=low`, `include_reasoning=false`) behind a swappable `BaseLLMProvider` interface (`groq` / offline `mock`), plus local metadata-first BM25 RAG (`backend/app/knowledge/`).

---

## Architecture & Core Flows

### System Architecture

```text
Browser (Desktop / Mobile)
   │  HTTPS + HttpOnly Cookie (fc_session) + X-CSRF-Token
   ▼
Next.js 16 Frontend (/, /login, /register)
   │  Local: http://localhost:8000  |  Prod: same-origin /api/* rewrite
   ▼
FastAPI Backend (app/main.py)
   ├── Auth & CSRF Layer ──────► PostgreSQL (`users`, `user_sessions`, `rate_limit_counters`)
   ├── Profile / Goals / Dash ─► PostgreSQL (`financial_profiles`, `financial_goals`)
   ├── Account Privacy ────────► GET /account/export · POST /account/delete (cascade)
   └── Chat Orchestration ─────► Single-Flight Deduplication + 3-Phase Tx (`conversations`, `messages`)
          │
          ├── 1. Deterministic FinancialQueryRouter (zero-inference clarifications / refusals)
          ├── 2. QuotaEnforcedLLMProvider ──► PostgreSQL (`rate_limit_counters`, `llm_concurrency_leases`)
          │        └── Groq API (`openai/gpt-oss-120b`, 0 auto-retries, <= 2 calls/turn)
          ├── 3. Deterministic Decimal ToolDispatcher + Input & Explanation Verifiers
          └── 4. Local BM25 RAG + Citation & Runtime Grounding Verifiers (`strict` default)
```

### Database Schema Summary (`8` Tables Across Alembic `0001` -> `0003`)

1. **`users` (`0001`):** UUID PK, normalized unique `email`, Argon2id `password_hash`, `display_name`, `is_active`, UTC timestamps.
2. **`user_sessions` (`0001`):** UUID PK, `user_id` FK (`ON DELETE CASCADE`), unique SHA-256 `token_hash` (raw tokens never stored), `expires_at`, `revoked_at`.
3. **`financial_profiles` (`0002`):** 1:1 `user_id` PK/FK (`ON DELETE CASCADE`), optional `preferred_currency`, `country_or_jurisdiction`, exact `NUMERIC(18, 3)` cash-flow columns (`NULL` = unknown), `risk_preference`, explicit opt-in `personalization_enabled`.
4. **`financial_goals` (`0002`):** Multi-goal table (`user_id` FK `ON DELETE CASCADE`), exact `NUMERIC(18, 3)` `target_amount` and nullable `current_saved_amount`, `currency`, `target_date`, `status`.
5. **`conversations` (`0002`):** Server-owned threads (`user_id` FK `ON DELETE CASCADE`), `title`, timestamps.
6. **`messages` (`0002`):** Ordered turns (`conversation_id` FK `ON DELETE CASCADE`), `(conversation_id, sequence_number)` unique ordering, `JSONB` `metadata_json`, partial unique idempotency index on `(conversation_id, role, client_request_id)`.
7. **`rate_limit_counters` (`0003`):** Atomic PostgreSQL fixed-window counters for shared per-user/global hourly/daily LLM quotas and SHA-256-hashed auth rate limits.
8. **`llm_concurrency_leases` (`0003`):** Short-TTL PostgreSQL leases bounding concurrent upstream LLM dispatches across workers without holding open DB transactions.

### AI Routing, Tool Calling & RAG Verification

- **Deterministic Routing First:** Requests missing required calculator parameters (`clarification_required`), requesting live stock/FX prices (`unsupported_request`), or matching zero human-approved documents under `strict` RAG policy (`insufficient_evidence`) return cleanly with **0 LLM calls**.
- **Bounded 2-Round Tool Calling:** Round 1 extracts structured arguments -> backend validates currency, bounds, and explicit user magnitudes (`input_validation.py`) -> executes exact Python `Decimal` math -> Round 2 synthesizes prose -> `explanation_verifier.py` checks numerical/currency consistency and falls back deterministically (`0` extra LLM calls) if prose contradicts calculator outputs.
- **Metadata-First Local BM25 RAG:** Filters by `review_status`, jurisdiction (`us`/`in`/`jurisdiction_neutral`), and applicability dates (`as_of_date = date.today()`). Production strictly enforces `KNOWLEDGE_RETRIEVAL_POLICY=strict` (`development_preview` is blocked outside local dev/test). Runtime citation & grounding verifiers fall back to verbatim backend excerpts (`evidence_only_fallback`) if citations are fabricated or unsupported numbers appear. All `20/20` real knowledge documents currently remain `pending_human_review` (see [docs/knowledge_human_review_checklist.md](./docs/knowledge_human_review_checklist.md)).

---

## Local Installation & Setup

### Prerequisites
- **Python** `3.11+` (verified on Python `3.14.0`)
- **Node.js** `20+` and **npm** `10+` (verified on Node `v22.17.0` / npm `10.9.2`)
- **PostgreSQL** `16+` (verified on PostgreSQL `19.0` — see [docs/database_and_auth.md](./docs/database_and_auth.md) for Windows setup)

### 1. Create Local PostgreSQL Role & Databases
```sql
CREATE USER finance_copilot_user WITH PASSWORD 'CHANGE_ME_STRONG_LOCAL_PW';
CREATE DATABASE finance_copilot OWNER finance_copilot_user;
CREATE DATABASE finance_copilot_test OWNER finance_copilot_user;
```

### 2. Backend Setup, Migrations & Startup
```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
pip install -r requirements-dev.txt   # optional: pytest, pip-audit

Copy-Item .env.example .env
# Edit backend/.env locally (NEVER commit backend/.env):
#   DATABASE_URL=postgresql+asyncpg://finance_copilot_user:<pw>@localhost:5432/finance_copilot
#   TEST_DATABASE_URL=postgresql+asyncpg://finance_copilot_user:<pw>@localhost:5432/finance_copilot_test
#   LLM_PROVIDER=groq   # or "mock" for zero-quota offline development
#   GROQ_API_KEY=<your_groq_api_key>

.\.venv\Scripts\alembic.exe upgrade head
uvicorn app.main:app --reload --host localhost --port 8000
```

### 3. Frontend Setup & Startup
```powershell
cd frontend
npm install
Copy-Item .env.example .env.local -Force
npm run dev
```
Open **`http://localhost:3000`** *(keep both frontend and backend on `localhost` so `SameSite=Lax` HttpOnly cookies stay same-site)*.

---

## Testing & Verification Commands

```powershell
# 1. Full backend pytest suite (includes isolated PostgreSQL finance_copilot_test & OpenAPI 1.0.0 parity)
.\backend\.venv\Scripts\python.exe -m pytest backend\tests -q

# 2. Frontend unit tests, isolated Vitest React component tests, typecheck, and production build
npm --prefix frontend run typecheck
npm --prefix frontend test
npm --prefix frontend run build

# 3. Knowledge base integrity, deterministic routing, BM25 retrieval, and 50-case offline E2E eval (0 Groq calls)
.\backend\.venv\Scripts\python.exe .\backend\scripts\validate_knowledge_base.py --as-of 2026-12-12
.\backend\.venv\Scripts\python.exe .\backend\scripts\test_query_routing.py
.\backend\.venv\Scripts\python.exe .\backend\scripts\test_knowledge_retrieval.py
.\backend\.venv\Scripts\python.exe .\backend\evaluations\run_e2e_evaluation.py --mode offline --no-save

# 4. Dependency security audits
.\backend\.venv\Scripts\pip-audit.exe
.\backend\.venv\Scripts\pip-audit.exe -r backend\requirements.txt
npm --prefix frontend audit

# 5. Controlled Phase 7 live Groq evaluation (isolated finance_copilot_test, strict policy, hard max 16 attempts)
.\backend\.venv\Scripts\python.exe .\backend\evaluations\run_phase7_live_eval.py
```

---

## Actual Verified Test & Evaluation Results (Phase 7)

| Verification Suite | Observed Result | Notes |
| --- | --- | --- |
| **Backend `pytest` Suite** | **`306 passed, 0 failed, 0 skipped`** (`1` harmless third-party Starlette warning) | Includes real PostgreSQL 19 `finance_copilot_test` migrations (`0001 -> 0003`), shared quotas, concurrency leases, export/deletion cascade, and OpenAPI `1.0.0` parity. |
| **Frontend Tests (`npm test`)** | **`49 passed, 0 failed, 0 skipped`** | `37` Node unit tests + `12` isolated Vitest/React Testing Library component tests (`isolate: true`). |
| **TypeScript & Next.js Build** | **PASS (`0` errors)** | `tsc --noEmit`, `tsc -p tsconfig.test.json --noEmit`, `next build` (`16.5.1` Turbopack). |
| **Security Vulnerability Audits** | **`0` vulnerabilities** | `npm audit`, `pip-audit` (`.venv`), and `pip-audit -r backend/requirements.txt`. |
| **Offline AI Benchmarks (`0` Groq calls)** | **PASS** | `20/20` valid `pending_human_review` KB docs, `30/30` routing (`100%`), `21/21` retrieval (`Hit@3=100%`), `50/50` offline integrated eval (`36` mocked, `14` zero-inference). |
| **Controlled Phase 7 Live Groq Eval** (`openai/gpt-oss-120b`, strict policy) | **`13 / 16` cumulative attempts**, `10` confirmed completions, `15,830` total tokens, `0` auto-retries | `4/4` zero-inference cases PASS; `5` live model intelligence scenarios PASS (INR lakh EMI, USD recurring investment, savings-goal upward rounding, consented personalized emergency fund, short-term tuition safety); `1` combined calculation + strict RAG abstention verified as `DETERMINISTIC_FALLBACK`; `3` upstream errors recorded honestly (`2` empty-response `502`s on `₹` glyph prompt + `1` `429` before 35s TPM pacing). |

---

## Deployment & Project Documentation

- **Free-Tier Deployment & Hosting Guide (Vercel Hobby + Render Free + Neon Free PostgreSQL):** [docs/deployment_guide.md](./docs/deployment_guide.md) & [render.yaml](./render.yaml)
- **Phase 7 Deployment Readiness Checklist:** [docs/phase7_deployment_checklist.md](./docs/phase7_deployment_checklist.md)
- **20-Document Knowledge Human-Review Checklist (`FC-012`):** [docs/knowledge_human_review_checklist.md](./docs/knowledge_human_review_checklist.md)
- **Database, Auth, Profiles, Conversations & Dashboard Guide:** [docs/database_and_auth.md](./docs/database_and_auth.md)
- **Independent Code Review Remediation Tracker (`FC-001`–`FC-026`):** [docs/remediation_tracker.md](./docs/remediation_tracker.md)
- **Authoritative Knowledge Base & RAG Architecture:** [docs/knowledge_base.md](./docs/knowledge_base.md)
- **Financial Calculators Reference:** [docs/financial_calculators.md](./docs/financial_calculators.md)
- **Engineering Decision Log:** [AI_log.md](./AI_log.md)

---

## Privacy, Resource Usage & Known Limitations

- **Privacy & External Processing:** Account profiles, optional financial figures, goals, and saved conversations are stored in PostgreSQL. When AI chat runs, prompts, bounded recent turns, and (only with explicit opt-in consent) minimal relevant non-PII profile/goal values are sent to Groq. Account emails, password hashes, and session cookies are never sent to Groq or stored in `localStorage`. Local account deletion removes active PostgreSQL records immediately, while host backups follow backup retention cycles and external provider logs are governed by the provider's own policies.
- **Shared Quota Scope:** PostgreSQL counters enforce Finance Copilot's own per-user and shared application dispatches atomically across restarts and workers, but cannot observe external usage if another application shares the same Groq API key.
- **Known V1.0 Limitations:**
  - All `20/20` real knowledge documents remain `pending_human_review` (`FC-012`) pending manual human sign-off; under production `strict` mode, RAG abstains safely until documents are reviewed and approved.
  - Deterministic runtime grounding and explanation verifiers do not certify complete semantic entailment across arbitrary free-form prose (`FC-004`).
  - No email verification, password-reset email delivery, MFA, bank integrations, live market quotes, or paid billing features are included in V1.0 (use `ALLOW_PUBLIC_REGISTRATION=false` and fictional accounts for controlled portfolio demonstrations).
  - Under Groq Free Tier's `8,000 TPM` window, rapid consecutive 2-round tool calculations can trigger upstream HTTP `429` responses (handled cleanly with `Retry-After` guidance and zero automatic retries).
