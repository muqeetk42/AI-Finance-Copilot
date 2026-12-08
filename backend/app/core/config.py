"""Application configuration and financial safety constants.

Loads environment variables from `backend/.env` (if present) without requiring
external database or LLM credentials during Phase 1.
"""

from pathlib import Path
import os

from dotenv import load_dotenv

# Resolve the backend root directory (`backend/`) relative to this file so `.env`
# is loaded reliably regardless of the directory from which uvicorn is launched.
BACKEND_ROOT_DIRECTORY = Path(__file__).resolve().parents[2]
DOTENV_FILE_PATH = BACKEND_ROOT_DIRECTORY / ".env"

# Load local environment variables without overriding explicitly exported shell vars.
load_dotenv(dotenv_path=DOTENV_FILE_PATH, override=False)


class ApplicationSettings:
    """Centralized, strongly-named runtime settings for the FastAPI server."""

    def __init__(self) -> None:
        # Application metadata exposed in health checks and OpenAPI documentation.
        self.application_name: str = "Finance Copilot API"
        self.application_version: str = "0.1.0"
        self.current_phase: str = "Phase 1 - Minimal Working Application (Mock Pipeline)"

        # Server environment and network binding defaults for local development.
        self.environment_name: str = os.getenv("APP_ENV", "development")
        self.server_host: str = os.getenv("APP_HOST", "127.0.0.1")
        self.server_port: int = int(os.getenv("APP_PORT", "8000"))

        # Parse comma-separated CORS origins so the local Next.js frontend can call FastAPI.
        raw_cors_origins: str = os.getenv(
            "CORS_ORIGINS",
            "http://localhost:3000,http://127.0.0.1:3000",
        )
        self.allowed_cors_origins: list[str] = [
            origin.strip() for origin in raw_cors_origins.split(",") if origin.strip()
        ]


# Canonical educational disclaimer included in every chat response for financial safety.
FINANCIAL_SAFETY_DISCLAIMER: str = (
    "Finance Copilot provides general financial information for educational purposes only "
    "and does not offer personalized financial, investment, tax, or legal advice."
)

# Instantiate a module-level settings object for clean import across routes and app setup.
application_settings = ApplicationSettings()
