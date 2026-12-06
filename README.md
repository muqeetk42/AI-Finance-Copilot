# Finance Copilot

An AI-powered financial assistant built with a modular, reliability-first architecture to help users explore concepts and calculations across:

- Personal finance
- Savings and budgeting
- Investments
- Loans and credit
- Retirement planning
- Taxation
- General financial planning

> **Financial Safety Disclaimer:** Finance Copilot is designed strictly for educational and informational purposes. It does not provide licensed financial, investment, tax, or legal advice. Always verify critical financial decisions with a qualified professional.

---

## Architecture Overview

Finance Copilot separates concerns cleanly across three layers so the system remains simple, testable, and easy to extend:

- **Frontend (`frontend/`)** — Next.js + React user interface for asking financial questions, viewing calculation breakdowns, and displaying clear safety disclaimers.
- **Backend (`backend/`)** — Python + FastAPI server enforcing strict schema validation, financial safety policies, deterministic Python calculations (`app/finance/`), and an isolated, swappable open-weight LLM adapter (`app/llm/`). Future-ready extension folders (`app/knowledge/` for RAG and trusted sources, `app/tools/` for structured tool calling) are reserved in advance.
- **Shared (`shared/`)** — Language-agnostic API contracts (`contracts/`) and domain constants (`constants/`) that keep TypeScript and Python aligned.
- **Documentation (`docs/`)** — Architecture notes, calculation references, and financial safety guidelines.

---

## Core Engineering Principles

1. **Simple & modular** — Start with a minimal working product and add capabilities incrementally.
2. **Deterministic math separated from the LLM** — All numerical financial calculations live in pure Python modules (`backend/app/finance/`), never relying on LLM arithmetic.
3. **Model-agnostic AI layer** — Open-weight LLM integration lives behind a dedicated boundary (`backend/app/llm/`) so models and runtimes can be swapped without rewriting business logic.
4. **Future-ready without premature complexity** — Extension seams exist for RAG, trusted financial sources, and tool calling, while authentication, databases, bank integrations, dashboards, and payments are intentionally deferred.
5. **Financial safety & clarity first** — Input validation, transparent calculations, and explicit disclaimers are foundational requirements.

---

## Environment Configuration

Never commit real secrets or API keys. Both `.env` and `.env.local` are excluded in `.gitignore`.

1. **Backend secrets & model configuration:**
   Copy `backend/.env.example` into `backend/.env` and fill in values when backend services and an open-weight LLM are configured.
2. **Frontend public configuration:**
   Copy `frontend/.env.example` into `frontend/.env.local` for non-secret settings (such as the backend API URL). **Never place secret API keys in `NEXT_PUBLIC_` variables.**

---

## Project Log

Architectural decisions, model evaluations, and development milestones are tracked in [AI_log.md](./AI_log.md).
