"""Offline API integration tests for Finance Copilot (Phase 2.3).

All tests run 100% offline using either `MockLLMProvider` or `GroqLLMProvider`
backed by an injected `AsyncMock` client — zero live Groq API calls are made.
"""

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

from fastapi.testclient import TestClient
import groq
import httpx

from app.core.config import ApplicationSettings
from app.llm.groq_provider import GroqLLMProvider
from app.llm.mock_provider import MockLLMProvider
from app.main import create_application
from app.services.chat_service import ChatService


def _build_mock_settings(
    *,
    llm_provider: str = "mock",
    groq_api_key: str = "",
    groq_model: str = "openai/gpt-oss-120b",
) -> ApplicationSettings:
    """Create an isolated ApplicationSettings instance for deterministic offline testing."""
    settings = ApplicationSettings()
    settings.llm_provider = llm_provider
    settings.groq_api_key = groq_api_key
    settings.groq_model = groq_model
    return settings


def _build_fake_groq_completion(
    *,
    content: str | None = "Compound interest means earning interest on both your principal and prior interest.",
    reasoning: str | None = "INTERNAL_REASONING_MUST_NEVER_APPEAR",
    finish_reason: str = "stop",
    model: str = "openai/gpt-oss-120b",
    prompt_tokens: int = 110,
    completion_tokens: int = 45,
) -> SimpleNamespace:
    """Construct a lightweight stand-in matching the Groq ChatCompletion shape."""
    return SimpleNamespace(
        model=model,
        choices=[
            SimpleNamespace(
                finish_reason=finish_reason,
                message=SimpleNamespace(content=content, reasoning=reasoning),
            )
        ],
        usage=SimpleNamespace(
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=prompt_tokens + completion_tokens,
        ),
    )


def _build_mock_groq_client(create_callable: AsyncMock) -> SimpleNamespace:
    """Wrap an AsyncMock `create` coroutine in the nested `client.chat.completions` shape."""
    return SimpleNamespace(
        chat=SimpleNamespace(
            completions=SimpleNamespace(create=create_callable),
        ),
        close=AsyncMock(),
    )


def _make_httpx_request() -> httpx.Request:
    """Create a synthetic httpx Request required when instantiating Groq SDK exceptions."""
    return httpx.Request("POST", "https://api.groq.com/openai/v1/chat/completions")


def _make_httpx_response(status_code: int) -> httpx.Response:
    """Create a synthetic httpx Response for Groq APIStatusError subclasses."""
    return httpx.Response(status_code=status_code, request=_make_httpx_request())


# ------------------------------------------------------------------------------
# 1. Health, Mock Mode, Validation, CORS, and OpenAPI Contract Tests
# ------------------------------------------------------------------------------


def test_health_endpoint_in_mock_mode() -> None:
    """Verify `GET /health` reports mock mode cleanly without making network calls."""
    settings = _build_mock_settings(llm_provider="mock")
    app = create_application(settings=settings)
    client = TestClient(app)

    response = client.get("/health")
    assert response.status_code == 200

    payload = response.json()
    assert payload["status"] == "ok"
    assert payload["service"] == "Finance Copilot API"
    assert payload["llm_connected"] is False
    assert payload["llm_provider"] == "mock"
    assert payload["model"] == "mock-offline-v1"


def test_health_endpoint_reports_live_ready_when_groq_configured() -> None:
    """Verify `GET /health` reflects configured Groq readiness without leaking secrets."""
    settings = _build_mock_settings(
        llm_provider="groq",
        groq_api_key="gsk_test_fake_key_for_unit_test",
        groq_model="openai/gpt-oss-120b",
    )
    app = create_application(settings=settings)
    client = TestClient(app)

    response = client.get("/health")
    assert response.status_code == 200
    payload = response.json()
    assert payload["llm_connected"] is True
    assert payload["llm_provider"] == "groq"
    assert payload["model"] == "openai/gpt-oss-120b"
    assert "gsk_test_fake_key" not in response.text


