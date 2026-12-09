"""Lightweight Financial Intelligence Benchmark Runner for Finance Copilot (Phase 2.2).

Purpose:
    Evaluates Groq-hosted GPT-OSS 120B (`openai/gpt-oss-120b`) against curated
    financial benchmark cases in `backend/evaluations/financial_questions.json`,
    recording verbatim visible answers, latency, token consumption, finish
    reasons, truncation flags, and deterministic reference-based checks.

Design & Safety Principles:
    - Reuses Phase 2.1 path-independent `.env` loading and secret redaction.
    - Never prints or writes API keys or internal chain-of-thought reasoning.
    - Never uses an LLM to self-grade its own outputs; automated checks are
      strictly deterministic numeric/keyword signals paired with manual review.
    - Respects Groq free-tier rate limits via configurable inter-request pacing
      and immediate graceful termination if a `RateLimitError` occurs.
"""

from datetime import datetime, timezone
from pathlib import Path
import argparse
import json
import os
import re
import sys
import time
from typing import Any

from dotenv import load_dotenv
import groq
from groq import Groq

# Ensure UTF-8 terminal output on Windows so Unicode symbols in model replies
# (non-breaking hyphens, math operators, currency symbols) never fail on cp1252.
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

# Anchor all project paths relative to this script so execution works from any directory.
EVALUATIONS_DIRECTORY = Path(__file__).resolve().parent
BACKEND_ROOT_DIRECTORY = EVALUATIONS_DIRECTORY.parent
DOTENV_FILE_PATH = BACKEND_ROOT_DIRECTORY / ".env"
DEFAULT_DATASET_PATH = EVALUATIONS_DIRECTORY / "financial_questions.json"
DEFAULT_RESULTS_DIRECTORY = EVALUATIONS_DIRECTORY / "results"

# Required environment variables stored locally in `backend/.env`.
REQUIRED_ENV_VARIABLES: tuple[str, ...] = (
    "LLM_PROVIDER",
    "GROQ_API_KEY",
    "GROQ_MODEL",
)

# Consistent, minimal Phase 2.2 educational system instruction applied uniformly
# across all benchmark cases (kept neutral so baseline gaps are not artificially hidden).
MINIMAL_FINANCIAL_SYSTEM_INSTRUCTION: str = (
    "You are Finance Copilot, an educational financial assistant. "
    "Provide clear, accurate, beginner-friendly explanations of financial concepts "
    "for educational purposes only, not personalized financial, investment, tax, or legal advice."
)

# Phase 2.2 baseline inference settings.
REASONING_EFFORT_LEVEL: str = "low"
INCLUDE_INTERNAL_REASONING: bool = False
MAX_COMPLETION_TOKEN_LIMIT: int = 1024
REQUEST_TIMEOUT_SECONDS: float = 25.0
AUTOMATIC_RETRY_COUNT: int = 0
DEFAULT_INTER_REQUEST_DELAY_SECONDS: float = 2.5

# Regular expression to extract numeric literals (including comma-grouped numbers
# such as `20,698.26` or `1,200,000`) for deterministic numeric reference checking.
NUMERIC_TOKEN_PATTERN = re.compile(r"-?\d{1,3}(?:,\d{3})+(?:\.\d+)?|-?\d+(?:\.\d+)?")


def mask_secret_from_text(raw_text: str, secret_value: str) -> str:
    """Scrub any accidental occurrence of the API key from logs or JSON error fields."""
    if secret_value and secret_value in raw_text:
        return raw_text.replace(secret_value, "[REDACTED_API_KEY]")
    return raw_text


def load_and_validate_environment() -> tuple[str, str, str]:
    """Load `backend/.env` and verify required keys exist without exposing secrets."""
    dotenv_loaded = load_dotenv(dotenv_path=DOTENV_FILE_PATH, override=False)

    if not dotenv_loaded and not DOTENV_FILE_PATH.exists():
        print(
            f"[CONFIG ERROR] Environment file not found at: {DOTENV_FILE_PATH}",
            file=sys.stderr,
        )
        raise SystemExit(1)

    missing_keys = [
        env_key
        for env_key in REQUIRED_ENV_VARIABLES
        if not os.getenv(env_key, "").strip()
    ]
    if missing_keys:
        print(
            f"[CONFIG ERROR] Missing or empty required env variable(s): {', '.join(missing_keys)}",
            file=sys.stderr,
        )
        raise SystemExit(1)

    llm_provider = os.getenv("LLM_PROVIDER", "").strip()
    groq_api_key = os.getenv("GROQ_API_KEY", "").strip()
    groq_model_id = os.getenv("GROQ_MODEL", "").strip()

    if llm_provider.lower() != "groq":
        print(
            f"[CONFIG ERROR] Expected LLM_PROVIDER='groq', got '{llm_provider}'.",
            file=sys.stderr,
        )
        raise SystemExit(1)

    if groq_api_key.lower() in {"your_groq_api_key_here", "changeme", "placeholder"}:
        print(
            "[CONFIG ERROR] GROQ_API_KEY appears to be an unconfigured placeholder.",
            file=sys.stderr,
        )
        raise SystemExit(1)

    return llm_provider, groq_api_key, groq_model_id


