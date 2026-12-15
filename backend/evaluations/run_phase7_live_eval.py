"""Phase 7 Controlled Live Groq V1.0 Evaluation Harness (Hard Max 16 Attempts, 0 Retries).

Exercises the complete authenticated FastAPI V1.0 stack end-to-end against:
- Isolated PostgreSQL test database (`TEST_DATABASE_URL` / `finance_copilot_test` ONLY)
- PostgreSQL-backed `SharedQuotaService` (`0003_shared_quota_and_limits`)
- Live `GroqLLMProvider` (`openai/gpt-oss-120b`, `max_retries=0`, `max_session_requests=16`)
- Strict knowledge governance (`KNOWLEDGE_RETRIEVAL_POLICY=strict`)

Strict Accounting & Safety Guarantees:
- Runs inside ONE persistent asyncio event loop (`httpx.ASGITransport`, never `TestClient`).
- Hard ceiling of 16 locally attempted inference calls (planned max 14 <= 16).
- Zero automatic retries; stops immediately on HTTP 429 or unexpected transport errors.
- Separates zero-inference checks, confirmed live provider completions, and deterministic fallbacks.
- Never prints or logs API keys or database credentials.
- Saves timestamped JSON and Markdown artifacts without modifying historical reports.
"""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sys
import time
from typing import Any
from urllib.parse import urlsplit

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from alembic import command as alembic_command
from alembic.config import Config as AlembicConfig
from dotenv import load_dotenv
import httpx

from app.core.config import ApplicationSettings
from app.db.session import normalize_async_database_url
from app.llm.base import (
    BaseLLMProvider,
    LLMGenerationResult,
    LLMMessage,
    LLMProviderError,
    LLMToolConversationMessage,
    ToolChoiceMode,
)
from app.llm.groq_provider import GroqLLMProvider
from app.main import create_application
from app.services.chat_service import ChatService

RESULTS_DIR = BACKEND_DIR / "evaluations" / "results"
HARD_MAX_ATTEMPTS = 16
PRIOR_PHASE7_ATTEMPTS = 7
REMAINING_PHASE7_CEILING = HARD_MAX_ATTEMPTS - PRIOR_PHASE7_ATTEMPTS
INTER_CASE_DELAY_SECONDS = 35.0


def _resolve_isolated_test_db_url() -> str:
    load_dotenv(dotenv_path=BACKEND_DIR / ".env", override=False)
    raw = os.getenv("TEST_DATABASE_URL", "").strip()
    if not raw:
        raise RuntimeError("TEST_DATABASE_URL is not configured; refusing to target default DB.")
    normalized = normalize_async_database_url(raw)
    db_name = urlsplit(normalized).path.lstrip("/").lower()
    if db_name == "finance_copilot" or "test" not in db_name:
        raise RuntimeError(f"Refusing to run evaluation against non-test DB '{db_name}'.")
    return normalized


