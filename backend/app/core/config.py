"""Application configuration and financial safety constants for Finance Copilot.

Loads environment variables from `backend/.env` reliably regardless of working
directory, exposes configurable LLM and multi-turn context limits, and never
logs or prints secret credentials.
"""

from pathlib import Path
import logging
import math
import os
from urllib.parse import urlsplit

from dotenv import load_dotenv

logger = logging.getLogger("finance_copilot.config")

# Resolve `backend/` relative to this module so `.env` loads from any working directory.
BACKEND_ROOT_DIRECTORY = Path(__file__).resolve().parents[2]
DOTENV_FILE_PATH = BACKEND_ROOT_DIRECTORY / ".env"

# Load local `.env` values without overriding explicitly set shell environment variables.
load_dotenv(dotenv_path=DOTENV_FILE_PATH, override=False)

# Placeholder values copied verbatim from `.env.example` are treated as unconfigured keys.
INVALID_API_KEY_PLACEHOLDERS: frozenset[str] = frozenset(
    {"your_groq_api_key_here", "changeme", "placeholder", "your_api_key_here"}
)

# Explicit allowlist of local development/test environments where `development_preview`
# knowledge governance is permitted. Staging, production, and unknown environments
# ALWAYS fail closed to `strict` (FC-011).
ALLOWED_PREVIEW_ENVIRONMENTS: frozenset[str] = frozenset(
    {"development", "dev", "local", "test", "testing"}
)

# Supported reasoning effort values accepted by GPT-OSS 120B on Groq.
ALLOWED_REASONING_EFFORTS: frozenset[str] = frozenset({"low", "medium", "high"})

# Default local Next.js browser origins used when local development CORS_ORIGINS is unset.
DEFAULT_LOCAL_CORS_ORIGINS: tuple[str, ...] = (
    "http://localhost:3000",
    "http://127.0.0.1:3000",
)


def _parse_boolean_env(variable_name: str, default_value: bool) -> bool:
    """Parse a boolean environment variable safely with a deterministic fallback."""
    raw_value = os.getenv(variable_name)
    if raw_value is None or not raw_value.strip():
        return default_value
    return raw_value.strip().lower() in {"1", "true", "yes", "on"}


def _parse_int_env(
    variable_name: str,
    default_value: int,
    minimum_value: int,
    maximum_value: int | None = None,
) -> int:
    """Parse an integer environment variable safely, enforcing explicit lower and upper bounds."""
    raw_value = os.getenv(variable_name)
    if raw_value is None or not raw_value.strip():
        return default_value
    try:
        parsed_value = int(raw_value.strip())
    except ValueError:
        logger.warning(
            "Invalid integer for %s; falling back to default %d.",
            variable_name,
            default_value,
        )
        return default_value
    bounded = max(parsed_value, minimum_value)
    if maximum_value is not None:
        if bounded > maximum_value:
            logger.warning(
                "%s=%d exceeded upper bound %d; clamped to %d.",
                variable_name,
                bounded,
                maximum_value,
                maximum_value,
            )
            bounded = maximum_value
    return bounded


def _parse_float_env(
    variable_name: str,
    default_value: float,
    minimum_value: float,
    maximum_value: float | None = None,
) -> float:
    """Parse a finite floating-point environment variable safely within explicit bounds."""
    raw_value = os.getenv(variable_name)
    if raw_value is None or not raw_value.strip():
        return default_value
    try:
        parsed_value = float(raw_value.strip())
    except ValueError:
        logger.warning(
            "Invalid float for %s; falling back to default %.2f.",
            variable_name,
            default_value,
        )
        return default_value
    if not math.isfinite(parsed_value):
        logger.warning(
            "Non-finite float for %s; falling back to default %.2f.",
            variable_name,
            default_value,
        )
        return default_value
    bounded = max(parsed_value, minimum_value)
    if maximum_value is not None:
        if bounded > maximum_value:
            logger.warning(
                "%s=%.2f exceeded upper bound %.2f; clamped to %.2f.",
                variable_name,
                bounded,
                maximum_value,
                maximum_value,
            )
            bounded = maximum_value
    return bounded