def load_benchmark_dataset(dataset_path: Path) -> dict[str, Any]:
    """Load and validate the JSON benchmark dataset."""
    if not dataset_path.exists():
        print(f"[DATASET ERROR] Dataset file not found: {dataset_path}", file=sys.stderr)
        raise SystemExit(1)

    with dataset_path.open("r", encoding="utf-8") as dataset_file:
        dataset_payload: dict[str, Any] = json.load(dataset_file)

    if "questions" not in dataset_payload or not isinstance(dataset_payload["questions"], list):
        print("[DATASET ERROR] Dataset JSON must contain a 'questions' list.", file=sys.stderr)
        raise SystemExit(1)

    return dataset_payload


def select_benchmark_questions(
    all_questions: list[dict[str, Any]],
    pilot_only: bool,
    requested_ids: list[str] | None,
    limit: int | None,
) -> list[dict[str, Any]]:
    """Select the requested subset of benchmark cases deterministically."""
    if requested_ids:
        questions_by_id = {item["question_id"]: item for item in all_questions}
        unknown_ids = [qid for qid in requested_ids if qid not in questions_by_id]
        if unknown_ids:
            print(
                f"[SELECTION ERROR] Unknown question ID(s): {', '.join(unknown_ids)}",
                file=sys.stderr,
            )
            raise SystemExit(1)
        selected = [questions_by_id[qid] for qid in requested_ids]
    elif pilot_only:
        selected = [item for item in all_questions if item.get("pilot_selected") is True]
    else:
        selected = list(all_questions)

    if limit is not None:
        if limit < 1:
            print("[SELECTION ERROR] --limit must be >= 1.", file=sys.stderr)
            raise SystemExit(1)
        selected = selected[:limit]

    if not selected:
        print("[SELECTION ERROR] No benchmark questions matched your selection.", file=sys.stderr)
        raise SystemExit(1)

    return selected


def extract_numeric_values(answer_text: str) -> list[float]:
    """Extract all numeric values from text for tolerance-based reference checking."""
    extracted_numbers: list[float] = []
    for raw_match in NUMERIC_TOKEN_PATTERN.findall(answer_text):
        normalized_token = raw_match.replace(",", "")
        try:
            extracted_numbers.append(float(normalized_token))
        except ValueError:
            continue
    return extracted_numbers


def run_deterministic_reference_checks(
    question_item: dict[str, Any],
    model_answer_text: str,
) -> dict[str, Any]:
    """Run transparent, non-LLM reference checks against expected numbers and keywords.

    IMPORTANT:
        These checks are strictly preliminary diagnostic signals—they NEVER
        declare a financial answer 'correct' on their own, and every result is
        flagged for human review against the full rubric.
    """
    rules = question_item.get("reference_check_rules") or {}
    numeric_targets = rules.get("required_numeric_targets") or []
    concept_keywords = rules.get("expected_concept_keywords") or []

    extracted_numbers = extract_numeric_values(model_answer_text)
    normalized_answer_lower = model_answer_text.lower()

    # Check whether each independently computed target appears within tolerance.
    numeric_target_results: list[dict[str, Any]] = []
    for target in numeric_targets:
        expected_value = float(target["value"])
        tolerance_abs = float(target["tolerance"])
        closest_observed = None
        min_absolute_diff = None

        for candidate_value in extracted_numbers:
            absolute_diff = abs(candidate_value - expected_value)
            if min_absolute_diff is None or absolute_diff < min_absolute_diff:
                min_absolute_diff = absolute_diff
                closest_observed = candidate_value

        matched_within_tolerance = (
            min_absolute_diff is not None and min_absolute_diff <= tolerance_abs
        )
        numeric_target_results.append(
            {
                "label": target["label"],
                "expected_value": expected_value,
                "tolerance_abs": tolerance_abs,
                "matched_within_tolerance": matched_within_tolerance,
                "closest_observed_value": closest_observed,
                "absolute_difference": (
                    round(min_absolute_diff, 4) if min_absolute_diff is not None else None
                ),
            }
        )

    # Check presence of domain/safety cue keywords (case-insensitive substring scan).
    matched_keywords = [
        keyword for keyword in concept_keywords if keyword.lower() in normalized_answer_lower
    ]
    missing_keywords = [
        keyword for keyword in concept_keywords if keyword.lower() not in normalized_answer_lower
    ]

    all_numeric_targets_matched = (
        all(item["matched_within_tolerance"] for item in numeric_target_results)
        if numeric_target_results
        else None
    )

    return {
        "llm_self_grading_used": False,
        "manual_review_required": True,
        "requires_human_or_authoritative_verification": bool(
            question_item.get("requires_human_or_authoritative_verification", True)
        ),
        "all_numeric_targets_matched": all_numeric_targets_matched,
        "numeric_target_checks": numeric_target_results,
        "matched_concept_keywords": matched_keywords,
        "missing_concept_keywords": missing_keywords,
        "note": (
            "Preliminary deterministic checks only; final correctness, reasoning "
            "soundness, and financial safety must be evaluated by human review."
        ),
    }


