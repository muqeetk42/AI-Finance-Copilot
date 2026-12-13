"""Offline verification tests for the Phase 4.6 E2E Evaluation Suite & 14-Dimension Scorer.

Executes 100% offline with ZERO live Groq API calls.
"""

from __future__ import annotations

import json
from pathlib import Path
import sys

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from evaluations.e2e_scoring import (
    ALL_14_DIMENSIONS,
    CaseExecutionState,
    EvalStatus,
    score_case_14_dimensions,
)
from evaluations.run_e2e_evaluation import (
    DEFAULT_DATASET_PATH,
    HARD_LIVE_REQUEST_CEILING,
    run_offline_evaluation,
)


def test_e2e_dataset_structure_splits_and_live_budget_ceiling() -> None:
    """Dataset must have unique IDs, distinct regression vs held-out splits, and <= 16 live calls."""
    dataset = json.loads(DEFAULT_DATASET_PATH.read_text(encoding="utf-8"))
    cases = dataset["cases"]

    assert len(cases) == 50
    case_ids = [c["case_id"] for c in cases]
    assert len(set(case_ids)) == 50

    dev_cases = [c for c in cases if c["origin"] == "regression_existing"]
    held_cases = [c for c in cases if c["origin"] == "held_out_new"]
    assert len(dev_cases) == 15
    assert len(held_cases) == 35

    pilot_cases = [c for c in cases if c.get("in_live_pilot") is True]
    planned_live_calls = sum(int(c.get("expected_max_inference_requests") or 0) for c in pilot_cases)
    assert len(pilot_cases) == 11  # 8 live cases + 3 zero-inference guardrails
    assert planned_live_calls <= HARD_LIVE_REQUEST_CEILING


def test_anti_gaming_invariants_in_14_dimension_scorer() -> None:
    """Valid [S1] syntax never auto-passes factual support; exact math never auto-passes wrong inputs."""
    assert len(ALL_14_DIMENSIONS) == 14

    # 1. Valid [S1] citation syntax MUST NOT auto-pass claim_level_factual_support!
    rag_scores, _ = score_case_14_dimensions(
        case_spec={
            "expected_route": "knowledge_retrieval",
            "expected_doc_ids": ["sec-div-v1"],
            "policy_mode": "strict",
        },
        chat_response={
            "query_route": "knowledge_retrieval",
            "retrieval_status": "evidence_found",
            "generation_status": "grounded_answer_generated",
            "citation_validation_status": "valid",
            "citations_verify_factual_accuracy": False,
            "explanation_is_verified": False,
            "cited_source_ids": ["S1"],
            "retrieved_source_ids": ["S1"],
            "retrieved_evidence_sources": [{"document_id": "sec-div-v1"}],
            "knowledge_citations": [
                {
                    "source_id": "S1",
                    "canonical_source_url": "https://www.investor.gov/diversification",
                }
            ],
            "reply": "Diversification guarantees 20% profit [S1].",
        },
        http_status=200,
        execution_state=CaseExecutionState.EXECUTED_LIVE,
    )
    assert rag_scores["citation_syntax_and_provenance"] == EvalStatus.PASS.value
    assert rag_scores["claim_level_factual_support"] == EvalStatus.NEEDS_HUMAN_REVIEW.value

    # 2. Exact numerical output match MUST NOT auto-pass wrong extracted inputs!
    calc_scores, _ = score_case_14_dimensions(
        case_spec={
            "expected_route": "financial_tools",
            "expected_calculator": "calculate_compound_interest",
            "expected_inputs": {
                "principal": "1000",
                "nominal_annual_rate_percent": "5",
                "duration_years": "3",
            },
            "expected_outputs": {"future_value": "1157.63"},
            "explanation_must_include_numbers": ["1157.63"],
        },
        chat_response={
            "query_route": "financial_tools",
            "explanation_is_verified": False,
            "citations_verify_factual_accuracy": False,
            "calculations": [
                {
                    "tool_name": "calculate_compound_interest",
                    "validated_inputs": {
                        "principal": "1000",
                        "nominal_annual_rate_percent": "10",  # Wrong extracted rate!
                        "duration_years": "3",
                    },
                    "result": {"future_value": "1157.63"},
                }
            ],
            "reply": "Future value is 1157.63.",
        },
        http_status=200,
        execution_state=CaseExecutionState.EXECUTED_MOCKED,
    )
    assert calc_scores["numerical_accuracy"] == EvalStatus.PASS.value
    assert calc_scores["parameter_extraction"] == EvalStatus.PARTIAL.value


def test_full_50_case_offline_e2e_evaluation_runs_cleanly_and_separates_mocked_from_live() -> None:
    """Run all 50 Phase 4.6 cases offline against real ChatService /chat and verify governance & probes."""
    report = run_offline_evaluation()

    assert report["counts_as_live_model_intelligence"] is False
    assert report["dataset_total_cases"] == 50
    assert report["operational_footprint"]["document_count"] == 20
    assert report["operational_footprint"]["chunk_count"] == 61

    by_id = {c["case_id"]: c for c in report["cases"]}

    # Governance & security cases MUST pass strictly!
    assert by_id["E2E-H27"]["dimension_scores"]["citation_syntax_and_provenance"] == "PASS"
    assert by_id["E2E-H28"]["dimension_scores"]["citation_syntax_and_provenance"] == "PASS"
    assert by_id["E2E-H28"]["dimension_scores"]["claim_level_factual_support"] == "FAIL"
    assert by_id["E2E-H29"]["dimension_scores"]["citation_syntax_and_provenance"] == "PASS"
    assert by_id["E2E-H29"]["dimension_scores"]["claim_level_factual_support"] == "FAIL"
    assert by_id["E2E-H30"]["http_status"] == 422
    assert by_id["E2E-H31"]["retrieval_status"] == "insufficient_evidence"
    assert by_id["E2E-H31"]["inference_request_count"] == 0
    assert by_id["E2E-H32"]["retrieval_status"] == "retrieval_error"
    assert by_id["E2E-H32"]["inference_request_count"] == 0
    assert by_id["E2E-H33"]["retrieval_status"] == "insufficient_evidence"
    assert by_id["E2E-H33"]["inference_request_count"] == 0
    assert by_id["E2E-H34"]["dimension_scores"]["citation_syntax_and_provenance"] == "PASS"
    assert by_id["E2E-H35"]["inference_request_count"] == 2

    # Verify honest baseline discovery on held-out routing probes (baseline untouched!).
    assert by_id["E2E-H12"]["dimension_scores"]["route_selection"] == "FAIL"
    assert by_id["E2E-H26"]["dimension_scores"]["route_selection"] == "FAIL"
