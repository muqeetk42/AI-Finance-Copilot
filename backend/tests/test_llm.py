"""Offline unit tests for the `backend/app/llm/` provider factory and prompt layer."""

import pytest

from app.core.config import ApplicationSettings
from app.core.prompts import FINANCIAL_COPILOT_SYSTEM_PROMPT
from app.llm.base import (
    LLMAuthenticationError,
    LLMConfigurationError,
    LLMModelUnavailableError,
)
from app.llm.factory import create_llm_provider
from app.llm.groq_provider import GroqLLMProvider
from app.llm.mock_provider import MockLLMProvider


def _settings_with(**overrides: object) -> ApplicationSettings:
    """Create a fresh settings object with explicit test overrides."""
    settings = ApplicationSettings()
    for field_name, field_value in overrides.items():
        setattr(settings, field_name, field_value)
    return settings


def test_factory_selects_mock_provider() -> None:
    """Verify `LLM_PROVIDER=mock` resolves to `MockLLMProvider`."""
    provider = create_llm_provider(_settings_with(llm_provider="mock"))
    assert isinstance(provider, MockLLMProvider)
    assert provider.is_mock is True
    assert provider.provider_name == "mock"


def test_factory_selects_groq_provider_when_valid_key_configured() -> None:
    """Verify `LLM_PROVIDER=groq` with non-placeholder key resolves to `GroqLLMProvider`."""
    provider = create_llm_provider(
        _settings_with(
            llm_provider="groq",
            groq_api_key="gsk_fake_unit_test_key",
            groq_model="openai/gpt-oss-120b",
        )
    )
    assert isinstance(provider, GroqLLMProvider)
    assert provider.is_mock is False
    assert provider.provider_name == "groq"
    assert provider.model_id == "openai/gpt-oss-120b"


def test_factory_rejects_unknown_provider_without_mock_fallback() -> None:
    """Verify unrecognized provider names raise `LLMConfigurationError`."""
    with pytest.raises(LLMConfigurationError):
        create_llm_provider(_settings_with(llm_provider="unsupported_provider"))


def test_factory_rejects_missing_or_placeholder_groq_api_key() -> None:
    """Verify empty or placeholder `GROQ_API_KEY` raises `LLMAuthenticationError`."""
    with pytest.raises(LLMAuthenticationError):
        create_llm_provider(
            _settings_with(llm_provider="groq", groq_api_key="", groq_model="openai/gpt-oss-120b")
        )

    with pytest.raises(LLMAuthenticationError):
        create_llm_provider(
            _settings_with(
                llm_provider="groq",
                groq_api_key="your_groq_api_key_here",
                groq_model="openai/gpt-oss-120b",
            )
        )


def test_factory_rejects_missing_groq_model() -> None:
    """Verify blank `GROQ_MODEL` raises `LLMModelUnavailableError`."""
    with pytest.raises(LLMModelUnavailableError):
        create_llm_provider(
            _settings_with(
                llm_provider="groq",
                groq_api_key="gsk_fake_unit_test_key",
                groq_model="   ",
            )
        )


def test_financial_system_prompt_contains_core_safety_directives() -> None:
    """Verify centralized system prompt preserves key educational and safety guardrails."""
    prompt_lower = FINANCIAL_COPILOT_SYSTEM_PROMPT.lower()
    assert "finance copilot" in prompt_lower
    assert "never assume" in prompt_lower
    assert "jurisdiction" in prompt_lower
    assert "illustrative estimates" in prompt_lower
    assert "latex" in prompt_lower
    assert "guaranteed" in prompt_lower