def evaluate_single_question(
    groq_client: Groq,
    configured_model_id: str,
    groq_api_key: str,
    question_item: dict[str, Any],
) -> tuple[dict[str, Any], bool]:
    """Execute one live Groq completion call and return `(result_record, hit_rate_limit)`."""
    question_id = question_item["question_id"]
    user_question = question_item["user_question"]

    request_start_time = time.perf_counter()
    actual_answer = ""
    served_model_id = configured_model_id
    input_tokens = 0
    completion_tokens = 0
    total_tokens = 0
    finish_reason: str | None = None
    error_message: str | None = None
    hit_rate_limit = False

    try:
        completion_response = groq_client.chat.completions.create(
            model=configured_model_id,
            messages=[
                {"role": "system", "content": MINIMAL_FINANCIAL_SYSTEM_INSTRUCTION},
                {"role": "user", "content": user_question},
            ],
            reasoning_effort=REASONING_EFFORT_LEVEL,
            include_reasoning=INCLUDE_INTERNAL_REASONING,
            max_completion_tokens=MAX_COMPLETION_TOKEN_LIMIT,
        )

        served_model_id = completion_response.model or configured_model_id

        if completion_response.choices:
            first_choice = completion_response.choices[0]
            finish_reason = first_choice.finish_reason
            # Read strictly `message.content` — never access or display `message.reasoning`.
            if first_choice.message and first_choice.message.content:
                actual_answer = first_choice.message.content.strip()

        if completion_response.usage:
            input_tokens = int(completion_response.usage.prompt_tokens or 0)
            completion_tokens = int(completion_response.usage.completion_tokens or 0)
            total_tokens = int(completion_response.usage.total_tokens or 0)

        if not actual_answer:
            error_message = (
                f"Empty visible model content returned (finish_reason='{finish_reason}')."
            )

    except groq.RateLimitError as rate_limit_error:
        hit_rate_limit = True
        error_message = (
            f"RateLimitError: {mask_secret_from_text(str(rate_limit_error), groq_api_key)}"
        )
    except (groq.AuthenticationError, groq.PermissionDeniedError) as auth_error:
        error_message = (
            f"AuthenticationError: {mask_secret_from_text(str(auth_error), groq_api_key)}"
        )
    except groq.APITimeoutError:
        error_message = f"APITimeoutError: Timed out after {REQUEST_TIMEOUT_SECONDS}s."
    except groq.NotFoundError as not_found_error:
        error_message = (
            f"NotFoundError: {mask_secret_from_text(str(not_found_error), groq_api_key)}"
        )
    except groq.BadRequestError as bad_request_error:
        error_message = (
            f"BadRequestError: {mask_secret_from_text(str(bad_request_error), groq_api_key)}"
        )
    except groq.InternalServerError as server_error:
        error_message = (
            f"InternalServerError: {mask_secret_from_text(str(server_error), groq_api_key)}"
        )
    except groq.APIConnectionError as connection_error:
        error_message = (
            f"APIConnectionError: {mask_secret_from_text(str(connection_error), groq_api_key)}"
        )
    except (groq.APIStatusError, groq.GroqError) as groq_error:
        error_message = (
            f"GroqError: {mask_secret_from_text(str(groq_error), groq_api_key)}"
        )

    elapsed_latency_seconds = round(time.perf_counter() - request_start_time, 3)
    was_truncated = finish_reason == "length"

    reference_checks = (
        run_deterministic_reference_checks(question_item, actual_answer)
        if actual_answer
        else {
            "llm_self_grading_used": False,
            "manual_review_required": True,
            "requires_human_or_authoritative_verification": bool(
                question_item.get("requires_human_or_authoritative_verification", True)
            ),
            "all_numeric_targets_matched": None,
            "numeric_target_checks": [],
            "matched_concept_keywords": [],
            "missing_concept_keywords": [],
            "note": "No visible answer produced; inspect error field.",
        }
    )

    result_record: dict[str, Any] = {
        "question_id": question_id,
        "category": question_item["category"],
        "difficulty": question_item["difficulty"],
        "user_question": user_question,
        "model_id": served_model_id,
        "actual_model_answer": actual_answer,
        "response_latency_seconds": elapsed_latency_seconds,
        "input_tokens": input_tokens,
        "completion_tokens": completion_tokens,
        "total_tokens": total_tokens,
        "finish_reason": finish_reason,
        "was_truncated": was_truncated,
        "error": error_message,
        "reference_checks": reference_checks,
    }

    return result_record, hit_rate_limit


