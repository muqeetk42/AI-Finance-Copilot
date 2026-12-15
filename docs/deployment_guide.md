# Finance Copilot V1.0 — Free-Tier Deployment & Hosting Guide

This guide documents verified free-tier hosting options, production configuration, database migration & backup procedures, and post-deployment smoke tests for launching Finance Copilot V1.0 as a free-to-use portfolio demonstration.

> **Current Hosting Status:** Finance Copilot V1.0 is **locally verified and deployment-ready in code**, and has **not** yet been published to external cloud infrastructure. Per project policy, no external accounts, cloud resources, or billing commitments are created without explicit owner action.

---

## 1. Verified Free-Tier Hosting Comparison (Researched 2026)

| Component | Recommended Free Option | Verified Current Free-Tier Terms & Constraints | Alternatives & Caveats |
| --- | --- | --- | --- |
| **Frontend (Next.js 16 / Node 22)** | **Vercel Hobby** | **Strict non-commercial / personal portfolio use only.** No credit card or overage billing (pauses if limits exceeded). Includes 100 GB bandwidth/mo, 1M CDN requests/mo, 1M function invocations/mo, 4 active CPU-hours/mo, 100 deployments/day. | **Cloudflare Pages / Netlify Free** (good alternatives, though Next.js 16 App Router rewrites work most natively on Vercel). |
| **Backend (FastAPI / Python 3.13–3.14)** | **Render Free Web Service** | **No credit card strictly required to start** (anti-abuse card verification may appear in some flows; suspends on exhaustion instead of overage billing). Supports Python 3.13 & 3.14 (`PYTHON_VERSION=3.14.0`). **Limits:** 750 free instance hours/month, 512 MB RAM, ephemeral filesystem, **spins down after 15 min idle (~50–60s cold start)**. | Any single-container free PaaS works because Finance Copilot is completely stateless (all sessions, profiles, chats, and quotas live in PostgreSQL). |
| **PostgreSQL Database** | **Neon Free Tier** | **No credit card required; no 30-day DB expiration.** 1 GB storage/project, 100 CU-hours/mo, scale-to-zero after 5 min idle (sub-second wake-up), TLS (`sslmode=require`) enforced, **6-hour Point-in-Time Recovery (PITR) + 1 manual snapshot** (no automated daily schedules on Free). | **Avoid Render Free Postgres** (hard 30-day auto-deletion). **Supabase Free** (500 MB DB, no credit card, no auto-backups) pauses after 7 days of inactivity and requires manual resume. |
| **AI Inference** | **Groq Free Tier** (`openai/gpt-oss-120b`) | Free tier rate limits (RPM/RPD/TPM/TPD). Protected by Finance Copilot's PostgreSQL shared hourly/daily limits, bounded concurrency leases, and `LLM_MAX_RETRIES=0`. | Never share the same Groq API key across unrelated apps if relying on Finance Copilot's DB counters for global budget visibility. |

---

## 2. Recommended Same-Origin Production Architecture

```text
Browser (HTTPS)
   │
   ▼  Same-Origin Requests (`https://your-app.vercel.app`)
Next.js 16 Frontend on Vercel Hobby
   ├── Pages: `/`, `/login`, `/register`
   └── Rewrite `/api/:path*` ──(HTTPS server-side proxy via `BACKEND_INTERNAL_URL`)──► FastAPI on Render Free
                                                                                          │
                                                                    ┌─────────────────────┴─────────────────────┐
                                                                    ▼                                           ▼
                                                     Neon Free PostgreSQL (TLS)                       Groq API (HTTPS)
                                                     - users, user_sessions                           - openai/gpt-oss-120b
                                                     - financial_profiles, goals                      - 0 automatic retries
                                                     - conversations, messages                        - non-PII context only
                                                     - rate_limit_counters, llm_concurrency_leases
```

**Why Same-Origin `/api` Proxy Matters:**
Setting `BACKEND_INTERNAL_URL=https://<your-render-service>.onrender.com` (server-only env var on Vercel) and `NEXT_PUBLIC_API_BASE_URL=/api` makes browser cookies (`fc_session` `HttpOnly; Secure; SameSite=Lax`, `fc_csrf`) strictly **first-party / same-origin**, avoiding third-party cookie blocking in Safari/Firefox/Chrome while keeping `Origin` and double-submit `X-CSRF-Token` validation intact.

---

## 3. Production Environment Configuration

