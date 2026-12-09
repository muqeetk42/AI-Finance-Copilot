"""Swappable LLM provider abstraction package for Finance Copilot."""

from app.llm.base import (
    BaseLLMProvider,
    LLMAuthenticationError,
    LLMConfigurationError,
    LLMEmptyResponseError,
    LLMGenerationResult,
    LLMModelUnavailableError,
    LLMNetworkError,
    LLMProviderError,
    LLMRateLimitError,
    LLMTimeoutError,
    LLMTokenUsage,
    LLMUnexpectedError,
)
from app.llm.factory import SUPPORTED_LLM_PROVIDERS, create_llm_provider
from app.llm.groq_provider import GroqLLMProvider
from app.llm.mock_provider import MockLLMProvider

__all__ = [
    "BaseLLMProvider",
    "GroqLLMProvider",
    "LLMAuthenticationError",
    "LLMConfigurationError",
    "LLMEmptyResponseError",
    "LLMGenerationResult",
    "LLMModelUnavailableError",
    "LLMNetworkError",
    "LLMProviderError",
    "LLMRateLimitError",
    "LLMTimeoutError",
    "LLMTokenUsage",
    "LLMUnexpectedError",
    "MockLLMProvider",
    "SUPPORTED_LLM_PROVIDERS",
    "create_llm_provider",
]