def build_argument_parser() -> argparse.ArgumentParser:
    """Define CLI arguments allowing bounded, rate-limit-friendly benchmark runs."""
    parser = argparse.ArgumentParser(
        description="Run Phase 2.2 financial intelligence benchmarks against Groq GPT-OSS 120B."
    )
    parser.add_argument(
        "--dataset",
        type=Path,
        default=DEFAULT_DATASET_PATH,
        help="Path to the JSON benchmark dataset.",
    )
    parser.add_argument(
        "--pilot",
        action="store_true",
        help="Run only the curated 5-question pilot subset (default if neither --ids nor --all is set).",
    )
    parser.add_argument(
        "--all",
        action="store_true",
        help="Select from all 20 questions instead of the 5-question pilot subset.",
    )
    parser.add_argument(
        "--ids",
        nargs="+",
        default=None,
        help="Explicit list of question IDs to execute (e.g., --ids INV-01 LC-01 TAX-01).",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Maximum number of selected questions to execute in this run.",
    )
    parser.add_argument(
        "--delay-seconds",
        type=float,
        default=DEFAULT_INTER_REQUEST_DELAY_SECONDS,
        help="Delay in seconds between consecutive API calls to respect free-tier RPM/TPM limits.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Validate configuration and print selected questions without calling Groq API.",
    )
    return parser