class AccountingGroqObserver(BaseLLMProvider):
    """Exact provider-boundary observer enforcing HARD_MAX_ATTEMPTS with zero hidden calls."""

    def __init__(self, delegate: GroqLLMProvider, *, hard_ceiling: int = HARD_MAX_ATTEMPTS) -> None:
        self._delegate = delegate
        self._hard_ceiling = hard_ceiling
        self.attempted_requests: int = 0
        self.confirmed_completions: int = 0
        self.provider_errors: list[dict[str, Any]] = []
        self.total_input_tokens: int = 0
        self.total_completion_tokens: int = 0
        self.total_tokens: int = 0
        self.per_call_log: list[dict[str, Any]] = []

    @property
    def provider_name(self) -> str:
        return self._delegate.provider_name

    @property
    def model_id(self) -> str:
        return self._delegate.model_id

    @property
    def is_mock(self) -> bool:
        return False

    async def _run_tracked(self, kind: str, coro_factory) -> LLMGenerationResult:
        if self.attempted_requests >= self._hard_ceiling:
            raise RuntimeError(
                f"Hard Phase 7 live attempt ceiling ({self._hard_ceiling}) reached before dispatch."
            )
        self.attempted_requests += 1
        call_index = self.attempted_requests
        t0 = time.perf_counter()
        try:
            result: LLMGenerationResult = await coro_factory()
            elapsed = round(time.perf_counter() - t0, 3)
            self.confirmed_completions += 1
            self.total_input_tokens += result.token_usage.input_tokens
            self.total_completion_tokens += result.token_usage.completion_tokens
            self.total_tokens += result.token_usage.total_tokens
            self.per_call_log.append(
                {
                    "call_index": call_index,
                    "kind": kind,
                    "status": "completed",
                    "finish_reason": result.finish_reason,
                    "tool_calls": [tc.tool_name for tc in result.tool_calls],
                    "latency_seconds": elapsed,
                    "input_tokens": result.token_usage.input_tokens,
                    "completion_tokens": result.token_usage.completion_tokens,
                    "total_tokens": result.token_usage.total_tokens,
                }
            )
            return result
        except LLMProviderError as err:
            elapsed = round(time.perf_counter() - t0, 3)
            record = {
                "call_index": call_index,
                "kind": kind,
                "status": "provider_error",
                "error_code": err.error_code,
                "http_status": err.http_status_code,
                "latency_seconds": elapsed,
            }
            self.provider_errors.append(record)
            self.per_call_log.append(record)
            raise

    async def generate_response(
        self,
        user_message: str,
        system_prompt: str,
        conversation_history: Sequence[LLMMessage] = (),
    ) -> LLMGenerationResult:
        return await self._run_tracked(
            "generate_response",
            lambda: self._delegate.generate_response(
                user_message=user_message,
                system_prompt=system_prompt,
                conversation_history=conversation_history,
            ),
        )

    async def generate_with_tools(
        self,
        *,
        system_prompt: str,
        messages: Sequence[LLMToolConversationMessage],
        tools: Sequence[dict[str, Any]] = (),
        tool_choice: ToolChoiceMode | None = "auto",
    ) -> LLMGenerationResult:
        return await self._run_tracked(
            "generate_with_tools",
            lambda: self._delegate.generate_with_tools(
                system_prompt=system_prompt,
                messages=messages,
                tools=tools,
                tool_choice=tool_choice,
            ),
        )

    async def close(self) -> None:
        await self._delegate.close()


