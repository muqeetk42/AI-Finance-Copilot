"""Core authentication application service handling registration, login, and sessions.

Security invariants:
- Never stores, returns, or logs plaintext passwords or raw session tokens.
- Offloads CPU/memory-heavy Argon2id hashing and verification to worker threads via
  `asyncio.to_thread` so FastAPI's async event loop stays non-blocking.
- Normalizes all email addresses consistently and prevents account enumeration on login
  and duplicate registration responses.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import inspect
import logging
from typing import Any
import uuid

from email_validator import EmailNotValidError, validate_email

from app.auth.passwords import (
    hash_password,
    validate_password_policy,
    verify_dummy_password,
    verify_password,
)
from app.auth.rate_limit import InMemoryAuthRateLimiter
from app.auth.repository import AuthRepository, DuplicateEmailError, UserRecord
from app.auth.tokens import generate_opaque_token, hash_session_token
from app.core.config import ApplicationSettings

logger = logging.getLogger("finance_copilot.auth.service")

MAX_EMAIL_LENGTH: int = 320
MAX_DISPLAY_NAME_LENGTH: int = 80


class AuthInputValidationError(ValueError):
    """Raised when email or display name violates input constraints."""


class RegistrationConflictError(RuntimeError):
    """Raised when registration conflicts with an existing account safely without leaking details."""


class RegistrationDisabledError(RuntimeError):
    """Raised when public self-registration is disabled for a controlled demonstration."""


class InvalidCredentialsError(RuntimeError):
    """Raised on wrong password, unknown email, or inactive account with uniform wording."""


class SessionInvalidError(RuntimeError):
    """Raised when a session cookie is missing, unknown, expired, revoked, or inactive."""


@dataclass(frozen=True)
class AuthenticatedUser:
    """Server-verified public account identity derived strictly from a validated session."""

    id: uuid.UUID
    email: str
    display_name: str
    is_active: bool
    created_at: datetime


@dataclass(frozen=True)
class AuthSessionResult:
    """Returned to API handlers to set cookies and return public user + CSRF metadata."""

    user: AuthenticatedUser
    raw_session_token: str
    csrf_token: str
    expires_at: datetime


def _utc_now() -> datetime:
    """Return the current UTC timezone-aware timestamp."""
    return datetime.now(timezone.utc)


def _ensure_utc_aware(timestamp: datetime) -> datetime:
    """Normalize naive datetimes (if ever produced in custom fixtures) to UTC."""
    if timestamp.tzinfo is None:
        return timestamp.replace(tzinfo=timezone.utc)
    return timestamp.astimezone(timezone.utc)


def normalize_and_validate_email(raw_email: str) -> str:
    """Validate syntax and canonicalize an email address to lowercase."""
    if not isinstance(raw_email, str):
        raise AuthInputValidationError("Please provide a valid email address.")
    stripped = raw_email.strip()
    if not stripped or len(stripped) > MAX_EMAIL_LENGTH:
        raise AuthInputValidationError("Please provide a valid email address.")
    try:
        validated = validate_email(stripped, check_deliverability=False)
    except EmailNotValidError as exc:
        raise AuthInputValidationError("Please provide a valid email address.") from exc
    normalized = validated.normalized.lower()
    if len(normalized) > MAX_EMAIL_LENGTH:
        raise AuthInputValidationError("Please provide a valid email address.")
    return normalized


def validate_display_name(raw_display_name: str) -> str:
    """Trim and validate a user's public display name without control characters."""
    if not isinstance(raw_display_name, str):
        raise AuthInputValidationError("Please enter your display name.")
    cleaned = raw_display_name.strip()
    if not cleaned:
        raise AuthInputValidationError("Display name cannot be blank.")
    if len(cleaned) > MAX_DISPLAY_NAME_LENGTH:
        raise AuthInputValidationError(
            f"Display name cannot exceed {MAX_DISPLAY_NAME_LENGTH} characters."
        )
    if any(ord(char) < 32 for char in cleaned):
        raise AuthInputValidationError("Display name contains unsupported control characters.")
    return cleaned


