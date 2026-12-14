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

## Current Status: Phase 5.3 — Final AI Reliability and Security Verification

- **Phase 5.3 Security Hardening, Remaining Fixes & Final AI Verification (`FC-001`, `FC-004`, `FC-007`, `FC-010`, `FC-011`, `FC-012`, `FC-016`–`FC-024`, `FC-026`):**
  - **Dependency & Audit Security:** Upgraded `next` (`15.5.29` -> `16.5.1`) and `postcss` (`8.4.31` -> `8.5.23`) with `npm audit` and `npm audit --omit=dev` both reporting **`0` vulnerabilities**; pinned all `22` runtime/transitive Python packages in [backend/requirements.txt](./backend/requirements.txt), separated dev/audit tools into [backend/requirements-dev.txt](./backend/requirements-dev.txt), and verified `pip-audit` (`No known vulnerabilities found`).
  - **Configuration & Operational Reliability:** Added strict `ALLOWED_PREVIEW_ENVIRONMENTS` allowlisting (`development`, `dev`, `local`, `test`, `testing`; staging/unknown fail closed to `strict`), bounded numeric/finite config guards, validated CORS origins with `expose_headers=["Retry-After"]` for browser 429 guidance, `effective_knowledge_retrieval_enabled` health reporting, legacy Path-A `check_direct_response_safety()`, dynamic `date.today()` catalog applicability, default-off `tracemalloc` with `try...finally` cleanup, `source_references` in catalog fingerprints, strict Go duration parsing + disabled-tool rejection, and race-safe locked async worker-thread cold knowledge initialization.
  - **Frontend, BM25, Knowledge Governance & Evaluation:** Added human-readable calculator labels, `[S#]` chips inside `**bold**` text, bounded fetch timeouts, duplicate-submit locking, monotonic message IDs, `:focus-visible` keyboard rings, `tsconfig.test.json`, Indian numeric grouping + U.S. jurisdiction BM25 tokenization, `FC-012` `metadata_review_flags` on 4 audited SEC docs (all `20` docs remain `pending_human_review`), and dynamic post-budget source-ID mapping for `E2E-H28`.
  - **Verified Baselines:** Passes **269 offline backend tests**, **23 offline frontend tests**, `tsc --noEmit` + `tsc -p tsconfig.test.json --noEmit`, `next build` (`16.5.1` Turbopack), exact [shared/contracts/openapi.json](./shared/contracts/openapi.json) parity (`0.5.3`, `53,817` bytes), `20/20` valid unreviewed knowledge docs, `30/30` routing benchmark, `21/21` retrieval benchmark (`Hit@3=100%`), `50`-case offline integrated evaluation (`e2e_eval_offline_20261214_084538Z.{json,md}`, `0` `FAIL`s), desktop (`1280x860`) & mobile (`375x812`) mock browser smoke tests, and a controlled **`15/16`** live Groq regression pilot (`e2e_eval_live_pilot_20261214_093049Z.{json,md}`, `5/5` calculator accuracy/currency consistency, `E2E-H21` runtime uncited-claim catch -> `evidence_only_fallback`, `0` 429s/retries/truncations).
- **Phase 5.0–5.2 Foundations Preserved:** Persistent async evaluation harness & supplied-evidence capture (`5.0`), `64`-digit `Decimal` precision + `11`-currency `CurrencyContext` + pre-execution input validation (`5.1`), and runtime calculator-explanation & RAG grounding verifiers + router hardening + paired history sanitization (`5.2`).
- **Active Free-to-Use V1.0 Roadmap (Subscriptions, Billing & Monetization Removed / Deferred Indefinitely):**
  - **Phase 5.3 (Completed):** Final AI reliability and security verification (ready for local **Phase 6.1** development; manual KB review `FC-012` and distributed quota/rate limiting `FC-016` remain tracked before public deployment).
  - **Phase 6.1 (Next — Planned):** Database and authentication.
  - **Phase 6.2 (Planned):** Persistent profiles, conversation history and personalization.
  - **Phase 6.3 (Planned):** Dashboard, UI polish and application testing.
  - **Phase 7 (Planned):** Deployment and final product verification.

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
#   - Optional Phase 4.5 opt-in (both disabled by default to preserve Phase 3.4B behaviour):
#       ENABLE_INTELLIGENT_ROUTING=true
#       ENABLE_KNOWLEDGE_RETRIEVAL=true
#       KNOWLEDGE_RETRIEVAL_POLICY=strict   # or "development_preview" in non-prod local dev only
#   - Optional context caps:   LLM_MAX_HISTORY_TURNS=5, LLM_MAX_CONTEXT_CHARS=8000

# 5. Run all offline backend tests (routing + RAG + tools + finance engine + API + LLM; zero live API calls)
pytest -v

# 6. Start the FastAPI server on http://127.0.0.1:8000
uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

Once running, you can verify:
- **Health check (shows `llm_connected`, `financial_tools_enabled`, `intelligent_routing_enabled`, `knowledge_retrieval_enabled`, `knowledge_retrieval_policy`):** `http://127.0.0.1:8000/health`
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
