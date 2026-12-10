"""Swappable LLM provider abstraction package for Finance Copilot."""

from app.llm.base import (
    BaseLLMProvider,
    ConversationRole,
    LLMAuthenticationError,
    LLMConfigurationError,
    LLMEmptyResponseError,
    LLMGenerationResult,
    LLMMessage,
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
    "ConversationRole",
    "GroqLLMProvider",
    "LLMAuthenticationError",
    "LLMConfigurationError",
    "LLMEmptyResponseError",
    "LLMGenerationResult",
    "LLMMessage",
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