def _to_authenticated_user(user_record: UserRecord) -> AuthenticatedUser:
    """Convert internal UserRecord (containing `password_hash`) into public AuthenticatedUser."""
    return AuthenticatedUser(
        id=user_record.id,
        email=user_record.email,
        display_name=user_record.display_name,
        is_active=user_record.is_active,
        created_at=user_record.created_at,
    )


async def _maybe_await(value: Any) -> Any:
    """Support both sync InMemoryAuthRateLimiter and async PostgresAuthRateLimiter seamlessly."""
    if inspect.isawaitable(value):
        return await value
    return value


class AuthService:
    """Coordinates validation, Argon2id hashing, session persistence, and lookup."""

    def __init__(
        self,
        *,
        repository: AuthRepository,
        settings: ApplicationSettings,
        rate_limiter: Any | None = None,
    ) -> None:
        self._repository = repository
        self._settings = settings
        self._rate_limiter: Any = rate_limiter or InMemoryAuthRateLimiter(
            max_attempts=settings.auth_login_rate_limit_max_attempts,
            window_seconds=settings.auth_login_rate_limit_window_seconds,
        )

    async def _issue_session_for_user(self, user_record: UserRecord) -> AuthSessionResult:
        """Generate opaque session & CSRF tokens and store ONLY the SHA-256 session hash."""
        raw_session_token = generate_opaque_token(32)
        csrf_token = generate_opaque_token(32)
        token_hash = hash_session_token(raw_session_token)
        expires_at = _utc_now() + timedelta(hours=self._settings.auth_session_ttl_hours)

        await self._repository.create_session(
            user_id=user_record.id,
            token_hash=token_hash,
            expires_at=expires_at,
        )
        return AuthSessionResult(
            user=_to_authenticated_user(user_record),
            raw_session_token=raw_session_token,
            csrf_token=csrf_token,
            expires_at=expires_at,
        )

    async def register(
        self,
        *,
        display_name: str,
        email: str,
        password: str,
        client_ip: str = "unknown",
    ) -> AuthSessionResult:
        """Create an inactive-resistant individual account and open an authenticated session."""
        if not self._settings.allow_public_registration:
            raise RegistrationDisabledError(
                "Public self-registration is currently disabled for this controlled demonstration."
            )

        ip_key = f"register_ip:{client_ip or 'unknown'}"
        await _maybe_await(self._rate_limiter.check_allowed((ip_key,)))

        cleaned_name = validate_display_name(display_name)
        normalized_email = normalize_and_validate_email(email)
        validated_password = validate_password_policy(password)

        # Charge registration attempt against the per-IP bucket to bound scripted sign-up spam.
        await _maybe_await(self._rate_limiter.record_attempt((ip_key,)))

        # Run memory-hard Argon2id hashing on a worker thread so the ASGI loop never blocks.
        password_hash = await asyncio.to_thread(hash_password, validated_password)

        try:
            created_user = await self._repository.create_user(
                email=normalized_email,
                password_hash=password_hash,
                display_name=cleaned_name,
            )
        except DuplicateEmailError as exc:
            # Generic conflict avoids unnecessarily confirming extra account metadata.
            raise RegistrationConflictError(
                "Unable to complete registration with the provided details. "
                "If you already have an account, please sign in."
            ) from exc

        return await self._issue_session_for_user(created_user)

    async def login(
        self,
        *,
        email: str,
        password: str,
        client_ip: str = "unknown",
    ) -> AuthSessionResult:
        """Verify credentials safely with uniform errors, timing equalization, and rate limits."""
        raw_email_key = (email or "").strip().lower()[:320] or "<empty>"
        safe_ip = client_ip or "unknown"
        ip_key = f"login_ip:{safe_ip}"
        account_key = f"login_acct:{safe_ip}:{raw_email_key}"

        await _maybe_await(self._rate_limiter.check_allowed((ip_key, account_key)))

        try:
            normalized_email = normalize_and_validate_email(email)
        except AuthInputValidationError as exc:
            await _maybe_await(self._rate_limiter.record_attempt((ip_key, account_key)))
            await asyncio.to_thread(verify_dummy_password, password)
            raise InvalidCredentialsError("Invalid email or password.") from exc

        account_key = f"login_acct:{safe_ip}:{normalized_email}"
        await _maybe_await(self._rate_limiter.check_allowed((ip_key, account_key)))

        if not password or not password.strip():
            await _maybe_await(self._rate_limiter.record_attempt((ip_key, account_key)))
            await asyncio.to_thread(verify_dummy_password, "placeholder-timing-check")
            raise InvalidCredentialsError("Invalid email or password.")

        existing_user = await self._repository.get_user_by_email(normalized_email)
        if existing_user is None or not existing_user.is_active:
            # Perform dummy Argon2id verification so invalid/disabled accounts match valid timing.
            await asyncio.to_thread(verify_dummy_password, password)
            await _maybe_await(self._rate_limiter.record_attempt((ip_key, account_key)))
            raise InvalidCredentialsError("Invalid email or password.")

        password_matches = await asyncio.to_thread(
            verify_password,
            existing_user.password_hash,
            password,
        )
        if not password_matches:
            await _maybe_await(self._rate_limiter.record_attempt((ip_key, account_key)))
            raise InvalidCredentialsError("Invalid email or password.")

        # Reset the failure bucket for this account+IP upon legitimate sign-in.
        await _maybe_await(self._rate_limiter.reset_key(account_key))
        return await self._issue_session_for_user(existing_user)

    async def delete_account_with_reauth(
        self,
        *,
        user_id: uuid.UUID,
        password: str,
        client_ip: str = "unknown",
    ) -> bool:
        """Reauthenticate via Argon2id, revoke sessions, and permanently delete the user account."""
        safe_ip = client_ip or "unknown"
        delete_key = f"delete_acct:{safe_ip}:{user_id}"
        await _maybe_await(self._rate_limiter.check_allowed((delete_key,)))

        if not password or not password.strip():
            await _maybe_await(self._rate_limiter.record_attempt((delete_key,)))
            await asyncio.to_thread(verify_dummy_password, "placeholder-timing-check")
            raise InvalidCredentialsError("Current password verification failed.")

        user_record = await self._repository.get_user_by_id(user_id)
        if user_record is None or not user_record.is_active:
            await asyncio.to_thread(verify_dummy_password, password)
            await _maybe_await(self._rate_limiter.record_attempt((delete_key,)))
            raise InvalidCredentialsError("Current password verification failed.")

        password_matches = await asyncio.to_thread(
            verify_password,
            user_record.password_hash,
            password,
        )
        if not password_matches:
            await _maybe_await(self._rate_limiter.record_attempt((delete_key,)))
            raise InvalidCredentialsError("Current password verification failed.")

        await _maybe_await(self._rate_limiter.reset_key(delete_key))
        return await self._repository.delete_user(user_id, revoked_at=_utc_now())

    async def get_authenticated_user(
        self, raw_session_token: str | None
    ) -> AuthenticatedUser:
        """Resolve an active, unrevoked, non-expired session cookie into its owner."""
        if not raw_session_token or not raw_session_token.strip():
            raise SessionInvalidError("Authentication required. Please sign in.")

        token_hash = hash_session_token(raw_session_token.strip())
        session_with_user = await self._repository.get_session_with_user_by_token_hash(
            token_hash
        )
        if session_with_user is None:
            raise SessionInvalidError("Your session is invalid or has expired. Please sign in.")

        session_rec = session_with_user.session
        user_rec = session_with_user.user
        if session_rec.revoked_at is not None:
            raise SessionInvalidError("Your session has been signed out. Please sign in again.")

        if _ensure_utc_aware(session_rec.expires_at) <= _utc_now():
            raise SessionInvalidError("Your session has expired. Please sign in again.")

        if not user_rec.is_active:
            raise SessionInvalidError("This account is inactive. Please contact support.")

        return _to_authenticated_user(user_rec)

    async def logout(self, raw_session_token: str | None) -> None:
        """Revoke the active server-side session matching `raw_session_token`, if present."""
        if not raw_session_token or not raw_session_token.strip():
            return None
        token_hash = hash_session_token(raw_session_token.strip())
        await self._repository.revoke_session_by_token_hash(
            token_hash,
            revoked_at=_utc_now(),
        )