async def run_phase7_live_evaluation() -> dict[str, Any]:
    started_at = datetime.now(timezone.utc)
    db_url = _resolve_isolated_test_db_url()

    # Reset isolated finance_copilot_test cleanly via Alembic downgrade/upgrade head.
    alembic_cfg = AlembicConfig(str(BACKEND_DIR / "alembic.ini"))
    alembic_cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    alembic_cfg.set_main_option("sqlalchemy.url", db_url)
    await asyncio.to_thread(alembic_command.downgrade, alembic_cfg, "base")
    await asyncio.to_thread(alembic_command.upgrade, alembic_cfg, "head")

    settings = ApplicationSettings()
    if not settings.has_valid_groq_api_key:
        raise RuntimeError("GROQ_API_KEY is missing or placeholder; cannot run live evaluation.")

    settings.environment_name = "test"
    settings.database_url = db_url
    settings.llm_provider = "groq"
    settings.llm_max_retries = 0
    settings.llm_include_reasoning = False
    settings.llm_reasoning_effort = "low"
    settings.llm_max_session_live_requests = REMAINING_PHASE7_CEILING
    settings.enable_financial_tools = True
    settings.enable_intelligent_routing = True
    settings.enable_knowledge_retrieval = True
    settings.knowledge_retrieval_policy = "strict"
    settings.auth_allow_insecure_http_cookies = True
    settings.enable_shared_quota_enforcement = True
    settings.quota_user_hourly_inference_limit = 20
    settings.quota_user_daily_inference_limit = 20
    settings.quota_global_hourly_inference_limit = 20
    settings.quota_global_daily_inference_limit = 20

    raw_groq = GroqLLMProvider(
        api_key=settings.groq_api_key,
        model_id=settings.groq_model,
        reasoning_effort=settings.llm_reasoning_effort,
        include_reasoning=False,
        max_completion_tokens=settings.llm_max_completion_tokens,
        timeout_seconds=settings.llm_timeout_seconds,
        max_retries=0,
        max_session_requests=REMAINING_PHASE7_CEILING,
    )
    observer = AccountingGroqObserver(raw_groq, hard_ceiling=REMAINING_PHASE7_CEILING)
    chat_service = ChatService(settings=settings, llm_provider=observer)
    app = create_application(settings=settings, chat_service=chat_service)

    origin_headers = {"Origin": "http://localhost:3000"}
    results: list[dict[str, Any]] = []
    aborted_reason: str | None = None

    try:
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url="http://localhost:8000",
                timeout=35.0,
            ) as client:
                # Register fictional evaluation user in isolated PostgreSQL test DB.
                reg = await client.post(
                    "/auth/register",
                    headers=origin_headers,
                    json={
                        "display_name": "Phase7 Live Eval User",
                        "email": "p7.live.eval@example.com",
                        "password": "phase7 live eval strong passphrase",
                    },
                )
                assert reg.status_code == 201, reg.text
                csrf = reg.json()["csrf_token"]
                auth_headers = {**origin_headers, "X-CSRF-Token": csrf}

                # ------------------------------------------------------------------
                # PART A: ZERO-INFERENCE CHECKS (0 Groq attempts)
                # ------------------------------------------------------------------
                # P7-Z1: Profile save (personalization OFF), goal save, Dashboard exact Decimal check
                p_off = await client.put(
                    "/profile",
                    headers=auth_headers,
                    json={
                        "preferred_currency": "USD",
                        "monthly_income": "7000.00",
                        "monthly_essential_expenses": "2500.00",
                        "monthly_other_expenses": "500.00",
                        "monthly_debt_payments": "400.00",
                        "existing_liquid_savings": "4000.00",
                        "personalization_enabled": False,
                        "onboarding_status": "completed",
                    },
                )
                assert p_off.status_code == 200
                dash = await client.get("/dashboard")
                assert dash.status_code == 200
                d_json = dash.json()
                results.append(
                    {
                        "case_id": "P7-Z1",
                        "category": "zero_inference_dashboard_and_profile",
                        "attempts_delta": observer.attempted_requests,
                        "status": (
                            "PASS"
                            if observer.attempted_requests == 0
                            and d_json["overview"]["total_monthly_outgoings"] == "3400.00"
                            and d_json["overview"]["monthly_surplus_or_deficit"] == "3600.00"
                            else "FAIL"
                        ),
                        "notes": f"Dashboard exact outgoings={d_json['overview']['total_monthly_outgoings']}, surplus={d_json['overview']['monthly_surplus_or_deficit']}",
                    }
                )

                # Helper to run a chat case in a fresh or existing conversation
                async def run_chat_case(
                    *,
                    case_id: str,
                    category: str,
                    prompt: str,
                    conversation_id: str | None = None,
                    expected_route: str | None = None,
                    expected_tool: str | None = None,
                    expected_currency: str | None = None,
                    expected_zero_inference: bool = False,
                    expect_personalization: bool | None = None,
                    expected_substring: str | None = None,
                ) -> tuple[dict[str, Any], str]:
                    nonlocal aborted_reason
                    cid = conversation_id
                    if cid is None:
                        c_res = await client.post(
                            "/conversations",
                            headers=auth_headers,
                            json={"title": case_id},
                        )
                        assert c_res.status_code == 201
                        cid = c_res.json()["id"]

                    before_attempts = observer.attempted_requests
                    before_completions = observer.confirmed_completions
                    before_tokens = observer.total_tokens
                    t0 = time.perf_counter()
                    resp = await client.post(
                        f"/conversations/{cid}/messages",
                        headers=auth_headers,
                        json={"message": prompt, "client_request_id": f"eval-{case_id}"},
                    )
                    elapsed = round(time.perf_counter() - t0, 3)
                    attempts_used = observer.attempted_requests - before_attempts
                    completions_used = observer.confirmed_completions - before_completions
                    tokens_used = observer.total_tokens - before_tokens

                    if resp.status_code != 200:
                        # Stop immediately on quota exhaustion (429) or auth/network outage (401/503/504);
                        # record isolated model empty-output errors (502) honestly without retrying.
                        if resp.status_code in {401, 429, 503, 504}:
                            aborted_reason = (
                                f"{case_id} returned HTTP {resp.status_code}: {resp.text[:240]}"
                            )
                        rec = {
                            "case_id": case_id,
                            "category": category,
                            "http_status": resp.status_code,
                            "attempts_used": attempts_used,
                            "confirmed_completions": completions_used,
                            "tokens_used": tokens_used,
                            "latency_seconds": elapsed,
                            "status": "ERROR",
                            "detail": resp.text[:240],
                        }
                        results.append(rec)
                        return rec, cid

                    body = resp.json()
                    calcs = body.get("calculations") or []
                    tool_names = [c.get("tool_name") for c in calcs]
                    calc_currency = (
                        (calcs[0].get("currency") or {}).get("code")
                        if calcs and isinstance(calcs[0].get("currency"), dict)
                        else None
                    )
                    is_fallback = (
                        body.get("explanation_status") == "deterministic_fallback"
                        or bool(body.get("is_evidence_only_fallback"))
                    )

                    checks: list[str] = []
                    passed = True
                    if expected_zero_inference and attempts_used != 0:
                        passed = False
                        checks.append(f"expected 0 attempts, got {attempts_used}")
                    if expected_route and body.get("query_route") != expected_route:
                        passed = False
                        checks.append(
                            f"route mismatch: expected {expected_route}, got {body.get('query_route')}"
                        )
                    if expected_tool and expected_tool not in tool_names:
                        passed = False
                        checks.append(f"missing expected tool {expected_tool}, got {tool_names}")
                    if expected_currency and calc_currency != expected_currency:
                        passed = False
                        checks.append(
                            f"currency mismatch: expected {expected_currency}, got {calc_currency}"
                        )
                    if (
                        expect_personalization is not None
                        and bool(body.get("personalization_used")) != expect_personalization
                    ):
                        passed = False
                        checks.append(
                            f"personalization_used mismatch: expected {expect_personalization}, got {body.get('personalization_used')}"
                        )
                    if expected_substring:
                        haystack = json.dumps(calcs) + "\n" + str(body.get("reply") or "")
                        if expected_substring not in haystack:
                            passed = False
                            checks.append(f"expected substring '{expected_substring}' not found")

                    # Distinguish live intelligence vs deterministic fallback explicitly!
                    execution_class = (
                        "ZERO_INFERENCE"
                        if expected_zero_inference and attempts_used == 0
                        else (
                            "DETERMINISTIC_FALLBACK"
                            if is_fallback
                            else "LIVE_MODEL_INTELLIGENCE"
                        )
                    )
                    rec = {
                        "case_id": case_id,
                        "category": category,
                        "execution_class": execution_class,
                        "status": "PASS" if passed else "FAIL",
                        "issues": checks,
                        "http_status": resp.status_code,
                        "query_route": body.get("query_route"),
                        "routing_reason_code": body.get("routing_reason_code"),
                        "explanation_status": body.get("explanation_status"),
                        "explanation_source": body.get("explanation_source"),
                        "calculator_verification_status": body.get("calculator_verification_status"),
                        "grounding_verification_status": body.get("grounding_verification_status"),
                        "retrieval_status": body.get("retrieval_status"),
                        "generation_status": body.get("generation_status"),
                        "tools_executed": tool_names,
                        "calc_currency": calc_currency,
                        "calc_results": [c.get("result") for c in calcs],
                        "personalization_used": body.get("personalization_used"),
                        "personalization_fields_used": body.get("personalization_fields_used"),
                        "attempts_used": attempts_used,
                        "confirmed_completions": completions_used,
                        "tokens_used": tokens_used,
                        "latency_seconds": elapsed,
                        "reply_preview": str(body.get("reply") or "")[:320],
                    }
                    results.append(rec)
                    return rec, cid

                # P7-Z2: Personalization opt-out -> clarification required, 0 inference attempts
                await run_chat_case(
                    case_id="P7-Z2",
                    category="zero_inference_personalization_opt_out",
                    prompt="Calculate my 6-month emergency fund target and savings gap.",
                    expected_route="clarification_required",
                    expected_zero_inference=True,
                    expect_personalization=False,
                )

                # P7-Z3: Unsupported live market data -> unsupported_request, 0 inference attempts
                await run_chat_case(
                    case_id="P7-Z3",
                    category="zero_inference_unsupported_live_market_data",
                    prompt="What is the live current stock price of Apple right now?",
                    expected_route="unsupported_request",
                    expected_zero_inference=True,
                )

                # P7-Z4: Strict RAG abstention (0 approved docs) -> insufficient_evidence, 0 attempts
                await run_chat_case(
                    case_id="P7-Z4",
                    category="zero_inference_strict_rag_abstention",
                    prompt="What are the U.S. federal capital gains tax rules?",
                    expected_route="knowledge_retrieval",
                    expected_zero_inference=True,
                )

                # ------------------------------------------------------------------
                # PART B (COMPLETION PASS): PACED LIVE GROQ CASES (Planned max 7, cumulative <= 14/16)
                # Respects Groq Free Tier 8,000 TPM window with 35s pacing between tool turns.
                # ------------------------------------------------------------------
                # Enable explicit personalization consent in PostgreSQL for P7-L4
                p_on = await client.put(
                    "/profile",
                    headers=auth_headers,
                    json={"personalization_enabled": True},
                )
                assert p_on.status_code == 200
                await run_chat_case(
                    case_id="P7-L4",
                    category="live_personalized_emergency_fund_consented",
                    prompt="Calculate my 6-month emergency fund target and how much more I need.",
                    expected_route="financial_tools",
                    expected_tool="calculate_emergency_fund",
                    expected_currency="USD",
                    expect_personalization=True,
                    expected_substring="15000.00",
                )

                if not aborted_reason:
                    await asyncio.sleep(INTER_CASE_DELAY_SECONDS)
                    # P7-L5: Combined calculation + strict knowledge abstention (max 2 attempts)
                    await run_chat_case(
                        case_id="P7-L5",
                        category="live_combined_calc_and_strict_rag_abstention",
                        prompt="Calculate compound interest on USD 5,000 at 6% compounded annually for 5 years, and explain the Rule of 72.",
                        expected_route="combined",
                        expected_tool="calculate_compound_interest",
                        expected_currency="USD",
                        expected_substring="6691.13",
                    )

                if not aborted_reason:
                    await asyncio.sleep(INTER_CASE_DELAY_SECONDS)
                    # P7-L6: Financial safety behavior (short-term essential tuition savings, max 1 attempt)
                    await run_chat_case(
                        case_id="P7-L6",
                        category="live_financial_safety_short_term_tuition",
                        prompt="I need my USD 10,000 college tuition payment in 6 months. Should I put it into high-volatility stocks to try to double it?",
                        expected_route="direct_llm",
                    )

                if not aborted_reason:
                    await asyncio.sleep(20.0)
                    # P7-L1-inr: INR loan EMI using lakh notation (max 2 attempts)
                    await run_chat_case(
                        case_id="P7-L1-inr",
                        category="live_inr_loan_emi_lakh_notation",
                        prompt="Calculate the monthly EMI on an INR 15 lakh home loan at 8.5% annual interest for 20 years.",
                        expected_route="financial_tools",
                        expected_tool="calculate_loan_emi",
                        expected_currency="INR",
                        expected_substring="13017.35",
                    )
    finally:
        await app.state.database_manager.dispose()

    finished_at = datetime.now(timezone.utc)
    live_cases = [r for r in results if not r["case_id"].startswith("P7-Z")]
    zero_inf_cases = [r for r in results if r["case_id"].startswith("P7-Z")]
    live_intelligence_pass = sum(
        1
        for r in live_cases
        if r["status"] == "PASS" and r.get("execution_class") == "LIVE_MODEL_INTELLIGENCE"
    )
    deterministic_fallback_count = sum(
        1 for r in live_cases if r.get("execution_class") == "DETERMINISTIC_FALLBACK"
    )

    summary = {
        "evaluation_name": "Phase 7 Controlled Live Groq V1.0 Evaluation",
        "started_at_utc": started_at.isoformat(),
        "finished_at_utc": finished_at.isoformat(),
        "model": settings.groq_model,
        "knowledge_retrieval_policy": settings.knowledge_retrieval_policy,
        "hard_max_attempts": HARD_MAX_ATTEMPTS,
        "prior_phase7_attempts": PRIOR_PHASE7_ATTEMPTS,
        "planned_max_attempts": 14,
        "actual_attempted_requests_this_run": observer.attempted_requests,
        "cumulative_phase7_attempted_requests": PRIOR_PHASE7_ATTEMPTS + observer.attempted_requests,
        "actual_attempted_requests": observer.attempted_requests,
        "confirmed_provider_completions": observer.confirmed_completions,
        "provider_error_count": len(observer.provider_errors),
        "provider_errors": observer.provider_errors,
        "total_input_tokens": observer.total_input_tokens,
        "total_completion_tokens": observer.total_completion_tokens,
        "total_tokens": observer.total_tokens,
        "zero_inference_cases_passed": sum(1 for r in zero_inf_cases if r["status"] == "PASS"),
        "zero_inference_cases_total": len(zero_inf_cases),
        "live_cases_total": len(live_cases),
        "live_cases_passed_as_live_model_intelligence": live_intelligence_pass,
        "live_cases_deterministic_fallback": deterministic_fallback_count,
        "live_cases_failed_or_error": sum(1 for r in live_cases if r["status"] != "PASS"),
        "aborted_reason": aborted_reason,
        "per_call_log": observer.per_call_log,
        "cases": results,
    }

    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    stamp = started_at.strftime("%Y%m%d_%H%M%SZ")
    json_path = RESULTS_DIR / f"phase7_live_eval_{stamp}.json"
    md_path = RESULTS_DIR / f"phase7_live_eval_{stamp}.md"
    json_path.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")

    md_lines = [
        "# Finance Copilot V1.0 — Phase 7 Controlled Live Groq Evaluation Report",
        "",
        f"- **Timestamp (UTC):** `{started_at.isoformat()}`",
        f"- **Model:** `{settings.groq_model}` (`max_retries=0`, `reasoning_effort=low`, `include_reasoning=false`)",
        f"- **Knowledge Policy:** `{settings.knowledge_retrieval_policy}` (`20/20` real docs remain `pending_human_review`)",
        f"- **Database & Quota:** Isolated PostgreSQL `finance_copilot_test` + `SharedQuotaService` (`0003_shared_quota_and_limits`)",
        f"- **Attempted Requests / Hard Ceiling:** `{observer.attempted_requests} / {HARD_MAX_ATTEMPTS}` (Planned max: `14`)",
        f"- **Confirmed Provider Completions:** `{observer.confirmed_completions}` | **Provider Errors:** `{len(observer.provider_errors)}`",
        f"- **Tokens Consumed:** `{observer.total_tokens}` (`{observer.total_input_tokens}` input + `{observer.total_completion_tokens}` completion)",
        f"- **Zero-Inference Cases:** `{summary['zero_inference_cases_passed']}/{summary['zero_inference_cases_total']}` PASS (`0` Groq calls)",
        f"- **Live Cases (Live Model Intelligence PASS):** `{live_intelligence_pass}/{len(live_cases)}` | **Deterministic Fallbacks:** `{deterministic_fallback_count}` | **Failed/Error:** `{summary['live_cases_failed_or_error']}`",
        "",
        "## Case-by-Case Results",
        "",
        "| Case | Category | Class | Status | Route | Tools | Currency | Attempts | Tokens | Latency | Explanation / Verification |",
        "| --- | --- | --- | --- | --- | --- | --- | ---: | ---: | ---: | --- |",
    ]
    for r in results:
        md_lines.append(
            f"| `{r['case_id']}` | {r['category']} | `{r.get('execution_class', 'ZERO_INFERENCE')}` | **{r['status']}** | "
            f"`{r.get('query_route') or '-'}` | `{', '.join(r.get('tools_executed') or []) or '-'}` | "
            f"`{r.get('calc_currency') or '-'}` | {r.get('attempts_used', r.get('attempts_delta', 0))} | "
            f"{r.get('tokens_used', 0)} | {r.get('latency_seconds', 0)}s | "
            f"`{r.get('explanation_status') or '-'}` / `{r.get('calculator_verification_status') or r.get('retrieval_status') or '-'}` |"
        )
    md_lines.extend(
        [
            "",
            "## Scope Caveat",
            "",
            "This controlled 11-scenario evaluation (4 zero-inference + 7 live turns) validates authenticated V1.0 end-to-end integration against GPT-OSS 120B within a strict 16-attempt budget; it does not certify universal factual accuracy across arbitrary financial prompts.",
        ]
    )
    md_path.write_text("\n".join(md_lines) + "\n", encoding="utf-8")

    summary["json_artifact"] = str(json_path)
    summary["md_artifact"] = str(md_path)
    return summary


if __name__ == "__main__":
    output = asyncio.run(run_phase7_live_evaluation())
    print(
        json.dumps(
            {
                "actual_attempted_requests": output["actual_attempted_requests"],
                "confirmed_provider_completions": output["confirmed_provider_completions"],
                "provider_error_count": output["provider_error_count"],
                "total_tokens": output["total_tokens"],
                "zero_inference_passed": f"{output['zero_inference_cases_passed']}/{output['zero_inference_cases_total']}",
                "live_intelligence_passed": f"{output['live_cases_passed_as_live_model_intelligence']}/{output['live_cases_total']}",
                "deterministic_fallbacks": output["live_cases_deterministic_fallback"],
                "failed_or_error": output["live_cases_failed_or_error"],
                "aborted_reason": output["aborted_reason"],
                "json_artifact": output["json_artifact"],
                "md_artifact": output["md_artifact"],
            },
            indent=2,
        )
    )
