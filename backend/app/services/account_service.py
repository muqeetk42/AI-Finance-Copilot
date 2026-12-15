"""Authenticated user-data export and self-service account deletion service (Phase 7).

Security guarantees:
- All exported data is strictly filtered by server-verified `AuthenticatedUser.id`.
- Password hashes, raw session tokens, and session-token SHA-256 digests are NEVER exported.
- Account deletion requires explicit confirmation text (`DELETE MY ACCOUNT`) AND Argon2id
  reauthentication of the current password before cascading removal in PostgreSQL.
"""

from __future__ import annotations

from datetime import datetime, timezone

from app.auth.service import (
    AuthenticatedUser,
    AuthInputValidationError,
    AuthService,
)
from app.schemas.account import (
    ACCOUNT_DELETE_CONFIRMATION_PHRASE,
    ACCOUNT_EXPORT_PRIVACY_NOTICE,
    ACCOUNT_RETENTION_AND_EXTERNAL_AI_NOTICE,
    AccountDataExportResponse,
    AccountDeleteResponse,
    AccountExportConversationItem,
)
from app.schemas.auth import AuthUserResponse
from app.services.conversation_service import ConversationService
from app.services.profile_service import ProfileService


class AccountService:
    """Coordinates user-owned data export and reauthenticated account deletion."""

    def __init__(
        self,
        *,
        auth_service: AuthService,
        profile_service: ProfileService,
        conversation_service: ConversationService,
    ) -> None:
        self._auth_service = auth_service
        self._profile_service = profile_service
        self._conversation_service = conversation_service

    async def export_user_data(
        self,
        current_user: AuthenticatedUser,
    ) -> AccountDataExportResponse:
        """Build a complete, credential-free JSON export of the signed-in user's records."""
        profile = await self._profile_service.get_profile(current_user.id)
        goals = await self._profile_service.list_goals(current_user.id)
        conv_pairs = await self._conversation_service.export_all_conversations_with_messages(
            current_user.id
        )

        exported_conversations = [
            AccountExportConversationItem(
                id=conv.id,
                title=conv.title,
                created_at=conv.created_at,
                updated_at=conv.updated_at,
                messages=msgs,
            )
            for conv, msgs in conv_pairs
        ]

        return AccountDataExportResponse(
            exported_at=datetime.now(timezone.utc),
            privacy_notice=ACCOUNT_EXPORT_PRIVACY_NOTICE,
            retention_and_external_ai_notice=ACCOUNT_RETENTION_AND_EXTERNAL_AI_NOTICE,
            account=AuthUserResponse(
                id=current_user.id,
                email=current_user.email,
                display_name=current_user.display_name,
                created_at=current_user.created_at,
            ),
            financial_profile=profile,
            financial_goals=goals,
            conversations=exported_conversations,
        )

    async def delete_user_account(
        self,
        *,
        current_user: AuthenticatedUser,
        password: str,
        confirmation_text: str,
        client_ip: str,
    ) -> AccountDeleteResponse:
        """Verify explicit confirmation + password reauth and cascade-delete the account."""
        normalized_confirmation = confirmation_text.strip().upper()
        if normalized_confirmation != ACCOUNT_DELETE_CONFIRMATION_PHRASE:
            raise AuthInputValidationError(
                f"Please type '{ACCOUNT_DELETE_CONFIRMATION_PHRASE}' exactly to confirm account deletion."
            )

        await self._auth_service.delete_account_with_reauth(
            user_id=current_user.id,
            password=password,
            client_ip=client_ip,
        )

        return AccountDeleteResponse(
            deleted=True,
            message=(
                "Your Finance Copilot account, active sessions, financial profile, goals, "
                "and saved conversations have been permanently deleted."
            ),
            backup_and_external_ai_notice=ACCOUNT_RETENTION_AND_EXTERNAL_AI_NOTICE,
        )
