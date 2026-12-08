"""Backend integration tests for `GET /health`, `POST /chat`, CORS, and validation.

Uses FastAPI's `TestClient` (powered by `httpx`) to exercise the full HTTP request,
validation, service orchestration, and JSON serialization pipeline in memory.
"""

from fastapi.testclient import TestClient

from app.main import app

# Create a reusable test client targeting our configured FastAPI ASGI application.
test_client = TestClient(app)


def test_health_endpoint_returns_ok_status() -> None:
    """Verify `GET /health` responds with HTTP 200 and accurate Phase 1 metadata."""
    response = test_client.get("/health")

    assert response.status_code == 200
    response_json = response.json()
    assert response_json["status"] == "ok"
    assert response_json["service"] == "Finance Copilot API"
    assert response_json["llm_connected"] is False
    assert "Phase 1" in response_json["phase"]


def test_chat_endpoint_returns_clearly_labeled_mock_response() -> None:
    """Verify `POST /chat` accepts a valid question and returns a safe mock payload."""
    sample_question = "How much should I save in an emergency fund?"
    response = test_client.post("/chat", json={"message": sample_question})

    assert response.status_code == 200
    response_json = response.json()

    # Confirm mock flag, echoed input, explicit mock label, and safety disclaimer.
    assert response_json["is_mock"] is True
    assert "MOCK RESPONSE" in response_json["reply"]
    assert sample_question in response_json["reply"]
    assert "educational purposes only" in response_json["disclaimer"]
    assert "timestamp" in response_json


def test_chat_endpoint_rejects_blank_or_whitespace_message() -> None:
    """Verify whitespace-only messages trigger HTTP 422 with our ErrorResponse shape."""
    response = test_client.post("/chat", json={"message": "   "})

    assert response.status_code == 422
    response_json = response.json()
    assert response_json["error"] == "Validation Error"
    assert "whitespace" in response_json["detail"].lower()


def test_chat_endpoint_rejects_missing_message_field() -> None:
    """Verify missing required payload fields return HTTP 422 cleanly."""
    response = test_client.post("/chat", json={})

    assert response.status_code == 422
    response_json = response.json()
    assert response_json["error"] == "Validation Error"


def test_cors_preflight_allows_local_nextjs_origin() -> None:
    """Verify CORS allows `http://localhost:3000` to send `POST /chat` requests."""
    response = test_client.options(
        "/chat",
        headers={
            "Origin": "http://localhost:3000",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "Content-Type",
        },
    )

    assert response.status_code == 200
    assert response.headers.get("access-control-allow-origin") == "http://localhost:3000"


def test_openapi_schema_contract_is_generated() -> None:
    """Verify FastAPI generates the OpenAPI contract containing `/health` and `/chat`."""
    response = test_client.get("/openapi.json")

    assert response.status_code == 200
    openapi_document = response.json()
    assert "/health" in openapi_document["paths"]
    assert "/chat" in openapi_document["paths"]
