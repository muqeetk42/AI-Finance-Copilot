# Finance Copilot V1.0 — Phase 7 Deployment Readiness Checklist

This checklist tracks all engineering, security, governance, and verification requirements for Finance Copilot V1.0. It clearly distinguishes **Completed in Code / Locally Verified** from **Pending Owner Provisioning / External Action Before Public Release**.

> **Current V1.0 Status (End of Phase 7 — `2026-12-15`):**
> - **Locally Verified & Deployment-Ready in Code:** All `306` backend tests (including real PostgreSQL 19 `finance_copilot_test` migrations `0001 -> 0003`, shared quotas, concurrency leases, export & cascade account deletion), `49` frontend tests (`37` unit + `12` isolated Vitest component tests), clean Next.js `16.5.1` production build, `0` `npm`/`pip-audit` CVEs, OpenAPI `1.0.0` parity, and a `13/16` controlled live Groq evaluation are complete.
> - **External Hosting & Human Governance Boundary:** No external cloud accounts or paid resources have been provisioned without owner approval, and **all `20/20` real knowledge documents remain `pending_human_review`** (zero auto-approvals).

---

## A. Essential Public-Deployment Requirements

| # | Area | Requirement & Acceptance Criteria | Phase 7 Status |
| --- | --- | --- | --- |
| 1 | **Secure Production Environment Config** | `APP_ENV=production`, explicit non-localhost `CORS_ORIGINS`, `KNOWLEDGE_RETRIEVAL_POLICY=strict`, `LLM_INCLUDE_REASONING=false`, `LLM_MAX_RETRIES=0`, `LLM_PROVIDER=groq`, non-placeholder `GROQ_API_KEY` & `DATABASE_URL` via host secrets. | **Completed in code** (`validate_production_configuration()` fails closed; verified in tests). Host secret injection pending owner deployment. |
| 2 | **HTTPS, Secure Cookies & Same-Origin Proxy** | TLS at deployment edge, `Secure=true`, `HttpOnly=true`, `SameSite=Lax`, security headers (`X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy`), same-origin `/api` proxy via `BACKEND_INTERNAL_URL`. | **Completed in code** (`next.config.mjs`, `main.py`). Verify live TLS cookie flags on hosted domain after deployment. |
| 3 | **Production Database Hosting & Migrations** | Managed PostgreSQL (recommended: **Neon Free**), least-privilege app role, TLS (`sslmode=require` normalized for `asyncpg`), `alembic upgrade head` (`0001 -> 0002 -> 0003`). | **Ready in code** (`session.py`, `alembic/env.py`, [docs/deployment_guide.md](./deployment_guide.md)). Provisioning requires owner action. |
| 4 | **Database Backup & Recovery** | Configured backup schedule (or Neon PITR + periodic `pg_dump`) and tested restore into an isolated database before accepting real user data. | **Documented** in [docs/deployment_guide.md](./deployment_guide.md). Requires execution after hosted DB creation. |
| 5 | **Shared Groq Account-Wide Quota Protection (`FC-016`)** | PostgreSQL-backed atomic shared hourly/daily inference counters + short-TTL concurrency leases (`0003_shared_quota_and_limits`, `QuotaEnforcedLLMProvider`) persisting across restarts & workers. | **Resolved & verified on PostgreSQL 19** (`FC-016`). Note: tracks Finance Copilot dispatches only if API key is shared externally. |
| 6 | **Per-User Abuse & Inference Rate Limits (`FC-016`)** | Shared PostgreSQL per-user hourly/daily inference ceilings + `PostgresAuthRateLimiter` on `/auth/*` and `/account/delete` returning `HTTP 429` + `Retry-After`. | **Resolved & verified on PostgreSQL 19** (`FC-016`). |
| 7 | **Account & Data Deletion Controls** | Authenticated `POST /account/delete` requiring CSRF, `"DELETE MY ACCOUNT"` confirmation, and Argon2id password reauth; revokes sessions and cascades `users` -> all owned tables safely even during concurrent chats. | **Completed & verified** (backend PostgreSQL tests, Vitest component tests, live local server). |
| 8 | **User-Data Export & Privacy Controls** | Authenticated `GET /account/export` returning credential-free JSON (profile, goals, conversations; zero password/session hashes) plus concise 6-point UI privacy disclosure. | **Completed & verified** (backend PostgreSQL tests, Vitest component tests, live local server). |
| 9 | **Human Review of Knowledge Sources (`FC-012`)** | Complete 20-document manual review checklist prepared in [docs/knowledge_human_review_checklist.md](./knowledge_human_review_checklist.md) verifying SEC Form N-Q rescission and flagged items. | **Pending human owner sign-off** (`20/20` remain `pending_human_review`; `strict` mode safely abstains until approved). |
| 10 | **Strict Production Knowledge Governance** | `KNOWLEDGE_RETRIEVAL_POLICY=strict` forced in production; `development_preview` blocked outside explicit local allowlist; `ALLOW_PUBLIC_REGISTRATION=false` supported for controlled demos. | **Completed & verified** in offline, PostgreSQL, and live Groq evaluations (`P7-Z4`, `P7-L5`). |
| 11 | **Production Error Handling & Safe Logging** | Sanitized `ErrorResponse`, zero stack traces/credentials/emails/hashes in logs or responses; interactive `/docs`, `/redoc`, `/openapi.json` disabled in production. | **Completed & verified** (`test_phase7_production_quota_and_privacy.py`). |
| 12 | **Remaining Semantic Factual-Grounding Disclosure (`FC-004`)** | Clear UI honesty footers and documentation disclosing that deterministic citation/numeric verification does not certify universal semantic entailment or legal/tax validity. | **Verified in UI & docs (`FC-004`)**. |
| 13 | **Final Controlled Live AI Evaluation** | Executed against `openai/gpt-oss-120b` (`strict` policy, isolated `finance_copilot_test` + shared PostgreSQL quota, `0` retries) within hard `16`-attempt budget (`13/16` used). | **Completed locally** (`phase7_live_eval_20261215_133613Z.{json,md}`). Repeat minimal hosted smoke test if deployed. |
| 14 | **Hosted Deployment Smoke Testing** | Verify live HTTPS registration/login, Secure cookies, CSRF, Dashboard, AI Chat, export/deletion, quota 429, and two-account isolation on the deployed host. | **Pending owner provisioning** of Vercel + Render + Neon. |

---

## B. Optional Post-V1 Improvements (Not Required for a Controlled Portfolio Launch)

| # | Area | Scope & Rationale |
| --- | --- | --- |
| 15 | **Email Verification, Password-Reset Email Delivery & MFA** | Recommended before opening unrestricted public sign-ups (`ALLOW_PUBLIC_REGISTRATION=true`); requires transactional email infrastructure (SPF/DKIM/DMARC). |
| 16 | **Multi-Worker Uvicorn Factory (`FC-022`)** | Optional `--factory app.main:create_application` startup if concurrent traffic outgrows single-instance free-tier Render deployment. |
| 17 | **PDF Knowledge Source Ingestion** | Deferred RBI illustrated comic/FAME PDFs and SEBI media-only pages recorded in `manifest.json` acquisition failures. |
