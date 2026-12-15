# Database, Authentication, Profiles, Conversations, Dashboard & Quota Guide (Phases 6.1–7)

This document describes Finance Copilot's PostgreSQL persistence architecture across Phases 6.1–7: individual user accounts, session & CSRF security, financial profiles and goals, persistent server-owned conversations, single-flight concurrency deduplication, deterministic dashboard aggregation (`GET /dashboard`), PostgreSQL-backed shared API quotas & auth rate limits (`0003_shared_quota_and_limits`), self-service account export/deletion, Windows local setup instructions, and debugging workflows.

---

## 1. Architecture Overview & Scope (V1.0 Free-to-Use Foundation)

- **Relational Database:** PostgreSQL (`PostgreSQL 19` verified locally) using SQLAlchemy 2.x async (`sqlalchemy[asyncio]` + `asyncpg`, with automatic `sslmode=require` TLS translation for hosted Neon/Supabase/Render URLs) and Alembic async migrations (`backend/alembic/`).
- **Schema Scope (8 Application Tables Across `0001`, `0002` & `0003`):**
  1. `users` (`0001`): `id` (`UUID` PK), `email` (`VARCHAR(320)`, normalized lowercase, `UNIQUE`, indexed), `password_hash` (`VARCHAR(512)` Argon2id PHC string), `display_name` (`VARCHAR(100)`), `is_active` (`BOOLEAN`), `created_at` / `updated_at` (`TIMESTAMPTZ`).
  2. `user_sessions` (`0001`): `id` (`UUID` PK), `user_id` (`UUID` FK -> `users.id ON DELETE CASCADE`, indexed), `token_hash` (`VARCHAR(64)` SHA-256 digest, `UNIQUE`, indexed), `created_at` / `expires_at` (`TIMESTAMPTZ`), `revoked_at` (`TIMESTAMPTZ`, nullable).
  3. `financial_profiles` (`0002`): One-to-one with `users` (`user_id` unique FK -> `users.id ON DELETE CASCADE`), optional `preferred_currency` (`VARCHAR(3)`), `country_or_jurisdiction` (`VARCHAR(64)`), exact `NUMERIC(18, 3)` optional monetary fields (`monthly_income`, `monthly_essential_expenses`, `monthly_other_expenses`, `monthly_debt_payments`, `existing_liquid_savings`), `risk_preference` (`VARCHAR(32)`), `personalization_enabled` (`BOOLEAN`, explicit opt-in default `FALSE`), `onboarding_status`, and `created_at` / `updated_at`. Unset monetary columns remain SQL `NULL` (unknown), never defaulting to `0`.
  4. `financial_goals` (`0002`): Multi-goal child table (`user_id` FK -> `users.id ON DELETE CASCADE`), `name`, `category`, `target_amount` & `current_saved_amount` (`NUMERIC(18, 3)`), `currency`, optional `target_date` (`DATE`), `status`, and timestamps.
  5. `conversations` (`0002`): Server-owned chat threads (`user_id` FK -> `users.id ON DELETE CASCADE`), `title`, and timestamps.
  6. `messages` (`0002`): Ordered transcript messages (`conversation_id` FK -> `conversations.id ON DELETE CASCADE`), `role`, `content`, `metadata_json` (`JSONB` storing calculation cards, cited sources, notices, and personalization metadata), `status`, `sequence_number` (unique per conversation), partial unique idempotency index on `(conversation_id, role, client_request_id) WHERE client_request_id IS NOT NULL`, and `created_at`.
  7. `rate_limit_counters` (`0003`): Atomic fixed-window PostgreSQL counters (`bucket_key` PK, `scope`, `window_start`, `window_expires_at`, `hit_count`, `updated_at`) backing per-user & shared application hourly/daily LLM quotas and SHA-256-hashed auth rate limits across restarts and workers (`FC-016`).
  8. `llm_concurrency_leases` (`0003`): Short-TTL leases (`id`, `user_id`, `created_at`, `expires_at`) acquired before each upstream LLM dispatch and released in `finally` to bound simultaneous inference without holding open DB transactions.