def _parse_cors_origins_env(
    raw_origins: str,
    *,
    environment_name: str,
) -> tuple[list[str], list[str]]:
    """Validate explicit http(s) CORS origins, rejecting wildcards, non-HTTP schemes, and paths.

    Returns `(valid_origins, rejected_entries)`. In local dev/test environments, an empty
    valid list falls back to local Next.js origins; in staging/production/unknown environments
    it fails closed to an empty list rather than permitting wildcard access.
    """
    valid_origins: list[str] = []
    rejected: list[str] = []
    seen: set[str] = set()

    for raw_entry in raw_origins.split(","):
        candidate = raw_entry.strip()
        if not candidate:
            continue
        if "*" in candidate:
            rejected.append(candidate)
            continue
        parsed = urlsplit(candidate)
        if (
            parsed.scheme not in {"http", "https"}
            or not parsed.netloc
            or parsed.hostname is None
            or parsed.username is not None
            or parsed.password is not None
            or parsed.query
            or parsed.fragment
            or parsed.path not in {"", "/"}
        ):
            rejected.append(candidate)
            continue
        normalized = f"{parsed.scheme}://{parsed.netloc}".rstrip("/")
        if normalized not in seen:
            seen.add(normalized)
            valid_origins.append(normalized)

    if rejected:
        logger.warning(
            "Rejected %d unsafe or malformed CORS_ORIGINS entry(ies) (wildcards/non-http schemes/paths blocked).",
            len(rejected),
        )

    if not valid_origins:
        if environment_name.strip().lower() in ALLOWED_PREVIEW_ENVIRONMENTS:
            valid_origins = list(DEFAULT_LOCAL_CORS_ORIGINS)
        else:
            valid_origins = []

    return valid_origins, rejected


# Supported server-side knowledge retrieval policies (`strict` is always default).
SUPPORTED_KNOWLEDGE_POLICIES: frozenset[str] = frozenset({"strict", "development_preview"})


def _parse_knowledge_policy_env(
    variable_name: str,
    *,
    environment_name: str,
) -> tuple[str, bool]:
    """Parse KNOWLEDGE_RETRIEVAL_POLICY safely using an explicit dev/test allowlist (FC-011).

    `development_preview` is allowed ONLY when `APP_ENV` is in `ALLOWED_PREVIEW_ENVIRONMENTS`
    (`development`, `dev`, `local`, `test`, `testing`). Staging, production, blank, and
    unknown environments always enforce `strict`.
    """
    raw_value = os.getenv(variable_name)
    normalized = raw_value.strip().lower() if raw_value and raw_value.strip() else "strict"
    if normalized not in SUPPORTED_KNOWLEDGE_POLICIES:
        logger.warning(
            "Unsupported %s='%s'; enforcing 'strict' knowledge governance policy.",
            variable_name,
            normalized,
        )
        return "strict", False

    env_normalized = environment_name.strip().lower()
    if normalized == "development_preview" and env_normalized not in ALLOWED_PREVIEW_ENVIRONMENTS:
        logger.warning(
            "Blocked KNOWLEDGE_RETRIEVAL_POLICY='development_preview' outside permitted "
            "local dev/test environments (APP_ENV='%s'); enforcing 'strict'.",
            environment_name or "<unset>",
        )
        return "strict", True

    return normalized, False