def test_chat_endpoint_returns_mock_response_when_provider_is_mock() -> None:
    """Verify `POST /chat` returns `is_mock=True` when `LLM_PROVIDER=mock`."""
    settings = _build_mock_settings(llm_provider="mock")
    app = create_application(
        settings=settings,
        chat_service=ChatService(settings=settings, llm_provider=MockLLMProvider()),
    )
    client = TestClient(app)

    sample_question = "How much should I save in an emergency fund?"
    response = client.post("/chat", json={"message": sample_question})
    assert response.status_code == 200

    payload = response.json()
    assert payload["is_mock"] is True
    assert payload["provider"] == "mock"
    assert payload["was_truncated"] is False
    assert "MOCK RESPONSE" in payload["reply"]
    assert sample_question in payload["reply"]
    assert "experimental financial education assistant" in payload["disclaimer"].lower()
    assert "not independently verified" in payload["disclaimer"].lower()


def test_chat_endpoint_rejects_blank_or_whitespace_message() -> None:
    """Verify whitespace-only messages trigger HTTP 422 with our ErrorResponse schema."""
    app = create_application(settings=_build_mock_settings(llm_provider="mock"))
    client = TestClient(app)

    response = client.post("/chat", json={"message": "   "})
    assert response.status_code == 422
    payload = response.json()
    assert payload["error"] == "Validation Error"
    assert "whitespace" in payload["detail"].lower()


def test_chat_endpoint_rejects_missing_and_oversized_messages() -> None:
    """Verify missing `message` or >2,000-char messages return HTTP 422 cleanly."""
    app = create_application(settings=_build_mock_settings(llm_provider="mock"))
    client = TestClient(app)

    missing_response = client.post("/chat", json={})
    assert missing_response.status_code == 422
    assert missing_response.json()["error"] == "Validation Error"

    oversized_response = client.post("/chat", json={"message": "a" * 2001})
    assert oversized_response.status_code == 422
    assert oversized_response.json()["error"] == "Validation Error"


def test_cors_preflight_and_openapi_contract() -> None:
    """Verify CORS allows `http://localhost:3000` and OpenAPI exposes `/health` & `/chat`."""
    app = create_application(settings=_build_mock_settings(llm_provider="mock"))
    client = TestClient(app)

    cors_response = client.options(
        "/chat",
        headers={
            "Origin": "http://localhost:3000",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "Content-Type",
        },
    )
    assert cors_response.status_code == 200
    assert cors_response.headers.get("access-control-allow-origin") == "http://localhost:3000"

    openapi_response = client.get("/openapi.json")
    assert openapi_response.status_code == 200
    openapi_doc = openapi_response.json()
    assert "/health" in openapi_doc["paths"]
    assert "/chat" in openapi_doc["paths"]


# ------------------------------------------------------------------------------
# 2. Live-Shaped Groq Provider Integration & Failure Mode Tests (Mocked SDK)
# ------------------------------------------------------------------------------


def test_chat_endpoint_returns_live_ai_response_with_is_mock_false() -> None:
    """Verify successful Groq replies set `is_mock=False`, include usage, and hide reasoning."""
    mock_create = AsyncMock(return_value=_build_fake_groq_completion())
    provider = GroqLLMProvider(
        api_key="gsk_test_fake_key_not_real",
        model_id="openai/gpt-oss-120b",
        async_client=_build_mock_groq_client(mock_create),
    )
    settings = _build_mock_settings(llm_provider="groq", groq_api_key="gsk_test_fake_key_not_real")
    app = create_application(
        settings=settings,
        chat_service=ChatService(settings=settings, llm_provider=provider),
    )
    client = TestClient(app)

    response = client.post("/chat", json={"message": "What is compound interest?"})
    assert response.status_code == 200

    payload = response.json()
    assert payload["is_mock"] is False
    assert payload["provider"] == "groq"
    assert payload["model"] == "openai/gpt-oss-120b"
    assert payload["finish_reason"] == "stop"
    assert payload["was_truncated"] is False
    assert payload["truncation_notice"] is None
    assert payload["usage"] == {
        "input_tokens": 110,
        "completion_tokens": 45,
        "total_tokens": 155,
    }
    assert "INTERNAL_REASONING_MUST_NEVER_APPEAR" not in payload["reply"]
    assert "Compound interest" in payload["reply"]

    # Confirm exact Phase 2.3 parameters were forwarded to Groq SDK.
    _, call_kwargs = mock_create.call_args
    assert call_kwargs["model"] == "openai/gpt-oss-120b"
    assert call_kwargs["reasoning_effort"] == "low"
    assert call_kwargs["include_reasoning"] is False
    assert call_kwargs["max_completion_tokens"] == 1536