### Backend Secrets & Environment Variables (Render Dashboard — NEVER commit)
```ini
APP_ENV=production
PYTHON_VERSION=3.14.0
CORS_ORIGINS=https://your-app.vercel.app
TRUST_PROXY_HEADERS=true

# Neon PostgreSQL connection string using a dedicated least-privilege non-superuser role
# (`sslmode=require` is automatically translated into an asyncpg TLS SSLContext)
DATABASE_URL=postgresql+asyncpg://fc_app_user:<STRONG_PASSWORD>@<NEON_HOST>/finance_copilot?sslmode=require
DB_SSL_MODE=require
DB_POOL_SIZE=3
DB_MAX_OVERFLOW=5
DB_CONNECT_TIMEOUT_SECONDS=10

# Authentication & Controlled Demo Gate
AUTH_SESSION_TTL_HOURS=24
AUTH_COOKIE_NAME=fc_session
AUTH_CSRF_COOKIE_NAME=fc_csrf
AUTH_COOKIE_SAMESITE=lax
AUTH_ALLOW_INSECURE_HTTP_COOKIES=false
AUTH_LOGIN_RATE_LIMIT_MAX_ATTEMPTS=10
AUTH_LOGIN_RATE_LIMIT_WINDOW_SECONDS=300
# Recommended for controlled portfolio demos without email verification / password recovery:
ALLOW_PUBLIC_REGISTRATION=false

# Groq Inference & Strict Governance
LLM_PROVIDER=groq
GROQ_API_KEY=<YOUR_GROQ_KEY>
GROQ_MODEL=openai/gpt-oss-120b
LLM_REASONING_EFFORT=low
LLM_INCLUDE_REASONING=false
LLM_MAX_COMPLETION_TOKENS=1536
LLM_TIMEOUT_SECONDS=25
LLM_MAX_RETRIES=0
ENABLE_FINANCIAL_TOOLS=true
ENABLE_INTELLIGENT_ROUTING=true
ENABLE_KNOWLEDGE_RETRIEVAL=true
KNOWLEDGE_RETRIEVAL_POLICY=strict

# PostgreSQL-Backed Shared Quota Protection (FC-016)
ENABLE_SHARED_QUOTA_ENFORCEMENT=true
QUOTA_USER_HOURLY_INFERENCE_LIMIT=15
QUOTA_USER_DAILY_INFERENCE_LIMIT=40
QUOTA_GLOBAL_HOURLY_INFERENCE_LIMIT=60
QUOTA_GLOBAL_DAILY_INFERENCE_LIMIT=200
QUOTA_MAX_CONCURRENT_INFERENCES=3
QUOTA_MAX_CONCURRENT_PER_USER=1
```

> **Startup Fail-Closed Guarantee:** When `APP_ENV=production`, `ApplicationSettings.validate_production_configuration()` refuses to boot if `DATABASE_URL` is missing/non-PostgreSQL, `CORS_ORIGINS` is empty or contains `localhost`, `LLM_PROVIDER=mock`, `GROQ_API_KEY` is missing/placeholder, `KNOWLEDGE_RETRIEVAL_POLICY != strict`, or `Secure` cookies / shared quota enforcement are disabled. Interactive `/docs`, `/redoc`, and `/openapi.json` are automatically disabled outside local dev/test.

### Frontend Environment Variables (Vercel Dashboard)
```ini
# Server-side rewrite target (NOT exposed to browser bundle)
BACKEND_INTERNAL_URL=https://your-render-service.onrender.com

# Browser-facing same-origin API prefix (never put secrets in NEXT_PUBLIC_*)
NEXT_PUBLIC_API_BASE_URL=/api
NEXT_PUBLIC_MAX_HISTORY_TURNS=5
NEXT_PUBLIC_MAX_CONTEXT_CHARS=8000
```

---

## 4. Hosted Database Provisioning, Migrations & Backup Verification

1. **Create Fresh Database & Least-Privilege Role (Neon Console / `psql`):**
   - Create a fresh `finance_copilot` database (never upload local dev/test user rows or passwords).
   - Create a dedicated non-superuser role (`fc_app_user`) with privileges restricted strictly to `finance_copilot` (`CONNECT`, `CREATE`, `USAGE` on `public`, table/sequence DML/DDL for migrations or separate migration role).
2. **Run Alembic Migration Chain:**
   ```bash
   cd backend
   alembic upgrade head
   alembic current
   # Expected: 0003_shared_quota_and_limits (head)
   ```
   Alembic automatically applies `0001_initial_users_and_sessions` -> `0002_profiles_and_conversations` -> `0003_shared_quota_and_limits` over TLS (`sslmode=require`).
3. **Backup & Isolated Restore Verification (Required Before Real Users):**
   - **Neon Free:** Use Neon's built-in 6-hour PITR + manual snapshot OR run a scheduled local/GitHub-Action `pg_dump --format=custom` to encrypted private storage (since Neon Free lacks automated multi-day backup schedules).
   - **Verify Restore on an Isolated Branch/Database:**
     ```bash
     # Dump production schema + data safely
     pg_dump "$PROD_READONLY_DATABASE_URL" --format=custom --file=fc_backup.dump

     # Restore into an ISOLATED scratch/branch database (NEVER overwrite live DB)
     pg_restore --clean --if-exists --no-owner --dbname="$ISOLATED_RESTORE_TEST_URL" fc_backup.dump

     # Verify row counts & alembic_version match
     psql "$ISOLATED_RESTORE_TEST_URL" -c "SELECT * FROM alembic_version; \dt"
     ```

---

## 5. Post-Deployment Hosted Smoke Checklist

After provisioning Vercel + Render + Neon with your explicit approval, verify:
1. `GET https://<app>/api/health` returns `status: "ok"`, `database_configured: true`, `shared_quota_enabled: true`, `knowledge_retrieval_policy: "strict"`, and `GET /api/docs` returns `404`.
2. Inspect `Set-Cookie` on `POST /api/auth/login` -> verify `HttpOnly; Secure; SameSite=Lax; Path=/`.
3. Confirm unauthenticated `POST /api/chat` and `GET /api/dashboard` return `401`.
4. Confirm missing/mismatched `X-CSRF-Token` or foreign `Origin` returns `403`.
5. Register/sign in with fictional demo credentials, verify Dashboard exact Decimal calculations, AI Chat calculators, conversation persistence across reload, data export (`GET /api/account/export`), and account deletion (`POST /api/account/delete`).
6. Confirm a second fictional account sees zero records from the first account and shared quota returns `429` + `Retry-After` when limits are reached.