- **Account Privacy Controls (Phase 7):**
  - `GET /account/export`: Exports the authenticated user's account metadata, financial profile, goals, and conversations with messages as JSON (`Cache-Control: no-store`), strictly omitting `password_hash`, `user_sessions`, and `token_hash`.
  - `POST /account/delete`: Requires active session, Origin + `X-CSRF-Token`, explicit `"DELETE MY ACCOUNT"` confirmation, and Argon2id password reauthentication; revokes sessions and deletes the `users` row atomically (`ON DELETE CASCADE` removes all owned records; safe during concurrent in-flight chat turns).
- **Personalization & Privacy Guarantees:**
  - `build_personalization_plan()` selects only topic-relevant fields when `personalization_enabled=true` (separate `monthly_debt_payments` prevents double-counting expenses; explicit current-prompt inputs override saved values without mutating stored profile rows; incompatible currencies trigger a deterministic clarification with `0` LLM calls).
  - Conversations use 3-phase persistence (`prepare_turn` -> external inference with no DB transaction open -> `persist_completed_exchange` with `FOR UPDATE` + `begin_nested()` savepoint) and filter incomplete turns via `extract_authoritative_completed_history()`.
  - Every private query scopes by authenticated server-side `user_id` (`404` on unknown or cross-user UUIDs); emails, password hashes, tokens, and internal UUIDs are never sent to Groq or shared BM25 RAG queries.
- **Strict Separation:** Database ORM models, schemas, and persistence services (`backend/app/db/`, `backend/app/auth/`, `backend/app/services/profile_service.py`, `backend/app/services/conversation_service.py`) are separated cleanly from financial calculators, query routing, and the local financial knowledge base.
- **Fail-Closed Guarantee:** Missing `DATABASE_URL`, non-PostgreSQL schemes (e.g., `sqlite://`), or unreachable PostgreSQL instances **never** fall back silently to SQLite or temporary in-memory storage at runtime; protected/auth routes fail closed cleanly with `HTTP 503`.

---

## 2. Windows PostgreSQL Setup Instructions

> **Verified Local PostgreSQL Baseline (`2026-12-15`):** Verified locally against **PostgreSQL 19.0** (`C:\Program Files\PostgreSQL\19\bin`, Windows service `postgresql-x64-19` Running, `localhost:5432` accepting connections) using least-privilege non-superuser role `finance_copilot_user` (`NOSUPERUSER NOCREATEDB NOCREATEROLE`) and separate databases `finance_copilot` (application DB) and `finance_copilot_test` (isolated test DB). If setting up a fresh Windows machine, follow Steps 1–2 below.

### Step 1: Install PostgreSQL on Windows
Install PostgreSQL 17 (or 16+) using either Windows Package Manager or the official EnterpriseDB installer:

```powershell
# Option A: Windows Package Manager (run PowerShell as Administrator if prompted)
winget install --id PostgreSQL.PostgreSQL.17 -e

# Verify installation after reopening PowerShell (add PostgreSQL bin to PATH if needed)
psql --version
```

