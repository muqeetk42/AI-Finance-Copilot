"""Application configuration and financial safety constants for Finance Copilot.

Loads environment variables from `backend/.env` reliably regardless of working
directory, exposes configurable LLM and multi-turn context limits, and never
logs or prints secret credentials.
"""

from pathlib import Path
import os

from dotenv import load_dotenv

# Resolve `backend/` relative to this module so `.env` loads from any working directory.
BACKEND_ROOT_DIRECTORY = Path(__file__).resolve().parents[2]
DOTENV_FILE_PATH = BACKEND_ROOT_DIRECTORY / ".env"

# Load local `.env` values without overriding explicitly set shell environment variables.
load_dotenv(dotenv_path=DOTENV_FILE_PATH, override=False)

# Placeholder values copied verbatim from `.env.example` are treated as unconfigured keys.
INVALID_API_KEY_PLACEHOLDERS: frozenset[str] = frozenset(
    {"your_groq_api_key_here", "changeme", "placeholder", "your_api_key_here"}
)


def _parse_boolean_env(variable_name: str, default_value: bool) -> bool:
    """Parse a boolean environment variable safely with a deterministic fallback."""
    raw_value = os.getenv(variable_name)
    if raw_value is None or not raw_value.strip():
        return default_value
    return raw_value.strip().lower() in {"1", "true", "yes", "on"}


def _parse_int_env(variable_name: str, default_value: int, minimum_value: int) -> int:
    """Parse an integer environment variable safely, enforcing a lower bound."""
    raw_value = os.getenv(variable_name)
    if raw_value is None or not raw_value.strip():
        return default_value
    try:
        parsed_value = int(raw_value.strip())
    except ValueError:
        return default_value
    return max(parsed_value, minimum_value)


def _parse_float_env(
    variable_name: str, default_value: float, minimum_value: float
) -> float:
    """Parse a floating-point environment variable safely, enforcing a lower bound."""
    raw_value = os.getenv(variable_name)
    if raw_value is None or not raw_value.strip():
        return default_value
    try:
        parsed_value = float(raw_value.strip())
    except ValueError:
        return default_value
    return max(parsed_value, minimum_value)


# Supported server-side knowledge retrieval policies (`strict` is always default).
SUPPORTED_KNOWLEDGE_POLICIES: frozenset[str] = frozenset({"strict", "development_preview"})


def _parse_knowledge_policy_env(
    variable_name: str,
    *,
    environment_name: str,
) -> tuple[str, bool]:
    """Parse KNOWLEDGE_RETRIEVAL_POLICY safely, blocking preview mode in production."""
    raw_value = os.getenv(variable_name)
    normalized = raw_value.strip().lower() if raw_value and raw_value.strip() else "strict"
    if normalized not in SUPPORTED_KNOWLEDGE_POLICIES:
        return "strict", False

    # Production governance invariant: development_preview is NEVER allowed in production!
    if normalized == "development_preview" and environment_name.strip().lower() in {
        "production",
        "prod",
    }:
        return "strict", True

    return normalized, False


class ApplicationSettings:
    """Centralized runtime settings for the FastAPI server, LLM providers, routing, and RAG."""

    def __init__(self) -> None:
        # Application metadata exposed in health checks and OpenAPI documentation.
        self.application_name: str = "Finance Copilot API"
        self.application_version: str = "0.4.5"
        self.current_phase: str = "Phase 4.5 - Routing and RAG Chat Integration"

        # Server environment and local host defaults.
        self.environment_name: str = os.getenv("APP_ENV", "development").strip()
        self.server_host: str = os.getenv("APP_HOST", "127.0.0.1").strip()
        self.server_port: int = _parse_int_env("APP_PORT", 8000, minimum_value=1)

        # Comma-separated CORS origins trusted for browser access.
        raw_cors_origins: str = os.getenv(
            "CORS_ORIGINS",
            "http://localhost:3000,http://127.0.0.1:3000",
        )
        self.allowed_cors_origins: list[str] = [
            origin.strip() for origin in raw_cors_origins.split(",") if origin.strip()
        ]

        # Active LLM provider selection ("groq" or "mock").
        self.llm_provider: str = os.getenv("LLM_PROVIDER", "mock").strip().lower()

        # Groq credentials and model identifier (never printed or exposed in responses).
        self.groq_api_key: str = os.getenv("GROQ_API_KEY", "").strip()
        self.groq_model: str = os.getenv(
            "GROQ_MODEL", "openai/gpt-oss-120b"
        ).strip()

        # Configurable inference guardrails retaining Phase 2.3/2.4 free-tier defaults.
        self.llm_reasoning_effort: str = (
            os.getenv("LLM_REASONING_EFFORT", "low").strip().lower() or "low"
        )
        self.llm_include_reasoning: bool = _parse_boolean_env(
            "LLM_INCLUDE_REASONING", default_value=False
        )
        self.llm_max_completion_tokens: int = _parse_int_env(
            "LLM_MAX_COMPLETION_TOKENS", default_value=1536, minimum_value=64
        )
        self.llm_timeout_seconds: float = _parse_float_env(
            "LLM_TIMEOUT_SECONDS", default_value=25.0, minimum_value=1.0
        )
        self.llm_max_retries: int = _parse_int_env(
            "LLM_MAX_RETRIES", default_value=0, minimum_value=0
        )
        # Optional hard ceiling on live LLM requests per server process (0 = unlimited).
        self.llm_max_session_live_requests: int = _parse_int_env(
            "LLM_MAX_SESSION_LIVE_REQUESTS", default_value=0, minimum_value=0
        )

        # Configurable multi-turn context window limits to control free-tier token usage.
        # 5 previous turns = up to 10 prior messages (user + assistant pairs).
        self.llm_max_history_turns: int = _parse_int_env(
            "LLM_MAX_HISTORY_TURNS", default_value=5, minimum_value=0
        )
        self.llm_max_context_chars: int = _parse_int_env(
            "LLM_MAX_CONTEXT_CHARS", default_value=8000, minimum_value=500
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
        (
            self.knowledge_retrieval_policy,
            self.preview_policy_blocked_in_production,
        ) = _parse_knowledge_policy_env(
            "KNOWLEDGE_RETRIEVAL_POLICY",
            environment_name=self.environment_name,
        )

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
