# AI & Engineering Decision Log — Finance Copilot

This file tracks key architectural decisions, open-weight LLM evaluations, prompt/safety updates, financial calculator validations, and project milestones.

---

## Entry Template

```markdown
## YYYY-MM-DD — <Short Milestone or Decision Title>

- **Area:** Architecture | Backend | Frontend | Finance Math | LLM | RAG / Knowledge | Safety
- **Decision / Change:** What was decided or implemented.
- **Rationale:** Why this approach was chosen (tradeoffs considered).
- **Safety / Reliability Impact:** Any guardrails, validations, or risks noted.
- **Next Steps:** Immediate follow-up actions.
```

---

## 2026-11-28 — Initial Project Structure & Scaffolding Approved

- **Area:** Architecture
- **Decision / Change:** Created the initial modular folder layout for Finance Copilot (`frontend/`, `backend/`, `shared/`, `docs/`) along with `.gitignore`, `README.md`, `AI_log.md`, and environment templates (`backend/.env.example`, `frontend/.env.example`, plus empty local `.env` / `.env.local` placeholders).
- **Rationale:**
  - Keeps UI (`frontend/`), orchestration (`backend/app/services/`), deterministic financial math (`backend/app/finance/`), and swappable open-weight LLM integration (`backend/app/llm/`) cleanly decoupled.
  - Reserves empty seams for future RAG/trusted sources (`backend/app/knowledge/`) and tool definitions (`backend/app/tools/`) without introducing premature complexity.
  - Intentionally excludes authentication, databases, bank integrations, dashboards, and payments during the MVP phase.
- **Safety / Reliability Impact:**
  - Enforced a strict separation between backend secrets (`backend/.env`) and public frontend config (`frontend/.env.local`).
  - Added `.gitignore` rules to block `.env` and `.env.*` files (while permitting `.env.example` templates) from being committed to Git.
- **Next Steps:**
  - Await approval for the next phase (e.g., defining initial API contracts, setting up the minimal FastAPI skeleton, or implementing the first verified Python financial calculators).