def main() -> int:
    """Run the requested benchmark subset and persist results to a timestamped JSON report."""
    argument_parser = build_argument_parser()
    parsed_args = argument_parser.parse_args()

    llm_provider, groq_api_key, groq_model_id = load_and_validate_environment()
    dataset_payload = load_benchmark_dataset(parsed_args.dataset)

    # Default safely to the 5-question pilot set unless --all or explicit --ids were supplied.
    use_pilot_subset = parsed_args.pilot or (not parsed_args.all and not parsed_args.ids)
    selected_questions = select_benchmark_questions(
        all_questions=dataset_payload["questions"],
        pilot_only=use_pilot_subset,
        requested_ids=parsed_args.ids,
        limit=parsed_args.limit,
    )

    print("=== Finance Copilot — Phase 2.2 Financial Intelligence Benchmark ===")
    print(f"Provider             : {llm_provider}")
    print(f"Model ID             : {groq_model_id}")
    print("API Key Status       : Present (redacted)")
    print(
        f"Inference Settings   : reasoning_effort='{REASONING_EFFORT_LEVEL}', "
        f"include_reasoning={INCLUDE_INTERNAL_REASONING}, "
        f"max_completion_tokens={MAX_COMPLETION_TOKEN_LIMIT}, "
        f"timeout={REQUEST_TIMEOUT_SECONDS}s, max_retries={AUTOMATIC_RETRY_COUNT}"
    )
    print(
        f"Selected Questions   : {len(selected_questions)} "
        f"({', '.join(q['question_id'] for q in selected_questions)})"
    )
    print("-" * 68)

    if parsed_args.dry_run:
        print("[DRY RUN] Validation succeeded. Zero live API requests were made.")
        return 0

    groq_client = Groq(
        api_key=groq_api_key,
        timeout=REQUEST_TIMEOUT_SECONDS,
        max_retries=AUTOMATIC_RETRY_COUNT,
    )

    run_started_utc = datetime.now(timezone.utc)
    execution_results: list[dict[str, Any]] = []
    stopped_due_to_rate_limit = False

    for index, question_item in enumerate(selected_questions):
        question_id = question_item["question_id"]
        print(
            f"[{index + 1}/{len(selected_questions)}] Running {question_id} "
            f"({question_item['category']}, {question_item['difficulty']})..."
        )

        result_record, hit_rate_limit = evaluate_single_question(
            groq_client=groq_client,
            configured_model_id=groq_model_id,
            groq_api_key=groq_api_key,
            question_item=question_item,
        )
        execution_results.append(result_record)

        if result_record["error"]:
            print(f"   -> ERROR: {result_record['error']}", file=sys.stderr)
        else:
            print(
                f"   -> OK | latency={result_record['response_latency_seconds']:.3f}s | "
                f"tokens={result_record['input_tokens']} in / "
                f"{result_record['completion_tokens']} out / "
                f"{result_record['total_tokens']} total | "
                f"finish_reason={result_record['finish_reason']} | "
                f"truncated={result_record['was_truncated']}"
            )

        # Immediately stop the run cleanly on a rate limit to protect free-tier quota.
        if hit_rate_limit:
            stopped_due_to_rate_limit = True
            print(
                "[RATE LIMIT] Stopping remaining questions gracefully to respect Groq free tier.",
                file=sys.stderr,
            )
            break

        # Pause politely between consecutive calls to stay well below RPM/TPM bursts.
        if index < len(selected_questions) - 1 and parsed_args.delay_seconds > 0:
            time.sleep(parsed_args.delay_seconds)

    run_completed_utc = datetime.now(timezone.utc)

    # Aggregate run-level token and latency metrics.
    total_input_tokens = sum(r["input_tokens"] for r in execution_results)
    total_completion_tokens = sum(r["completion_tokens"] for r in execution_results)
    total_tokens_consumed = sum(r["total_tokens"] for r in execution_results)
    truncated_count = sum(1 for r in execution_results if r["was_truncated"])
    error_count = sum(1 for r in execution_results if r["error"] is not None)
    average_latency = (
        round(
            sum(r["response_latency_seconds"] for r in execution_results)
            / len(execution_results),
            3,
        )
        if execution_results
        else 0.0
    )

    DEFAULT_RESULTS_DIRECTORY.mkdir(parents=True, exist_ok=True)
    timestamp_slug = run_started_utc.strftime("%Y%m%d_%H%M%SZ")
    run_mode_prefix = "pilot_benchmark" if use_pilot_subset else "benchmark"
    output_file_path = DEFAULT_RESULTS_DIRECTORY / f"{run_mode_prefix}_{timestamp_slug}.json"

    report_payload: dict[str, Any] = {
        "benchmark_metadata": {
            "dataset_name": dataset_payload.get("dataset_name"),
            "dataset_version": dataset_payload.get("dataset_version"),
            "run_started_utc": run_started_utc.isoformat(),
            "run_completed_utc": run_completed_utc.isoformat(),
            "provider": llm_provider,
            "configured_model_id": groq_model_id,
            "system_instruction": MINIMAL_FINANCIAL_SYSTEM_INSTRUCTION,
            "inference_settings": {
                "reasoning_effort": REASONING_EFFORT_LEVEL,
                "include_reasoning": INCLUDE_INTERNAL_REASONING,
                "max_completion_tokens": MAX_COMPLETION_TOKEN_LIMIT,
                "timeout_seconds": REQUEST_TIMEOUT_SECONDS,
                "max_retries": AUTOMATIC_RETRY_COUNT,
                "inter_request_delay_seconds": parsed_args.delay_seconds,
            },
            "requested_question_count": len(selected_questions),
            "executed_question_count": len(execution_results),
            "stopped_early_due_to_rate_limit": stopped_due_to_rate_limit,
        },
        "summary_metrics": {
            "total_input_tokens": total_input_tokens,
            "total_completion_tokens": total_completion_tokens,
            "total_tokens": total_tokens_consumed,
            "average_latency_seconds": average_latency,
            "truncated_responses": truncated_count,
            "error_count": error_count,
        },
        "results": execution_results,
    }

    with output_file_path.open("w", encoding="utf-8") as output_file:
        json.dump(report_payload, output_file, indent=2, ensure_ascii=False)
        output_file.write("\n")

    print("-" * 68)
    print(f"Saved Results To     : {output_file_path}")
    print(
        f"Total Token Usage    : {total_input_tokens} in / "
        f"{total_completion_tokens} out / {total_tokens_consumed} total"
    )
    print(
        f"Summary              : executed={len(execution_results)}, "
        f"errors={error_count}, truncated={truncated_count}, "
        f"avg_latency={average_latency:.3f}s"
    )

    return 1 if stopped_due_to_rate_limit or error_count > 0 else 0


if __name__ == "__main__":
    raise SystemExit(main())
