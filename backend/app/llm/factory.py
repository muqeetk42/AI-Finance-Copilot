"""Provider selection factory for Finance Copilot's swappable LLM layer.

Selects the configured provider strictly from `ApplicationSettings` without ever
silently falling back from a failing live provider to the mock provider.
"""

from app.core.config import ApplicationSettings
from app.llm.base import BaseLLMProvider, LLMConfigurationError
from app.llm.groq_provider import GroqLLMProvider
from app.llm.mock_provider import MockLLMProvider

SUPPORTED_LLM_PROVIDERS: tuple[str, ...] = ("groq", "mock")


def create_llm_provider(settings: ApplicationSettings) -> BaseLLMProvider:
    """Instantiate the configured LLM provider strictly according to `LLM_PROVIDER`.

    Args:
        settings: Active backend application configuration snapshot.

    Returns:
        An initialized `BaseLLMProvider` implementation (`GroqLLMProvider` or `MockLLMProvider`).

    Raises:
        LLMConfigurationError: If `LLM_PROVIDER` is missing or unsupported.
        LLMAuthenticationError: If `LLM_PROVIDER=groq` and `GROQ_API_KEY` is missing/placeholder.
        LLMModelUnavailableError: If `LLM_PROVIDER=groq` and `GROQ_MODEL` is empty.
    """
    selected_provider = settings.llm_provider.strip().lower()

    if selected_provider == "mock":
        return MockLLMProvider()

    if selected_provider == "groq":
        return GroqLLMProvider(
            api_key=settings.groq_api_key,
            model_id=settings.groq_model,
            reasoning_effort=settings.llm_reasoning_effort,
            include_reasoning=settings.llm_include_reasoning,
            max_completion_tokens=settings.llm_max_completion_tokens,
            timeout_seconds=settings.llm_timeout_seconds,
            max_retries=settings.llm_max_retries,
            max_session_requests=settings.llm_max_session_live_requests,
        )

    supported_list = ", ".join(SUPPORTED_LLM_PROVIDERS)
    raise LLMConfigurationError(
        f"Unsupported LLM_PROVIDER '{selected_provider}'. "
        f"Supported providers are: {supported_list}."
    )
