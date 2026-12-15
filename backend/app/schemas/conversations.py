"""Pydantic schemas for Phase 6.2 database-backed conversations and persisted messages."""

from __future__ import annotations

from datetime import datetime
import re
from typing import Any, Literal
import uuid

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.schemas.chat import MAX_USER_MESSAGE_CHARS

MAX_CONVERSATION_TITLE_CHARS: int = 160
MAX_CLIENT_REQUEST_ID_CHARS: int = 64
DEFAULT_CONVERSATION_TITLE: str = "New conversation"

_CLIENT_REQUEST_ID_PATTERN = re.compile(r"^[A-Za-z0-9_.:-]{1,64}$")

MessageRoleLiteral = Literal["user", "assistant"]
MessageStatusLiteral = Literal[
    "completed",
    "failed",
    "truncated",
    "cancelled",
    "clarification_required",
    "unsupported_request",
    "insufficient_evidence",
    "partial_fallback",
]


def normalize_client_request_id(raw_value: Any) -> str | None:
    """Validate optional client idempotency key without permitting control chars or whitespace."""
    if raw_value is None:
        return None
    if not isinstance(raw_value, str):
        raise ValueError("client_request_id must be a string.")
    cleaned = raw_value.strip()
    if not cleaned:
        return None
    if not _CLIENT_REQUEST_ID_PATTERN.match(cleaned):
        raise ValueError(
            "client_request_id must be 1-64 characters containing only letters, digits, '-', '_', '.', or ':'."
        )
    return cleaned


def normalize_conversation_title(raw_title: Any) -> str:
    """Normalize and validate a user-facing conversation title."""
    if not isinstance(raw_title, str):
        raise ValueError("Conversation title must be a string.")
    cleaned = re.sub(r"\s+", " ", raw_title.strip())
    if not cleaned:
        raise ValueError("Conversation title cannot be empty.")
    if len(cleaned) > MAX_CONVERSATION_TITLE_CHARS:
        raise ValueError(
            f"Conversation title cannot exceed {MAX_CONVERSATION_TITLE_CHARS} characters."
        )
    return cleaned


class ConversationCreateRequest(BaseModel):
    """Payload for `POST /conversations` creating a new empty conversation thread."""

    model_config = ConfigDict(extra="forbid")

    title: str | None = Field(
        default=None,
        min_length=1,
        max_length=MAX_CONVERSATION_TITLE_CHARS,
        description="Optional user-provided conversation title (defaults to 'New conversation').",
    )

    @field_validator("title", mode="before")
    @classmethod
    def _validate_title(cls, value: Any) -> str | None:
        if value is None:
            return None
        if isinstance(value, str) and not value.strip():
            return None
        return normalize_conversation_title(value)


class ConversationRenameRequest(BaseModel):
    """Payload for `PATCH /conversations/{conversation_id}` renaming an owned thread."""

    model_config = ConfigDict(extra="forbid")

    title: str = Field(..., min_length=1, max_length=MAX_CONVERSATION_TITLE_CHARS)

    @field_validator("title", mode="before")
    @classmethod
    def _validate_title(cls, value: Any) -> str:
        return normalize_conversation_title(value)


class ConversationSummaryResponse(BaseModel):
    """Metadata summary returned for each user-owned conversation."""

    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    title: str
    message_count: int = Field(default=0, ge=0)
    created_at: datetime
    updated_at: datetime


class ConversationListResponse(BaseModel):
    """Bounded list of user-owned conversations ordered by most recently updated."""

    model_config = ConfigDict(extra="forbid")

    conversations: list[ConversationSummaryResponse]


class PersistedMessageResponse(BaseModel):
    """Persisted user or assistant turn with full structured UI restoration metadata."""

    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    conversation_id: uuid.UUID
    sequence_number: int = Field(..., ge=1)
    role: MessageRoleLiteral
    content: str
    status: MessageStatusLiteral
    client_request_id: str | None = None
    metadata: dict[str, Any] | None = None
    created_at: datetime


class ConversationDetailResponse(BaseModel):
    """Owned conversation header paired with a bounded slice of ordered persisted messages."""

    model_config = ConfigDict(extra="forbid")

    conversation: ConversationSummaryResponse
    messages: list[PersistedMessageResponse]
    has_more: bool = False
    next_before_sequence: int | None = None


class ConversationMessageCreateRequest(BaseModel):
    """Payload for `POST /conversations/{conversation_id}/messages` submitting a turn."""

    model_config = ConfigDict(extra="forbid")

    message: str = Field(..., min_length=1, max_length=MAX_USER_MESSAGE_CHARS)
    client_request_id: str | None = Field(
        default=None,
        min_length=1,
        max_length=MAX_CLIENT_REQUEST_ID_CHARS,
        description="Optional client-generated request ID preventing duplicate persisted turns.",
    )

    @field_validator("message")
    @classmethod
    def _validate_non_blank_message(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Message cannot be empty or contain only whitespace.")
        return cleaned

    @field_validator("client_request_id", mode="before")
    @classmethod
    def _validate_client_request_id(cls, value: Any) -> str | None:
        return normalize_client_request_id(value)
