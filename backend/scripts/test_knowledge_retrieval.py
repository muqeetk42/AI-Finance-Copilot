r"""Standalone offline retrieval benchmark & diagnostic runner for Finance Copilot (Phase 4.2).

Evaluates our deterministic heading-aware chunker, local Okapi BM25 index, and
metadata-first retrieval engine against `backend/evaluations/knowledge_retrieval_benchmark.json`
without any live LLM calls, network requests, or external vector stores.

Usage:
    backend\.venv\Scripts\python.exe backend\scripts\test_knowledge_retrieval.py
    backend\.venv\Scripts\python.exe backend\scripts\test_knowledge_retrieval.py --json
    backend\.venv\Scripts\python.exe backend\scripts\test_knowledge_retrieval.py --query "What is tracking error in an index fund?" --jurisdiction us --preview
"""

from __future__ import annotations

import argparse
from datetime import date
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

from app.knowledge import (  # noqa: E402
    DEFAULT_KNOWLEDGE_DATA_DIR,
    Jurisdiction,
    KnowledgeCatalog,
    LocalKnowledgeRetriever,
    RetrievalFilters,
    RetrievalPolicy,
    RetrievalStatus,
    ReviewStatus,
)

DEFAULT_BENCHMARK_PATH = (
    BACKEND_ROOT_DIRECTORY / "evaluations" / "knowledge_retrieval_benchmark.json"
)


