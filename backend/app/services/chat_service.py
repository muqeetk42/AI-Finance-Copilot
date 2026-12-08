"""Chat orchestration service for Phase 1.

Separating chat generation from HTTP route handlers ensures that when we later
introduce deterministic Python financial calculators (`app/finance/`) and an
open-weight LLM adapter (`app/llm/`), the API layer remains unchanged.
"""

from datetime import datetime, timezone

from app.core.config import FINANCIAL_SAFETY_DISCLAIMER
from app.schemas.chat import ChatResponse


def generate_mock_chat_response(user_message: str) -> ChatResponse:
    """Create a clearly labeled mock response confirming end-to-end connectivity.

    Args:
        user_message: Cleaned, validated message text submitted by the user.

    Returns:
        A validated `ChatResponse` explicitly marked as a Phase 1 mock response
        so it is never mistaken for genuine financial advice or live AI output.
    """
    # Construct a transparent placeholder reply that echoes the received prompt
    # while explicitly stating that no LLM or financial calculator is active yet.
    mock_reply_text = (
        "[MOCK RESPONSE — Phase 1 Pipeline Check]\n\n"
        f'Your message was received by the FastAPI backend: "{user_message}"\n\n'
        "No AI model or financial calculator is connected yet. This placeholder "
        "confirms that the Next.js frontend and FastAPI backend are communicating "
        "correctly, and it should not be used as financial advice."
    )

    # Record a timezone-aware UTC timestamp for reliable client-side ordering/display.
    response_timestamp = datetime.now(timezone.utc)

    return ChatResponse(
        reply=mock_reply_text,
        is_mock=True,
        disclaimer=FINANCIAL_SAFETY_DISCLAIMER,
        timestamp=response_timestamp,
    )