class ApplicationSettings:
    """Centralized runtime settings for the FastAPI server, LLM providers, routing, and RAG."""

    def __init__(self) -> None:
        # Application metadata exposed in health checks and OpenAPI documentation.
        self.application_name: str = "Finance Copilot API"
        self.application_version: str = "0.5.3"
        self.current_phase: str = "Phase 5.3 - Security Hardening and Verification"

        # Server environment and local host defaults.
        self.environment_name: str = os.getenv("APP_ENV", "development").strip()
        self.server_host: str = os.getenv("APP_HOST", "127.0.0.1").strip() or "127.0.0.1"
        self.server_port: int = _parse_int_env(
            "APP_PORT", 8000, minimum_value=1, maximum_value=65535
        )

        # Comma-separated CORS origins validated strictly (no wildcards or non-HTTP schemes).
        raw_cors_origins: str = os.getenv(
            "CORS_ORIGINS",
            ",".join(DEFAULT_LOCAL_CORS_ORIGINS),
        )
        (
            self.allowed_cors_origins,
            self.rejected_cors_origins,
        ) = _parse_cors_origins_env(
            raw_cors_origins,
            environment_name=self.environment_name,
        )

        # Active LLM provider selection ("groq" or "mock").
        self.llm_provider: str = os.getenv("LLM_PROVIDER", "mock").strip().lower()

        # Groq credentials and model identifier (never printed or exposed in responses).
        self.groq_api_key: str = os.getenv("GROQ_API_KEY", "").strip()
        self.groq_model: str = os.getenv(
            "GROQ_MODEL", "openai/gpt-oss-120b"
        ).strip()

        # Configurable inference guardrails retaining Phase 2.3/2.4 free-tier bounds.
        raw_reasoning_effort = (
            os.getenv("LLM_REASONING_EFFORT", "low").strip().lower() or "low"
        )
        if raw_reasoning_effort not in ALLOWED_REASONING_EFFORTS:
            logger.warning(
                "Invalid LLM_REASONING_EFFORT='%s'; falling back to 'low'.",
                raw_reasoning_effort,
            )
            raw_reasoning_effort = "low"
        self.llm_reasoning_effort: str = raw_reasoning_effort

        # Internal chain-of-thought reasoning is never exposed to clients (FC-011).
        requested_include_reasoning = _parse_boolean_env(
            "LLM_INCLUDE_REASONING", default_value=False
        )
        if requested_include_reasoning:
            logger.warning(
                "LLM_INCLUDE_REASONING=true is disallowed to protect internal reasoning; enforcing False."
            )
        self.llm_include_reasoning: bool = False

        self.llm_max_completion_tokens: int = _parse_int_env(
            "LLM_MAX_COMPLETION_TOKENS",
            default_value=1536,
            minimum_value=64,
            maximum_value=4096,
        )
        self.llm_timeout_seconds: float = _parse_float_env(
            "LLM_TIMEOUT_SECONDS",
            default_value=25.0,
            minimum_value=1.0,
            maximum_value=60.0,
        )
        # Preserve zero automatic retries across all environments to avoid hidden quota spikes.
        self.llm_max_retries: int = _parse_int_env(
            "LLM_MAX_RETRIES",
            default_value=0,
            minimum_value=0,
            maximum_value=0,
        )
        # Optional hard ceiling on live LLM requests per server process (0 = unlimited).
        self.llm_max_session_live_requests: int = _parse_int_env(
            "LLM_MAX_SESSION_LIVE_REQUESTS",
            default_value=0,
            minimum_value=0,
            maximum_value=10000,
        )

        # Configurable multi-turn context window limits to control free-tier token usage.
        # 5 previous turns = up to 10 prior messages (user + assistant pairs).
        self.llm_max_history_turns: int = _parse_int_env(
            "LLM_MAX_HISTORY_TURNS",
            default_value=5,
            minimum_value=0,
            maximum_value=20,
        )
        self.llm_max_context_chars: int = _parse_int_env(
            "LLM_MAX_CONTEXT_CHARS",
            default_value=8000,
            minimum_value=500,
            maximum_value=32000,
        )

        # Feature flag enabling native deterministic financial calculators inside `/chat`.
        # Enabled by default for local development; set ENABLE_FINANCIAL_TOOLS=false to disable.
        self.enable_financial_tools: bool = _parse_boolean_env(
            "ENABLE_FINANCIAL_TOOLS", default_value=True
        )

        # Phase 4.5 server-side feature flags (disabled by default to preserve Phase 3.4B behaviour).
        self.enable_intelligent_routing: bool = _parse_boolean_env(
            "ENABLE_INTELLIGENT_ROUTING", default_value=False
        )
        self.enable_knowledge_retrieval: bool = _parse_boolean_env(
            "ENABLE_KNOWLEDGE_RETRIEVAL", default_value=False
        )
        if self.enable_knowledge_retrieval and not self.enable_intelligent_routing:
            logger.warning(
                "ENABLE_KNOWLEDGE_RETRIEVAL=true while ENABLE_INTELLIGENT_ROUTING=false; "
                "knowledge retrieval remains inactive until intelligent routing is also enabled."
            )

        (
            self.knowledge_retrieval_policy,
            self.preview_policy_blocked_in_production,
        ) = _parse_knowledge_policy_env(
            "KNOWLEDGE_RETRIEVAL_POLICY",
            environment_name=self.environment_name,
        )

    @property
    def is_local_dev_or_test_environment(self) -> bool:
        """Return True only when APP_ENV is in the explicit local dev/test allowlist."""
        return self.environment_name.strip().lower() in ALLOWED_PREVIEW_ENVIRONMENTS

    @property
    def effective_knowledge_retrieval_enabled(self) -> bool:
        """Knowledge retrieval is effectively active only when intelligent routing is also enabled."""
        return bool(self.enable_knowledge_retrieval and self.enable_intelligent_routing)

    @property
    def llm_max_history_messages(self) -> int:
        """Maximum number of prior user/assistant messages retained (2 per turn)."""
        return self.llm_max_history_turns * 2

    @property
    def has_valid_groq_api_key(self) -> bool:
        """Return True if GROQ_API_KEY is present and not a template placeholder."""
        if not self.groq_api_key:
            return False
        return self.groq_api_key.lower() not in INVALID_API_KEY_PLACEHOLDERS


def load_application_settings() -> ApplicationSettings:
    """Create a fresh settings snapshot from the current process environment."""
    return ApplicationSettings()


# Canonical educational and experimental safety disclaimer included with every chat reply.
FINANCIAL_SAFETY_DISCLAIMER: str = (
    "Finance Copilot is an experimental financial education assistant. Responses are for "
    "general educational purposes only, do not constitute personalized financial, investment, "
    "tax, or legal advice, and any numerical estimates or calculations are not independently verified."
)

# Default module-level settings instance used by the production ASGI entry point.
application_settings = load_application_settings()
