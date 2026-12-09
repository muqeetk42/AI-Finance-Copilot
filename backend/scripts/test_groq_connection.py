"""Standalone Groq / GPT-OSS 120B connection test for Finance Copilot (Phase 2.1).

Purpose:
    Verifies connectivity, authentication, latency, and token usage against Groq's
    hosted open-weight model (`openai/gpt-oss-120b` via `GROQ_MODEL`) before wiring
    any LLM code into the FastAPI application.

Security & Quota Safeguards:
    - Loads `backend/.env` deterministically via `Path(__file__).resolve()` so the
      script works from any current working directory.
    - Validates required environment variables without ever printing or logging
      secret values (`GROQ_API_KEY` or raw `.env` contents).
    - Uses `reasoning_effort="low"`, `include_reasoning=False`, `max_retries=0`,
      a bounded `max_completion_tokens` cap, and an explicit HTTP timeout to
      conserve free-tier quota and return only the final educational answer.
"""

from pathlib import Path
import os
import sys
import time

from dotenv import load_dotenv
import groq
from groq import Groq

# Ensure UTF-8 console output on Windows terminals so mathematical or typographic
# Unicode characters returned by the model never trigger cp1252 encoding errors.
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

# Resolve `backend/.env` relative to `backend/scripts/test_groq_connection.py`
# so execution succeeds whether invoked from the repo root, `backend/`, or `scripts/`.
BACKEND_ROOT_DIRECTORY = Path(__file__).resolve().parents[1]
DOTENV_FILE_PATH = BACKEND_ROOT_DIRECTORY / ".env"

# Required environment keys configured in `backend/.env`.
REQUIRED_ENV_VARIABLES: tuple[str, ...] = (
    "LLM_PROVIDER",
    "GROQ_API_KEY",
    "GROQ_MODEL",
)

# Minimal Phase 2.1 system prompt identifying Finance Copilot's educational role.
SYSTEM_INSTRUCTION: str = (
    "You are Finance Copilot, an educational financial assistant. "
    "Provide clear, accurate, beginner-friendly explanations of financial concepts "
    "for educational purposes only, not personalized financial advice."
)

# Exact Phase 2.1 verification question specified in the test plan.
TEST_USER_QUESTION: str = (
    "What is compound interest? Explain it in simple terms with a small numerical example."
)

# Conservative request parameters to protect free-tier rate and token quotas.
REQUEST_TIMEOUT_SECONDS: float = 25.0
AUTOMATIC_RETRY_COUNT: int = 0
REASONING_EFFORT_LEVEL: str = "low"
MAX_COMPLETION_TOKEN_LIMIT: int = 600


def mask_secret_from_text(raw_text: str, secret_value: str) -> str:
    """Scrub any accidental occurrence of the API key from error strings before printing."""
    if secret_value and secret_value in raw_text:
        return raw_text.replace(secret_value, "[REDACTED_API_KEY]")
    return raw_text


def load_and_validate_environment() -> tuple[str, str, str]:
    """Load `backend/.env` and verify required variables exist without leaking secrets.

    Returns:
        Tuple of `(llm_provider, groq_api_key, groq_model_id)`.

    Raises:
        SystemExit: Exit code 1 if `.env` or any required variable is missing/invalid.
    """
    # Load variables from `backend/.env` without overriding explicit shell overrides.
    dotenv_found = load_dotenv(dotenv_path=DOTENV_FILE_PATH, override=False)

    if not dotenv_found and not DOTENV_FILE_PATH.exists():
        print(
            f"[CONFIG ERROR] Environment file not found at: {DOTENV_FILE_PATH}",
            file=sys.stderr,
        )
        raise SystemExit(1)

    # Check presence of every required variable while never logging secret values.
    missing_variable_names: list[str] = []
    for variable_name in REQUIRED_ENV_VARIABLES:
        variable_value = os.getenv(variable_name, "").strip()
        if not variable_value:
            missing_variable_names.append(variable_name)

    if missing_variable_names:
        formatted_missing = ", ".join(missing_variable_names)
        print(
            f"[CONFIG ERROR] Missing or empty required environment variable(s): {formatted_missing}",
            file=sys.stderr,
        )
        raise SystemExit(1)

    llm_provider = os.getenv("LLM_PROVIDER", "").strip()
    groq_api_key = os.getenv("GROQ_API_KEY", "").strip()
    groq_model_id = os.getenv("GROQ_MODEL", "").strip()

    # Confirm the configured provider matches this Groq-specific connection test.
    if llm_provider.lower() != "groq":
        print(
            f"[CONFIG ERROR] Expected LLM_PROVIDER='groq' for this test, got '{llm_provider}'.",
            file=sys.stderr,
        )
        raise SystemExit(1)

    # Reject placeholder values copied verbatim from `.env.example`.
    if groq_api_key.lower() in {"your_groq_api_key_here", "changeme", "placeholder"}:
        print(
            "[CONFIG ERROR] GROQ_API_KEY still contains a placeholder value. "
            "Please configure a valid key in backend/.env.",
            file=sys.stderr,
        )
        raise SystemExit(1)

    return llm_provider, groq_api_key, groq_model_id