def test_chat_endpoint_flags_truncated_ai_response_explicitly() -> None:
    """Verify `finish_reason='length'` sets `was_truncated=True` and includes a user notice."""
    mock_create = AsyncMock(
        return_value=_build_fake_groq_completion(
            content="Partial financial explanation cut off at token ceiling...",
            finish_reason="length",
            completion_tokens=1536,
        )
    )
    provider = GroqLLMProvider(
        api_key="gsk_test_fake_key_not_real",
        model_id="openai/gpt-oss-120b",
        async_client=_build_mock_groq_client(mock_create),
    )
    settings = _build_mock_settings(llm_provider="groq", groq_api_key="gsk_test_fake_key_not_real")
    app = create_application(
        settings=settings,
        chat_service=ChatService(settings=settings, llm_provider=provider),
    )
    client = TestClient(app)

    response = client.post("/chat", json={"message": "Explain retirement accounts."})
    assert response.status_code == 200
    payload = response.json()
    assert payload["is_mock"] is False
    assert payload["finish_reason"] == "length"
    assert payload["was_truncated"] is True
    assert payload["truncation_notice"] is not None
    assert "incomplete" in payload["truncation_notice"].lower()


def test_missing_groq_credentials_returns_503_without_falling_back_to_mock() -> None:
    """Verify missing `GROQ_API_KEY` returns HTTP 503 and NEVER silently falls back to mock."""
    settings = _build_mock_settings(llm_provider="groq", groq_api_key="")
    app = create_application(settings=settings)
    client = TestClient(app)

    # `/health` still stays healthy and reports llm_connected=False.
    health_response = client.get("/health")
    assert health_response.status_code == 200
    assert health_response.json()["llm_connected"] is False

    # `/chat` must fail cleanly with 503 — never returning a mock reply.
    chat_response = client.post("/chat", json={"message": "What is an ETF?"})
    assert chat_response.status_code == 503
    error_payload = chat_response.json()
    assert error_payload["error"] == "AI Service Authentication Error"
    assert "GROQ_API_KEY" in error_payload["detail"]
    assert "MOCK RESPONSE" not in chat_response.text


def test_simulated_rate_limit_error_returns_429_without_mock_fallback() -> None:
    """Verify Groq `RateLimitError` maps to HTTP 429 cleanly without silent fallback."""
    rate_limit_exc = groq.RateLimitError(
        message="Rate limit exceeded with raw internal trace",
        response=_make_httpx_response(429),
        body=None,
    )
    mock_create = AsyncMock(side_effect=rate_limit_exc)
    provider = GroqLLMProvider(
        api_key="gsk_test_fake_key_not_real",
        model_id="openai/gpt-oss-120b",
        async_client=_build_mock_groq_client(mock_create),
    )
    settings = _build_mock_settings(llm_provider="groq", groq_api_key="gsk_test_fake_key_not_real")
    app = create_application(
        settings=settings,
        chat_service=ChatService(settings=settings, llm_provider=provider),
    )
    client = TestClient(app)

    response = client.post("/chat", json={"message": "What is APY?"})
    assert response.status_code == 429
    payload = response.json()
    assert payload["error"] == "AI Rate Limit Exceeded"
    assert "raw internal trace" not in payload["detail"]
    assert "gsk_test_fake_key" not in response.text