def evaluate_retrieval_benchmark(
    *,
    retriever: LocalKnowledgeRetriever,
    benchmark_path: Path = DEFAULT_BENCHMARK_PATH,
    top_k: int = 3,
    max_context_tokens: int = 650,
) -> dict[str, Any]:
    """Run all labelled retrieval benchmark queries and compute standard IR + governance metrics."""
    payload = json.loads(benchmark_path.read_text(encoding="utf-8"))
    as_of = date.fromisoformat(payload.get("as_of_date", "2026-12-12"))
    queries: list[dict[str, Any]] = payload["queries"]

    case_results: list[dict[str, Any]] = []

    for item in queries:
        policy = RetrievalPolicy(item["policy"])
        jurisdiction = Jurisdiction(item["jurisdiction"]) if item.get("jurisdiction") else None
        filters = RetrievalFilters(
            policy=policy,
            jurisdiction=jurisdiction,
            unsupported_jurisdiction_code=item.get("unsupported_jurisdiction_code"),
            requested_tax_or_financial_year=item.get("requested_tax_or_financial_year"),
            as_of_date=as_of,
            allow_unknown_effective_dates=bool(item.get("allow_unknown_effective_dates", False)),
            top_k=top_k,
            max_context_tokens=max_context_tokens,
        )

        result = retriever.retrieve(item["query"], filters=filters)
        returned_doc_ids = [hit.chunk.document_id for hit in result.hits]
        unique_returned_doc_ids = list(dict.fromkeys(returned_doc_ids))
        expected_doc_ids = list(item.get("expected_document_ids") or [])
        expected_status = item["expected_status"]

        # --- Governance compliance checks (independent of lexical relevance!) ---
        # 1. Jurisdiction compliance: no cross-jurisdiction leakage.
        if jurisdiction is None:
            allowed_jurs = {Jurisdiction.JURISDICTION_NEUTRAL}
        else:
            allowed_jurs = {jurisdiction, Jurisdiction.JURISDICTION_NEUTRAL}
        jurisdiction_compliant = all(hit.chunk.jurisdiction in allowed_jurs for hit in result.hits)
        if item.get("unsupported_jurisdiction_code") and result.hits:
            jurisdiction_compliant = False

        # 2. Review-status compliance: STRICT returns zero unreviewed; PREVIEW flags unreviewed.
        if policy == RetrievalPolicy.STRICT:
            review_compliant = all(
                hit.chunk.review_status == ReviewStatus.APPROVED for hit in result.hits
            ) and not result.contains_unreviewed_preview_evidence
        else:
            review_compliant = all(
                hit.is_preview_unreviewed == (hit.chunk.review_status != ReviewStatus.APPROVED)
                for hit in result.hits
            ) and (not result.approved_for_production_use if result.contains_unreviewed_preview_evidence else True)

        # 3. Date-filter compliance: expired docs only returned when explicitly historical + flagged.
        expect_historical = bool(item.get("expect_historical", False))
        if expect_historical:
            date_compliant = bool(result.hits) and all(
                hit.is_historical and hit.freshness_warning is not None for hit in result.hits
            )
        else:
            date_compliant = all(not hit.is_historical for hit in result.hits)
            if item.get("topic") == "expired_tax_year_exclusion":
                date_compliant = result.status == RetrievalStatus.INSUFFICIENT_EVIDENCE and not result.hits

        # --- Information Retrieval Metrics (Positive Queries) & Guardrail Accuracy (Negative Queries) ---
        status_matched = result.status.value == expected_status
        missing_fields_matched = True
        if expected_status == RetrievalStatus.CLARIFICATION_REQUIRED.value:
            expected_missing = set(item.get("expected_missing_fields") or [])
            missing_fields_matched = expected_missing.issubset(
                set(result.missing_information_fields)
            )

        is_positive_query = expected_status == RetrievalStatus.EVIDENCE_FOUND.value
        hit_at_k: float | None = None
        precision_at_k: float | None = None
        recall_at_k: float | None = None
        reciprocal_rank: float | None = None

        if is_positive_query:
            expected_set = set(expected_doc_ids)
            relevant_hits = [doc_id for doc_id in returned_doc_ids if doc_id in expected_set]
            hit_at_k = 1.0 if any(doc_id in expected_set for doc_id in unique_returned_doc_ids) else 0.0
            precision_at_k = (
                len(relevant_hits) / len(returned_doc_ids) if returned_doc_ids else 0.0
            )
            recall_at_k = (
                len(set(relevant_hits)) / len(expected_set) if expected_set else 0.0
            )
            rr = 0.0
            for rank_idx, doc_id in enumerate(returned_doc_ids, start=1):
                if doc_id in expected_set:
                    rr = 1.0 / rank_idx
                    break
            reciprocal_rank = rr

        case_results.append(
            {
                "query_id": item["query_id"],
                "split": item["split"],
                "topic": item["topic"],
                "query": item["query"],
                "policy": policy.value,
                "expected_status": expected_status,
                "actual_status": result.status.value,
                "status_matched": status_matched and missing_fields_matched,
                "expected_document_ids": expected_doc_ids,
                "returned_document_ids": returned_doc_ids,
                "returned_headings": [h.chunk.heading for h in result.hits],
                "top_bm25_scores": [h.bm25_score for h in result.hits],
                "estimated_context_tokens": result.estimated_context_tokens,
                "latency_ms": result.latency_ms,
                "is_positive_query": is_positive_query,
                "hit_at_k": hit_at_k,
                "precision_at_k": round(precision_at_k, 4) if precision_at_k is not None else None,
                "recall_at_k": round(recall_at_k, 4) if recall_at_k is not None else None,
                "reciprocal_rank": round(reciprocal_rank, 4) if reciprocal_rank is not None else None,
                "jurisdiction_compliant": jurisdiction_compliant,
                "review_compliant": review_compliant,
                "date_compliant": date_compliant,
                "missing_information_fields": result.missing_information_fields,
                "governance_notices": result.governance_notices,
            }
        )

    def _summarize_subset(rows: list[dict[str, Any]]) -> dict[str, Any]:
        pos = [r for r in rows if r["is_positive_query"]]
        neg = [r for r in rows if not r["is_positive_query"]]
        latencies = [r["latency_ms"] for r in rows]
        ctx_tokens = [r["estimated_context_tokens"] for r in pos if r["estimated_context_tokens"] > 0]
        return {
            "total_queries": len(rows),
            "positive_queries": len(pos),
            "guardrail_negative_queries": len(neg),
            "hit_rate_at_k": round(sum(r["hit_at_k"] for r in pos) / len(pos), 4) if pos else None,
            "precision_at_k": round(sum(r["precision_at_k"] for r in pos) / len(pos), 4) if pos else None,
            "recall_at_k": round(sum(r["recall_at_k"] for r in pos) / len(pos), 4) if pos else None,
            "mrr": round(sum(r["reciprocal_rank"] for r in pos) / len(pos), 4) if pos else None,
            "guardrail_accuracy": (
                round(sum(1 for r in neg if r["status_matched"]) / len(neg), 4) if neg else None
            ),
            "jurisdiction_compliance_rate": round(
                sum(1 for r in rows if r["jurisdiction_compliant"]) / len(rows), 4
            ),
            "review_status_compliance_rate": round(
                sum(1 for r in rows if r["review_compliant"]) / len(rows), 4
            ),
            "date_filter_compliance_rate": round(
                sum(1 for r in rows if r["date_compliant"]) / len(rows), 4
            ),
            "avg_latency_ms": round(sum(latencies) / len(latencies), 3) if latencies else 0.0,
            "max_latency_ms": round(max(latencies), 3) if latencies else 0.0,
            "avg_context_tokens": round(sum(ctx_tokens) / len(ctx_tokens), 1) if ctx_tokens else 0.0,
            "max_context_tokens": max(ctx_tokens) if ctx_tokens else 0,
        }

    dev_rows = [r for r in case_results if r["split"] == "development"]
    held_out_rows = [r for r in case_results if r["split"] == "held_out"]

    return {
        "benchmark_name": payload["dataset_name"],
        "as_of_date": as_of.isoformat(),
        "top_k": top_k,
        "max_context_tokens_budget": max_context_tokens,
        "resource_metrics": retriever.index.metrics.model_dump(mode="json"),
        "overall_summary": _summarize_subset(case_results),
        "development_summary": _summarize_subset(dev_rows),
        "held_out_summary": _summarize_subset(held_out_rows),
        "cases": case_results,
    }


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Run Finance Copilot Phase 4.2 offline retrieval benchmark or ad-hoc query."
    )
    parser.add_argument("--knowledge-dir", type=Path, default=DEFAULT_KNOWLEDGE_DATA_DIR)
    parser.add_argument("--benchmark", type=Path, default=DEFAULT_BENCHMARK_PATH)
    parser.add_argument("--top-k", type=int, default=3)
    parser.add_argument("--max-context-tokens", type=int, default=650)
    parser.add_argument("--query", type=str, default=None, help="Run a single ad-hoc retrieval query.")
    parser.add_argument("--jurisdiction", type=str, default=None, choices=["in", "us", "jurisdiction_neutral"])
    parser.add_argument("--tax-year", type=str, default=None)
    parser.add_argument("--preview", action="store_true", help="Use development_preview policy for --query.")
    parser.add_argument("--json", action="store_true", dest="output_json")
    args = parser.parse_args()

    catalog = KnowledgeCatalog.from_directory(
        args.knowledge_dir,
        as_of_date=date(2026, 12, 12),
        strict=True,
    )
    retriever = LocalKnowledgeRetriever(catalog)

    if args.query:
        filters = RetrievalFilters(
            policy=RetrievalPolicy.DEVELOPMENT_PREVIEW if args.preview else RetrievalPolicy.STRICT,
            jurisdiction=Jurisdiction(args.jurisdiction) if args.jurisdiction else None,
            requested_tax_or_financial_year=args.tax_year,
            as_of_date=date(2026, 12, 12),
            top_k=args.top_k,
            max_context_tokens=args.max_context_tokens,
        )
        result = retriever.retrieve(args.query, filters=filters)
        print(json.dumps(result.model_dump(mode="json"), indent=2, ensure_ascii=False))
        return 0

    report = evaluate_retrieval_benchmark(
        retriever=retriever,
        benchmark_path=args.benchmark,
        top_k=args.top_k,
        max_context_tokens=args.max_context_tokens,
    )

    if args.output_json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
        return 0

    rm = report["resource_metrics"]
    ov = report["overall_summary"]
    dv = report["development_summary"]
    ho = report["held_out_summary"]

    print("=== Finance Copilot — Phase 4.2 Local Retrieval Benchmark Report ===")
    print(
        f"Corpus & Chunks      : {rm['total_source_documents']} docs ({rm['total_source_bytes']:,} bytes) -> "
        f"{rm['total_chunks']} chunks (min={rm['min_chunk_tokens']}, avg={rm['average_chunk_tokens']}, max={rm['max_chunk_tokens']} est. tokens)"
    )
    print(
        f"Index Performance    : vocab={rm['vocabulary_size']} terms | build={rm['index_build_time_ms']:.3f} ms | "
        f"est. RAM={rm['estimated_index_memory_bytes']:,} bytes ({rm['estimated_index_memory_bytes']/1024/1024:.2f} MB)"
    )
    print("-" * 78)
    print(
        f"OVERALL  ({ov['total_queries']} q) : Hit@{report['top_k']}={ov['hit_rate_at_k']:.2%} | "
        f"P@{report['top_k']}={ov['precision_at_k']:.2%} | R@{report['top_k']}={ov['recall_at_k']:.2%} | "
        f"MRR={ov['mrr']:.4f} | Guardrails={ov['guardrail_accuracy']:.2%}"
    )
    print(
        f"  DEV    ({dv['total_queries']} q) : Hit@{report['top_k']}={dv['hit_rate_at_k']:.2%} | "
        f"P@{report['top_k']}={dv['precision_at_k']:.2%} | R@{report['top_k']}={dv['recall_at_k']:.2%} | "
        f"MRR={dv['mrr']:.4f}"
    )
    print(
        f"  HELD   ({ho['total_queries']} q) : Hit@{report['top_k']}={ho['hit_rate_at_k']:.2%} | "
        f"P@{report['top_k']}={ho['precision_at_k']:.2%} | R@{report['top_k']}={ho['recall_at_k']:.2%} | "
        f"MRR={ho['mrr']:.4f} | Guardrails={ho['guardrail_accuracy']:.2%}"
    )
    print(
        f"Compliance           : Jurisdiction={ov['jurisdiction_compliance_rate']:.2%} | "
        f"ReviewStatus={ov['review_status_compliance_rate']:.2%} | DateFilter={ov['date_filter_compliance_rate']:.2%}"
    )
    print(
        f"Latency & Context    : avg={ov['avg_latency_ms']:.3f} ms (max {ov['max_latency_ms']:.3f} ms) | "
        f"avg_ctx={ov['avg_context_tokens']:.1f} tokens (max {ov['max_context_tokens']} / budget {report['max_context_tokens_budget']})"
    )
    print("-" * 78)
    for row in report["cases"]:
        tag = "OK" if (row["status_matched"] and (row["hit_at_k"] in (None, 1.0)) and row["jurisdiction_compliant"] and row["review_compliant"] and row["date_compliant"]) else "MISS"
        print(
            f"[{tag:4s}] {row['query_id']} ({row['split'][:4]:4s} | {row['topic']:28s}) "
            f"status={row['actual_status']:22s} docs={row['returned_document_ids']} "
            f"scores={row['top_bm25_scores']} ctx={row['estimated_context_tokens']:3d}t {row['latency_ms']:.2f}ms"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
