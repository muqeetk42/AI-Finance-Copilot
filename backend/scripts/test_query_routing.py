r"""Standalone offline benchmark & ad-hoc debugging CLI for Phase 4.4 query routing.

Evaluates `FinancialQueryRouter` against all 30 labelled cases in
`backend/evaluations/query_routing_benchmark.json` (15 development + 15 held-out),
reporting route accuracy, false-routing rate, clarification accuracy, and
execution-budget compliance with ZERO live LLM or network calls.

Usage:
    backend\.venv\Scripts\python.exe backend\scripts\test_query_routing.py
    backend\.venv\Scripts\python.exe backend\scripts\test_query_routing.py --json
    backend\.venv\Scripts\python.exe backend\scripts\test_query_routing.py --question "Calculate EMI on a $15,000 loan at 8% for 36 months."
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from typing import Any

# Ensure UTF-8 terminal output on Windows.
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

BACKEND_ROOT_DIRECTORY = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT_DIRECTORY) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT_DIRECTORY))

from app.knowledge.models import Jurisdiction  # noqa: E402
from app.services.query_router import FinancialQueryRouter  # noqa: E402
from app.services.route_models import QueryRoute  # noqa: E402

DEFAULT_ROUTING_BENCHMARK_PATH = (
    BACKEND_ROOT_DIRECTORY / "evaluations" / "query_routing_benchmark.json"
)


def evaluate_routing_benchmark(
    *,
    router: FinancialQueryRouter | None = None,
    benchmark_path: Path = DEFAULT_ROUTING_BENCHMARK_PATH,
) -> dict[str, Any]:
    """Run all 30 offline routing benchmark cases and compute split-level & overall metrics."""
    active_router = router or FinancialQueryRouter()
    payload = json.loads(benchmark_path.read_text(encoding="utf-8"))
    cases: list[dict[str, Any]] = payload["cases"]

    rows: list[dict[str, Any]] = []
    for item in cases:
        decision = active_router.route(
            item["question"],
            conversation_history=item.get("history") or [],
        )
        expected_route = item["expected_route"]
        route_matched = decision.route.value == expected_route
        budget_matched = (
            decision.execution_budget.max_inference_requests
            <= item["expected_max_inference_requests"]
        )

        # Verify optional expected metadata attributes when specified by the dataset.
        jurisdiction_ok = True
        if "expected_jurisdiction" in item:
            actual_jur = decision.jurisdiction_filter.value if decision.jurisdiction_filter else None
            jurisdiction_ok = actual_jur == item["expected_jurisdiction"]

        tax_year_ok = True
        if "expected_tax_year" in item:
            tax_year_ok = (decision.requested_tax_or_financial_year or "").lower() == item[
                "expected_tax_year"
            ].lower()

        missing_ok = True
        if "expected_missing_fields" in item:
            missing_ok = set(item["expected_missing_fields"]).issubset(
                set(decision.missing_information)
            )

        calc_ok = True
        if "expected_calculator" in item:
            calc_ok = item["expected_calculator"] in decision.detected_calculators

        context_ok = True
        if "expected_used_context" in item:
            context_ok = decision.used_conversation_context == bool(item["expected_used_context"])

        full_pass = all(
            [route_matched, budget_matched, jurisdiction_ok, tax_year_ok, missing_ok, calc_ok, context_ok]
        )

        rows.append(
            {
                "case_id": item["case_id"],
                "split": item["split"],
                "category": item["category"],
                "expected_route": expected_route,
                "actual_route": decision.route.value,
                "reason_code": decision.reason_code,
                "route_matched": route_matched,
                "budget_compliant": budget_matched,
                "jurisdiction_ok": jurisdiction_ok,
                "tax_year_ok": tax_year_ok,
                "missing_ok": missing_ok,
                "calc_ok": calc_ok,
                "context_ok": context_ok,
                "full_pass": full_pass,
                "max_inference_requests": decision.execution_budget.max_inference_requests,
                "detected_calculators": decision.detected_calculators,
                "jurisdiction_filter": decision.jurisdiction_filter.value if decision.jurisdiction_filter else None,
                "requested_tax_or_financial_year": decision.requested_tax_or_financial_year,
                "missing_information": decision.missing_information,
            }
        )

    def _summarize(subset: list[dict[str, Any]]) -> dict[str, Any]:
        total = len(subset)
        matched = sum(1 for r in subset if r["route_matched"])
        full = sum(1 for r in subset if r["full_pass"])
        budget_ok = sum(1 for r in subset if r["budget_compliant"])
        clar_cases = [r for r in subset if r["expected_route"] == QueryRoute.CLARIFICATION_REQUIRED.value]
        clar_matched = sum(1 for r in clar_cases if r["route_matched"] and r["missing_ok"])
        return {
            "total_cases": total,
            "route_accuracy": round(matched / total, 4) if total else 0.0,
            "false_routing_rate": round((total - matched) / total, 4) if total else 0.0,
            "full_attribute_pass_rate": round(full / total, 4) if total else 0.0,
            "clarification_accuracy": (
                round(clar_matched / len(clar_cases), 4) if clar_cases else None
            ),
            "execution_budget_compliance": round(budget_ok / total, 4) if total else 0.0,
        }

    dev_rows = [r for r in rows if r["split"] == "development"]
    held_rows = [r for r in rows if r["split"] == "held_out"]

    return {
        "benchmark_name": payload["dataset_name"],
        "overall_summary": _summarize(rows),
        "development_summary": _summarize(dev_rows),
        "held_out_summary": _summarize(held_rows),
        "cases": rows,
    }


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Run Finance Copilot Phase 4.4 offline query routing benchmark or ad-hoc inspection."
    )
    parser.add_argument("--benchmark", type=Path, default=DEFAULT_ROUTING_BENCHMARK_PATH)
    parser.add_argument("--question", type=str, default=None, help="Inspect route decision for one query.")
    parser.add_argument("--jurisdiction", choices=["in", "us", "jurisdiction_neutral"], default=None)
    parser.add_argument("--tax-year", type=str, default=None)
    parser.add_argument("--json", action="store_true", dest="output_json")
    args = parser.parse_args()

    router = FinancialQueryRouter()
    if args.question:
        decision = router.route(
            args.question,
            explicit_jurisdiction=Jurisdiction(args.jurisdiction) if args.jurisdiction else None,
            explicit_tax_year=args.tax_year,
        )
        print(json.dumps(decision.model_dump(mode="json"), indent=2, ensure_ascii=False))
        return 0

    report = evaluate_routing_benchmark(router=router, benchmark_path=args.benchmark)
    if args.output_json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
        return 0

    ov = report["overall_summary"]
    dv = report["development_summary"]
    ho = report["held_out_summary"]

    print("=== Finance Copilot — Phase 4.4 Deterministic Query Routing Benchmark ===")
    print(
        f"OVERALL  ({ov['total_cases']} q) : RouteAcc={ov['route_accuracy']:.2%} | "
        f"FalseRoute={ov['false_routing_rate']:.2%} | FullPass={ov['full_attribute_pass_rate']:.2%} | "
        f"ClarAcc={ov['clarification_accuracy']:.2%} | BudgetComp={ov['execution_budget_compliance']:.2%}"
    )
    print(
        f"  DEV    ({dv['total_cases']} q) : RouteAcc={dv['route_accuracy']:.2%} | "
        f"FullPass={dv['full_attribute_pass_rate']:.2%} | ClarAcc={dv['clarification_accuracy']:.2%}"
    )
    print(
        f"  HELD   ({ho['total_cases']} q) : RouteAcc={ho['route_accuracy']:.2%} | "
        f"FullPass={ho['full_attribute_pass_rate']:.2%} | ClarAcc={ho['clarification_accuracy']:.2%}"
    )
    print("-" * 82)
    for r in report["cases"]:
        tag = "OK" if r["full_pass"] else "MISS"
        print(
            f"[{tag:4s}] {r['case_id']} ({r['split'][:4]:4s} | {r['category']:36s}) "
            f"exp={r['expected_route']:22s} act={r['actual_route']:22s} "
            f"budget<={r['max_inference_requests']} reason={r['reason_code']}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