def test_simulated_timeout_error_returns_504() -> None:
    """Verify Groq `APITimeoutError` maps to HTTP 504 with a clean user message."""
    timeout_exc = groq.APITimeoutError(request=_make_httpx_request())
    mock_create = AsyncMock(side_effect=timeout_exc)
    provider = GroqLLMProvider(
        api_key="gsk_test_fake_key_not_real",
        model_id="openai/gpt-oss-120b",
        async_client=_build_mock_groq_client(mock_create),
    )
    settings = _build_mock_settings(llm_provider="groq", groq_api_key="gsk_test_fake_key_not_real")
    app = create_application(
        settings=settings,
        chat_service=ChatService(settings=settings, llm_provider=provider),
    )
    client = TestClient(app)

    response = client.post("/chat", json={"message": "Explain inflation."})
    assert response.status_code == 504
    assert response.json()["error"] == "AI Request Timeout"


def test_simulated_empty_response_returns_502() -> None:
    """Verify empty visible `content` triggers HTTP 502 instead of rendering a blank bubble."""
    mock_create = AsyncMock(
        return_value=_build_fake_groq_completion(content="   ", finish_reason="stop")
    )
    provider = GroqLLMProvider(
        api_key="gsk_test_fake_key_not_real",
        model_id="openai/gpt-oss-120b",
        async_client=_build_mock_groq_client(mock_create),
    )
    settings = _build_mock_settings(llm_provider="groq", groq_api_key="gsk_test_fake_key_not_real")
    app = create_application(
        settings=settings,
        chat_service=ChatService(settings=settings, llm_provider=provider),
    )
    client = TestClient(app)

    response = client.post("/chat", json={"message": "What is a bond?"})
    assert response.status_code == 502
    assert response.json()["error"] == "Empty AI Response"


def test_simulated_network_auth_model_and_unexpected_errors_never_leak_internals() -> None:
    """Verify network, auth, unavailable model, and unexpected errors return sanitized JSON."""
    secret_canary = "gsk_super_secret_canary_value_999"
    cases = [
        (
            groq.AuthenticationError(
                message=f"Bad key {secret_canary}",
                response=_make_httpx_response(401),
                body=None,
            ),
            503,
            "AI Service Authentication Error",
        ),
        (
            groq.APIConnectionError(request=_make_httpx_request()),
            503,
            "AI Service Network Error",
        ),
        (
            groq.NotFoundError(
                message="model not found internal blob",
                response=_make_httpx_response(404),
                body=None,
            ),
            503,
            "AI Model Unavailable",
        ),
        (
            RuntimeError(f"Unexpected crash containing {secret_canary}"),
            502,
            "AI Provider Error",
        ),
    ]

    for exception_instance, expected_status, expected_title in cases:
        mock_create = AsyncMock(side_effect=exception_instance)
        provider = GroqLLMProvider(
            api_key=secret_canary,
            model_id="openai/gpt-oss-120b",
            async_client=_build_mock_groq_client(mock_create),
        )
        settings = _build_mock_settings(llm_provider="groq", groq_api_key=secret_canary)
        app = create_application(
            settings=settings,
            chat_service=ChatService(settings=settings, llm_provider=provider),
        )
        client = TestClient(app)

        response = client.post("/chat", json={"message": "What is diversification?"})
        assert response.status_code == expected_status
        payload = response.json()
        assert payload["error"] == expected_title
        assert secret_canary not in response.text
        assert "internal blob" not in response.text


def test_gitignore_protects_env_secret_files() -> None:
    """Verify repository `.gitignore` excludes backend/.env and frontend/.env.local."""
    repo_root = Path(__file__).resolve().parents[2]
    gitignore_text = (repo_root / ".gitignore").read_text(encoding="utf-8")

    assert "backend/.env" in gitignore_text
    assert "frontend/.env.local" in gitignore_text
    assert "!backend/.env.example" in gitignore_text
    assert "!frontend/.env.example" in gitignore_text
