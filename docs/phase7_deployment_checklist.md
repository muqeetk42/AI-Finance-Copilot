# Finance Copilot V1.0 — Phase 7 Deployment Readiness Checklist

This checklist tracks all remaining engineering, security, governance, and verification requirements prior to deploying Finance Copilot V1.0 publicly in **Phase 7**. It distinguishes **Essential Public-Deployment Blockers** from **Optional Post-V1 Improvements** so a free-to-use portfolio deployment stays practical, secure, and maintainable.

> **Current Pre-Deployment Baseline (End of Phase 6.3):**
> Local PostgreSQL 19 persistence (`users`, `user_sessions`, `financial_profiles`, `financial_goals`, `conversations`, `messages`), Argon2id password hashing, `HttpOnly` cookie sessions with CSRF/Origin checks, exact-Decimal deterministic calculators and dashboard, scoped opt-in personalization, single-flight concurrency deduplication, Charcoal-Black & Champagne-Gold UI, and offline/browser verification are complete. **All 20 real knowledge documents remain `pending_human_review` and MUST NOT be automatically approved.**

---

## A. Essential Public-Deployment Blockers (Required Before Public Release)

| # | Area | Requirement & Acceptance Criteria | Current Status |
| --- | --- | --- | --- |
| 1 | **Secure Production Environment Config** | Set `APP_ENV=production`, explicit `CORS_ORIGINS` (no wildcards), `KNOWLEDGE_RETRIEVAL_POLICY=strict`, `LLM_INCLUDE_REASONING=false`, `LLM_MAX_RETRIES=0`, and strong non-placeholder `GROQ_API_KEY` and `DATABASE_URL` injected solely via host secret management (never committed). | Pending Phase 7 |
| 2 | **HTTPS & Secure Cookies** | Terminate TLS/HTTPS at the deployment edge; verify `AUTH_ALLOW_INSECURE_HTTP_COOKIES=false`, `Secure` flag enforced on session cookies, `HttpOnly=true`, `SameSite=Lax` (or `Strict`), and prefer same-origin API routing (`/api` proxy or shared origin). | Ready in code; verify live in Phase 7 |
| 3 | **Production Database Hosting & Migrations** | Provision managed PostgreSQL with least-privilege non-superuser app role, TLS-enforced connection string, and reproducible `alembic upgrade head` (`0001_initial_users_and_sessions` -> `0002_profiles_and_conversations`) run prior to serving traffic. | Pending Phase 7 |
| 4 | **Database Backup & Recovery** | Configure automated daily PostgreSQL backups/snapshots with tested restore procedure and clear retention policy before accepting real user accounts. | Pending Phase 7 |
| 5 | **Shared Groq Account-Wide Quota Protection (`FC-016`)** | Replace or augment single-process `llm_max_session_live_requests` with a shared PostgreSQL-backed (or edge) account-wide daily/hourly Groq request ceiling so multi-worker or restarted processes cannot exceed the free-tier quota. | Deferred (`FC-016`) |
| 6 | **Per-User Abuse & Inference Rate Limits (`FC-016`)** | Enforce shared per-user and per-IP rate limiting across `/auth/*` and `/chat` / `/conversations/*/messages` with consistent `HTTP 429` + `Retry-After` responses across worker restarts. | Deferred (`FC-016`) |
| 7 | **Account & Data Deletion Controls** | Provide an authenticated self-service account-deletion endpoint/UI action that permanently deletes the user row and cascades `user_sessions`, `financial_profiles`, `financial_goals`, `conversations`, and `messages`. | Pending Phase 7 |
| 8 | **User-Data Export & Privacy Controls** | Provide clear user-facing privacy policy/terms disclosing PostgreSQL storage and external Groq inference, plus a basic JSON export of the user's saved profile, goals, and conversations. | Pending Phase 7 |
| 9 | **Human Review of Knowledge Sources (`FC-012`)** | Manually review the 20 documents in `backend/data/knowledge/` (addressing the 4 flagged SEC review notes: rescinded Form N-Q, U.S. 8% debt threshold, diversification loss caveat, and classroom pizza-slice excerpt) and approve only verified documents; keep unapproved docs excluded in `strict` mode. | `20/20` `pending_human_review` |
| 10 | **Strict Production Knowledge Governance** | Confirm `effective_knowledge_retrieval_enabled` and `knowledge_retrieval_policy="strict"` on `/health`, verifying zero `pending_human_review` or expired tax-year excerpts are served in production. | Ready in code; verify live in Phase 7 |
| 11 | **Production Error Handling & Safe Logging** | Confirm zero stack traces, SQL connection strings, emails, password hashes, session tokens, or API keys appear in HTTP error responses or structured production logs. | Ready in code; verify live in Phase 7 |
| 12 | **Remaining Semantic Factual-Grounding Disclosure (`FC-004`)** | Retain clear UI honesty footers and disclaimers explaining that runtime citation/numeric verification does not independently certify complete semantic entailment or current legal/tax validity. | Verified in UI (`FC-004`) |
| 13 | **Final Controlled Live AI Evaluation** | Run a bounded live Groq regression smoke evaluation against the production-equivalent configuration (strict governance, GPT-OSS 120B, zero automatic retries) within an explicit small request budget before public announcement. | Pending Phase 7 |
| 14 | **Deployment Smoke Testing** | Verify live HTTPS registration, login, CSRF protection, Dashboard calculations, AI Chat calculators/citations, logout, session expiration, backend restart persistence, and two-account isolation on the deployed host. | Pending Phase 7 |

---

## B. Optional Post-V1 Improvements (Not Required for a Controlled Portfolio Launch)

| # | Area | Scope & Rationale |
| --- | --- | --- |
| 15 | **Email Verification, Password-Reset Email Delivery & MFA** | Recommended before broad public sign-ups; requires transactional email infrastructure (SPF/DKIM/DMARC). For an invite-only or controlled portfolio demo, clearly disclose that self-service password reset is not yet enabled. |
| 16 | **Multi-Worker Uvicorn Factory & Distributed Cache (`FC-022`)** | Optional `--factory app.main:create_application` startup and distributed cache/queue only if concurrent traffic outgrows single-instance or PostgreSQL-backed coordination. |
| 17 | **PDF Knowledge Source Ingestion** | Deferred RBI illustrated comic/FAME PDFs and SEBI media-only pages recorded in `manifest.json` acquisition failures; not required for V1.0 launch. |