def run_single_connection_test() -> int:
    """Execute a single standalone chat completion request against Groq and report metrics."""
    llm_provider, groq_api_key, groq_model_id = load_and_validate_environment()

    print("=== Finance Copilot — Phase 2.1 Standalone LLM Connection Test ===")
    print(f"Provider          : {llm_provider}")
    print(f"Model ID          : {groq_model_id}")
    print("API Key Status    : Present (redacted)")
    print(
        f"Request Settings  : reasoning_effort='{REASONING_EFFORT_LEVEL}', "
        f"max_completion_tokens={MAX_COMPLETION_TOKEN_LIMIT}, "
        f"timeout={REQUEST_TIMEOUT_SECONDS}s, max_retries={AUTOMATIC_RETRY_COUNT}"
    )
    print("-" * 66)

    # Initialize the official Groq client with retries disabled for deterministic testing.
    groq_client = Groq(
        api_key=groq_api_key,
        timeout=REQUEST_TIMEOUT_SECONDS,
        max_retries=AUTOMATIC_RETRY_COUNT,
    )

    # Measure wall-clock round-trip latency using a monotonic high-resolution timer.
    request_start_time = time.perf_counter()

    try:
        completion_response = groq_client.chat.completions.create(
            model=groq_model_id,
            messages=[
                {"role": "system", "content": SYSTEM_INSTRUCTION},
                {"role": "user", "content": TEST_USER_QUESTION},
            ],
            reasoning_effort=REASONING_EFFORT_LEVEL,
            include_reasoning=False,
            max_completion_tokens=MAX_COMPLETION_TOKEN_LIMIT,
        )
    except (groq.AuthenticationError, groq.PermissionDeniedError) as auth_error:
        safe_message = mask_secret_from_text(str(auth_error), groq_api_key)
        print(
            f"[AUTH ERROR] Invalid or unauthorized Groq credentials: {safe_message}",
            file=sys.stderr,
        )
        return 1
    except groq.RateLimitError as rate_limit_error:
        safe_message = mask_secret_from_text(str(rate_limit_error), groq_api_key)
        print(
            f"[RATE LIMIT ERROR] Groq free-tier quota or rate limit reached: {safe_message}",
            file=sys.stderr,
        )
        return 1
    except groq.APITimeoutError:
        print(
            f"[TIMEOUT ERROR] Request to Groq timed out after {REQUEST_TIMEOUT_SECONDS} seconds.",
            file=sys.stderr,
        )
        return 1
    except groq.NotFoundError as not_found_error:
        safe_message = mask_secret_from_text(str(not_found_error), groq_api_key)
        print(
            f"[MODEL ERROR] Configured model '{groq_model_id}' was not found or is unavailable: {safe_message}",
            file=sys.stderr,
        )
        return 1
    except groq.BadRequestError as bad_request_error:
        safe_message = mask_secret_from_text(str(bad_request_error), groq_api_key)
        print(
            f"[REQUEST ERROR] Groq rejected the request parameters or model '{groq_model_id}': {safe_message}",
            file=sys.stderr,
        )
        return 1
    except groq.InternalServerError as server_error:
        safe_message = mask_secret_from_text(str(server_error), groq_api_key)
        print(
            f"[SERVICE UNAVAILABLE] Groq upstream service or model '{groq_model_id}' is temporarily unavailable: {safe_message}",
            file=sys.stderr,
        )
        return 1
    except groq.APIConnectionError as connection_error:
        safe_message = mask_secret_from_text(str(connection_error), groq_api_key)
        print(
            f"[NETWORK ERROR] Failed to establish a network connection to Groq API: {safe_message}",
            file=sys.stderr,
        )
        return 1
    except (groq.APIStatusError, groq.GroqError) as api_error:
        safe_message = mask_secret_from_text(str(api_error), groq_api_key)
        print(
            f"[API ERROR] Unexpected Groq API failure: {safe_message}",
            file=sys.stderr,
        )
        return 1

    elapsed_seconds = time.perf_counter() - request_start_time

    # Extract only the final assistant answer (`message.content`), never internal reasoning.
    final_answer_text = ""
    if completion_response.choices and completion_response.choices[0].message.content:
        final_answer_text = completion_response.choices[0].message.content.strip()

    if not final_answer_text:
        finish_reason = (
            completion_response.choices[0].finish_reason
            if completion_response.choices
            else "unknown"
        )
        print(
            f"[RESPONSE WARNING] Model returned empty visible content (finish_reason='{finish_reason}').",
            file=sys.stderr,
        )
        return 1

    # Extract token accounting metrics reported by Groq.
    usage_metrics = completion_response.usage
    input_token_count = usage_metrics.prompt_tokens if usage_metrics else 0
    output_token_count = usage_metrics.completion_tokens if usage_metrics else 0
    total_token_count = usage_metrics.total_tokens if usage_metrics else 0
    served_model_id = completion_response.model or groq_model_id

    print("Connection Status : SUCCESS")
    print(f"Served Model      : {served_model_id}")
    print(f"Response Time     : {elapsed_seconds:.3f} seconds")
    print(f"Input Tokens      : {input_token_count}")
    print(f"Output Tokens     : {output_token_count}")
    print(f"Total Tokens      : {total_token_count}")
    print("-" * 66)
    print(f"Test Question     : {TEST_USER_QUESTION}\n")
    print("Final Model Answer:\n")
    print(final_answer_text)
    print("-" * 66)

    return 0


if __name__ == "__main__":
    raise SystemExit(run_single_connection_test())