*(Option B: Download the official Windows installer from https://www.postgresql.org/download/windows/, keep port `5432`, and note your `postgres` superuser password.)*

### Step 2: Create Dedicated Application & Isolated Test Databases
Open PowerShell, add PostgreSQL's `bin` folder if `psql` is not on PATH (typically `C:\Program Files\PostgreSQL\17\bin`), and create a non-superuser role plus two separate databases (`finance_copilot` for local app runs and `finance_copilot_test` for destructive Alembic/PostgreSQL integration tests):

```powershell
# Connect as postgres superuser (prompts for postgres password)
psql -U postgres -h localhost -p 5432
```

Inside `psql`, run (replace `CHANGE_ME_STRONG_LOCAL_PW` with your own local password):

```sql
CREATE USER finance_copilot_user WITH PASSWORD 'CHANGE_ME_STRONG_LOCAL_PW';

CREATE DATABASE finance_copilot OWNER finance_copilot_user;
CREATE DATABASE finance_copilot_test OWNER finance_copilot_user;

\q
```

---

## 3. Required Environment Variables

### Backend (`backend/.env` — never commit to Git)
Copy `backend/.env.example` to `backend/.env` and configure:

```ini
APP_ENV=development
APP_HOST=localhost
APP_PORT=8000
CORS_ORIGINS=http://localhost:3000,http://127.0.0.1:3000

DATABASE_URL=postgresql+asyncpg://finance_copilot_user:CHANGE_ME_STRONG_LOCAL_PW@localhost:5432/finance_copilot
DB_POOL_SIZE=5
DB_MAX_OVERFLOW=10
DB_CONNECT_TIMEOUT_SECONDS=5

AUTH_SESSION_TTL_HOURS=24
AUTH_COOKIE_NAME=fc_session
AUTH_CSRF_COOKIE_NAME=fc_csrf
AUTH_COOKIE_SAMESITE=lax
# Insecure HTTP cookies are permitted ONLY when APP_ENV is local dev/test.
# Staging, production, and unknown environments ALWAYS force Secure=true.
AUTH_ALLOW_INSECURE_HTTP_COOKIES=true
AUTH_LOGIN_RATE_LIMIT_MAX_ATTEMPTS=10
AUTH_LOGIN_RATE_LIMIT_WINDOW_SECONDS=300
```

### Frontend (`frontend/.env.local` — never commit to Git)
Copy `frontend/.env.example` to `frontend/.env.local`:

```ini
NEXT_PUBLIC_API_BASE_URL=http://localhost:8000
```

> **Same-Site Hostname Requirement:** Always run the browser on `http://localhost:3000` with `NEXT_PUBLIC_API_BASE_URL=http://localhost:8000` (or `127.0.0.1` for both). Browsers treat `localhost` and `127.0.0.1` as different sites under `SameSite=Lax`, which would block cookie persistence if mismatched.

---

## 4. Database Migrations & Real-DB Tests

Run commands from `backend/` using the virtual environment:

```powershell
cd backend

# Check current migration status
.\.venv\Scripts\alembic.exe current

# Apply all Alembic migrations (`0001_initial_users_and_sessions` -> `0002_profiles_and_conversations`)
.\.venv\Scripts\alembic.exe upgrade head

# View migration history
.\.venv\Scripts\alembic.exe history

# Roll back cleanly if testing downgrade behavior on an isolated DB
.\.venv\Scripts\alembic.exe downgrade base
```

To run the real PostgreSQL integration test suite against the isolated `finance_copilot_test` database (never point `TEST_DATABASE_URL` at your development or user database):

```powershell
$env:TEST_DATABASE_URL="postgresql+asyncpg://finance_copilot_user:CHANGE_ME_STRONG_LOCAL_PW@localhost:5432/finance_copilot_test"
.\backend\.venv\Scripts\python.exe -m pytest backend\tests\test_db_postgres_integration.py backend\tests\test_phase62_postgres_persistence.py -v
```

---

## 5. Starting Backend & Frontend Locally

1. **Backend (Terminal 1):**
   ```powershell
   cd backend
   .\.venv\Scripts\uvicorn.exe app.main:app --reload --host localhost --port 8000
   ```
2. **Frontend (Terminal 2):**
   ```powershell
   cd frontend
   npm run dev
   ```
3. Visit **`http://localhost:3000`** in your browser:
   - Unauthenticated visitors redirect cleanly to `/login`.
   - New users can register at `/register` and immediately enter the chat workspace.
   - `backend/scripts/run_mock_browser_eval_server.py` starts a zero-Groq-quota offline mock server backed by an isolated in-memory test repository for frontend smoke testing when PostgreSQL is not running.

---

## 6. Security Design: Passwords, Sessions, CSRF & Isolation

- **Passwords (`backend/app/auth/passwords.py`):**
  - Hashed with **Argon2id** (`argon2-cffi`, `time_cost=3`, `memory_cost=65536`, `parallelism=4`) offloaded via `asyncio.to_thread` so FastAPI's async loop never blocks.
  - Enforces `10..128` characters (blank/whitespace-only rejected) while allowing multi-word passphrases and Unicode without rigid character-class quotas.
  - Plaintext passwords and Argon2id hashes are never logged or returned in API responses (`AuthUserResponse`).
  - Failed logins run a dummy Argon2id check when an email does not exist or is inactive, returning an identical generic `"Invalid email or password."` (`HTTP 401`).
- **Sessions (`backend/app/auth/tokens.py`, `backend/app/auth/service.py`):**
  - Generates 256-bit cryptographically random tokens (`secrets.token_urlsafe(32)`).
  - Stores **only** the hex `SHA-256` digest in `user_sessions.token_hash`.
  - Delivered via `HttpOnly`, `SameSite=Lax`, `Path=/` cookie (`fc_session`); `Secure=True` is enforced automatically whenever `APP_ENV` is outside the local dev/test allowlist.
  - `POST /auth/logout` sets `revoked_at` in the database and clears cookies; expired, revoked, missing, invalid, or inactive-user sessions all fail with `HTTP 401`.
- **CSRF & Origin Defense (`backend/app/auth/csrf.py`, `backend/app/main.py`):**
  - CORS uses `allow_credentials=True` with strictly validated exact origins (no wildcards).
  - State-changing auth routes (`POST /auth/register`, `POST /auth/login`) verify `Origin`, `Referer`, and `Sec-Fetch-Site` against `allowed_cors_origins`.
  - Authenticated state-changing routes (`POST /chat`, `POST /auth/logout`) require BOTH origin validation AND double-submit `X-CSRF-Token` matching the `fc_csrf` cookie via constant-time `hmac.compare_digest`.
- **Groq Quota & User Data Isolation (`backend/app/api/routes.py`):**
  - `POST /chat` requires a valid server-side session before touching `ChatService` or Groq.
  - Identity is resolved strictly from the session cookie (`current_user.id`); extra fields like client-supplied `user_id` fail with `HTTP 422`.
  - Account emails, password hashes, and session cookies are never sent to `ChatService` or Groq.
  - Frontend never stores passwords, session tokens, or account data in `localStorage` or `sessionStorage`; `AuthenticatedChatShell` keys `ChatInterface` by `user.id` and clears/aborts chat state on logout, session expiry (`401`), or account switch.

---

## 7. Inspecting Local PostgreSQL Tables

```powershell
psql -U finance_copilot_user -d finance_copilot -h localhost
```

```sql
-- List tables and verify alembic_version
\dt
SELECT * FROM alembic_version;

-- Inspect registered accounts (password_hash omitted for safety)
SELECT id, email, display_name, is_active, created_at FROM users ORDER BY created_at DESC;

-- Inspect active vs. revoked sessions (hashes only, never raw tokens)
SELECT id, user_id, left(token_hash, 12) AS token_prefix, created_at, expires_at, revoked_at
FROM user_sessions
ORDER BY created_at DESC;

SELECT user_id, preferred_currency, explicit_jurisdiction, monthly_income, monthly_essential_expenses,
       monthly_other_expenses, monthly_debt_payments, existing_liquid_savings, personalization_enabled
FROM financial_profiles;

SELECT id, user_id, goal_name, goal_category, target_amount, current_saved_amount, currency, goal_status
FROM financial_goals
ORDER BY updated_at DESC;

SELECT c.id, c.user_id, c.title, COUNT(m.id) AS message_count
FROM conversations c
LEFT JOIN messages m ON m.conversation_id = c.id
GROUP BY c.id
ORDER BY c.updated_at DESC;
```

---

## 8. Debugging & Remaining Public Deployment Limitations

- **Common Debugging Checks:**
  - `HTTP 503 Authentication database is unavailable`: Verify PostgreSQL Windows service is running (`Get-Service *postgres*`), `DATABASE_URL` in `backend/.env` matches your database/credentials, and `alembic upgrade head` has been applied.
  - `HTTP 401` right after login in local browser: Verify frontend (`localhost:3000`) and `NEXT_PUBLIC_API_BASE_URL` (`http://localhost:8000`) use matching hostnames (`localhost` with `localhost`, not `localhost` + `127.0.0.1`).
  - `HTTP 403 Security Policy Rejected`: Confirm browser origin is in `CORS_ORIGINS` and requests include `credentials: "include"` plus `X-CSRF-Token`.
  - `HTTP 429 Too many authentication attempts`: Wait `Retry-After` seconds before retrying sign-in/sign-up.
- **Documented V1.0 Limitations Before Unrestricted Public Launch:**
  - No email verification, password-reset email delivery, MFA, or social login yet (set `ALLOW_PUBLIC_REGISTRATION=false` for controlled portfolio demonstrations).
  - Application-local PostgreSQL quota counters (`FC-016` resolved for Finance Copilot) cannot observe external API calls if another application shares the same Groq API key.
  - All `20` financial knowledge documents remain `pending_human_review` (`FC-012`) pending manual domain review (see `docs/knowledge_human_review_checklist.md`).
  - Local PostgreSQL binaries (`C:\Program Files\PostgreSQL\19\bin`) may need to be added manually to Windows `PATH` when invoking `psql` directly without its full executable path.
