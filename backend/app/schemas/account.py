"""Pydantic schemas for authenticated user-data export and self-service account deletion (Phase 7).

Security invariants:
- `AccountDataExportResponse` strictly omits `password_hash`, `user_sessions`, `token_hash`,
  and internal credentials.
- `AccountDeleteRequest` uses `extra="forbid"` and requires both current password
  reauthentication and explicit confirmation text (`DELETE MY ACCOUNT`).
"""

from __future__ import annotations

from datetime import datetime
import uuid

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.auth import AuthUserResponse
from app.schemas.conversations import PersistedMessageResponse
from app.schemas.profile import FinancialGoalResponse, FinancialProfileResponse

ACCOUNT_DELETE_CONFIRMATION_PHRASE: str = "DELETE MY ACCOUNT"

ACCOUNT_EXPORT_PRIVACY_NOTICE: str = (
    "This export contains only your own stored Finance Copilot account profile, optional financial "
    "baseline, financial goals, and saved conversation history. Password hashes, raw session tokens, "
    "session-token hashes, and internal server credentials are never included."
)

ACCOUNT_RETENTION_AND_EXTERNAL_AI_NOTICE: str = (
    "Deleting your account permanently removes your active user record, sessions, financial profile, "
    "goals, conversations, and messages from the application database immediately. Routine database "
    "backups follow host backup retention schedules before automatic expiration. Deleting your local "
    "account does not automatically delete prompts or minimal non-PII financial context already "
    "transmitted during prior AI sessions to the external Groq inference provider."
)


class AccountExportConversationItem(BaseModel):
    """Single user-owned conversation and its ordered messages inside a data export."""

    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    title: str
    created_at: datetime
    updated_at: datetime
    messages: list[PersistedMessageResponse] = Field(default_factory=list)


class AccountDataExportResponse(BaseModel):
    """Complete JSON export of the signed-in user's stored Finance Copilot data."""

    model_config = ConfigDict(extra="forbid")

    exported_at: datetime = Field(
        ...,
        description="UTC timestamp when this data export was generated.",
    )
    privacy_notice: str = Field(
        default=ACCOUNT_EXPORT_PRIVACY_NOTICE,
        description="Summary of exported scope and excluded credential fields.",
    )
    retention_and_external_ai_notice: str = Field(
        default=ACCOUNT_RETENTION_AND_EXTERNAL_AI_NOTICE,
        description="Honest explanation of backup retention and external AI provider boundaries.",
    )
    account: AuthUserResponse = Field(
        ...,
        description="Public account metadata (never contains password hashes or session tokens).",
    )
    financial_profile: FinancialProfileResponse = Field(
        ...,
        description="Stored optional financial profile and personalization consent settings.",
    )
    financial_goals: list[FinancialGoalResponse] = Field(
        default_factory=list,
        description="All financial goals owned by the signed-in user.",
    )
    conversations: list[AccountExportConversationItem] = Field(
        default_factory=list,
        description="All saved conversations and ordered messages owned by the signed-in user.",
    )


class AccountDeleteRequest(BaseModel):
    """Reauthenticated request payload to permanently delete the signed-in user account."""

    model_config = ConfigDict(extra="forbid")

    password: str = Field(
        ...,
        min_length=1,
        max_length=128,
        description="Current account password required for explicit reauthentication.",
    )
    confirmation_text: str = Field(
        ...,
        min_length=1,
        max_length=64,
        description="Explicit confirmation phrase (`DELETE MY ACCOUNT`).",
    )


class AccountDeleteResponse(BaseModel):
    """Confirmation payload returned after permanently deleting the user account and sessions."""

    model_config = ConfigDict(extra="forbid")

    deleted: bool = Field(
        default=True,
        description="True when the account, active sessions, and owned database records were deleted.",
    )
    message: str = Field(
        ...,
        description="Confirmation message summarizing account removal.",
    )
    backup_and_external_ai_notice: str = Field(
        default=ACCOUNT_RETENTION_AND_EXTERNAL_AI_NOTICE,
        description="Disclosure covering database backup retention and external AI providers.",
    )
