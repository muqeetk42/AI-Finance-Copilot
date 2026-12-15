"""PostgreSQL-backed shared API quota, concurrency lease, and auth rate-limit protection (Phase 7 / FC-016).

Architecture & Concurrency Guarantees:
- Uses the existing PostgreSQL database (`rate_limit_counters` and `llm_concurrency_leases`)
  with ZERO external services (no Redis required).
- Enforces configurable per-user (hourly/daily) and shared application-wide (hourly/daily)
  inference ceilings atomically across concurrent requests, multiple workers, and restarts.
- Bounds simultaneous upstream LLM dispatches with short-TTL PostgreSQL leases acquired in
  a short committed transaction BEFORE upstream dispatch and deleted immediately in `finally`
  — so database transactions are NEVER held open while awaiting Groq responses.
- Counts EVERY upstream inference attempt (including Round 1 + Round 2 tool-calling turns and
  grounded RAG calls) by wrapping `BaseLLMProvider` in `QuotaEnforcedLLMProvider`.
- Clearly scopes accounting to Finance Copilot's own dispatches: application-local counters
  cannot observe external quota usage if another application shares the same Groq API key.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from contextvars import ContextVar
from datetime import datetime, timedelta, timezone
import hashlib
import logging
import math
from typing import Any
import uuid

from sqlalchemy import delete, func, select, text
from sqlalchemy.exc import SQLAlchemyError

from app.auth.rate_limit import AuthRateLimitError, InMemoryAuthRateLimiter
from app.core.config import ApplicationSettings
from app.db.models import LLMConcurrencyLease, RateLimitCounter
from app.db.session import DatabaseManager, DatabaseUnavailableError
from app.llm.base import (
    BaseLLMProvider,
    LLMGenerationResult,
    LLMMessage,
    LLMProviderError,
    LLMRateLimitError,
    LLMRateLimitInfo,
    LLMToolConversationMessage,
    ToolChoiceMode,
)

logger = logging.getLogger("finance_copilot.quota")

# ContextVar populated around authenticated chat turns so `QuotaEnforcedLLMProvider` attributes
# every upstream inference attempt (including multi-round tool calls) to the verified server user.
active_inference_user_id: ContextVar[uuid.UUID | None] = ContextVar(
    "active_inference_user_id",
    default=None,
)

# Stable 32-bit PostgreSQL transaction advisory lock key serializing concurrency lease checks.
_CONCURRENCY_ADVISORY_LOCK_KEY: int = 7042001

# Atomic upsert-with-ceiling SQL executed inside PostgreSQL for each fixed-window bucket.
_ATOMIC_INCREMENT_BUCKET_SQL = text(
    """
    INSERT INTO rate_limit_counters (
        bucket_key, scope, window_start, window_expires_at, hit_count, updated_at
    )
    VALUES (:bucket_key, :scope, :window_start, :window_expires_at, 1, :now)
    ON CONFLICT (bucket_key) DO UPDATE
    SET
        hit_count = CASE
            WHEN rate_limit_counters.window_expires_at <= :now THEN 1
            ELSE rate_limit_counters.hit_count + 1
        END,
        window_start = CASE
            WHEN rate_limit_counters.window_expires_at <= :now THEN :window_start
            ELSE rate_limit_counters.window_start
        END,
        window_expires_at = CASE
            WHEN rate_limit_counters.window_expires_at <= :now THEN :window_expires_at
            ELSE rate_limit_counters.window_expires_at
        END,
        updated_at = :now
    WHERE
        rate_limit_counters.window_expires_at <= :now
        OR rate_limit_counters.hit_count < :limit
    RETURNING hit_count, window_expires_at
    """
)

# Atomic unconditional hit increment (used for recording failed auth attempts).
_RECORD_HIT_BUCKET_SQL = text(
    """
    INSERT INTO rate_limit_counters (
        bucket_key, scope, window_start, window_expires_at, hit_count, updated_at
    )
    VALUES (:bucket_key, :scope, :window_start, :window_expires_at, 1, :now)
    ON CONFLICT (bucket_key) DO UPDATE
    SET
        hit_count = CASE
            WHEN rate_limit_counters.window_expires_at <= :now THEN 1
            ELSE rate_limit_counters.hit_count + 1
        END,
        window_start = CASE
            WHEN rate_limit_counters.window_expires_at <= :now THEN :window_start
            ELSE rate_limit_counters.window_start
        END,
        window_expires_at = CASE
            WHEN rate_limit_counters.window_expires_at <= :now THEN :window_expires_at
            ELSE rate_limit_counters.window_expires_at
        END,
        updated_at = :now
    RETURNING hit_count, window_expires_at
    """
)


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _is_undefined_table_error(exc: BaseException) -> bool:
    """Detect PostgreSQL SQLSTATE 42P01 (`undefined_table`) during pre-0003 local migration tests."""
    orig = getattr(exc, "orig", None)
    sqlstate = getattr(orig, "sqlstate", None)
    if sqlstate == "42P01":
        return True
    detail = str(orig or exc).lower()
    return "undefinedtable" in detail or (
        "relation" in detail and "does not exist" in detail
    )


def _hash_rate_limit_identifier(raw_key: str) -> str:
    """Hash raw auth identifiers (email/IP) so private strings are never stored in rate-limit tables."""
    return hashlib.sha256(raw_key.encode("utf-8")).hexdigest()[:40]


def _hour_window_bounds(now: datetime) -> tuple[str, datetime, datetime]:
    """Return deterministic UTC hour bucket suffix, start, and expiry timestamps."""
    start = now.replace(minute=0, second=0, microsecond=0)
    expires = start + timedelta(hours=1)
    return start.strftime("%Y%m%d%H"), start, expires


def _day_window_bounds(now: datetime) -> tuple[str, datetime, datetime]:
    """Return deterministic UTC day bucket suffix, start, and expiry timestamps."""
    start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    expires = start + timedelta(days=1)
    return start.strftime("%Y%m%d"), start, expires


class SharedQuotaService:
    """PostgreSQL-backed shared inference quota and bounded-concurrency coordinator."""

    def __init__(
        self,
        *,
        database_manager: DatabaseManager,
        settings: ApplicationSettings,
    ) -> None:
        self._db = database_manager
        self._settings = settings

    @property
    def is_active(self) -> bool:
        """True whenever shared quota enforcement is enabled and PostgreSQL is configured."""
        return bool(
            self._settings.enable_shared_quota_enforcement and self._db.is_configured
        )

    def _lease_ttl_seconds(self) -> int:
        """Safety TTL ensuring crashed worker leases self-expire shortly after LLM timeout."""
        return max(60, math.ceil(self._settings.llm_timeout_seconds) + 30)

    async def _release_lease(self, lease_id: uuid.UUID) -> None:
        """Delete an acquired concurrency lease in a short independent transaction."""
        try:
            async with self._db.session_scope() as session:
                await session.execute(
                    delete(LLMConcurrencyLease).where(LLMConcurrencyLease.id == lease_id)
                )
        except Exception as exc:
            # Non-fatal cleanup error: short lease TTL guarantees automatic expiration.
            logger.warning(
                "Could not immediately release LLM concurrency lease (type=%s); TTL will expire it.",
                type(exc).__name__,
            )

    @asynccontextmanager
    async def acquire_inference_slot(
        self,
        *,
        user_id: uuid.UUID | None,
    ) -> AsyncIterator[None]:
        """Atomically verify & consume 1 inference quota unit and hold a bounded concurrency lease.

        No PostgreSQL transaction remains open while yielding to the caller's upstream LLM call.
        """
        if not self._settings.enable_shared_quota_enforcement:
            yield
            return

        if not self._db.is_configured:
            if not self._settings.is_local_dev_or_test_environment:
                raise LLMProviderError(
                    "Shared AI quota database is unavailable. Inference cannot proceed safely.",
                    http_status_code=503,
                    error_title="Service Unavailable",
                    error_code="quota_service_unavailable",
                )
            # Offline unit tests without PostgreSQL intentionally bypass DB-backed quota.
            yield
            return

        lease_id = uuid.uuid4()
        now = _utc_now()
        lease_owner = user_id or uuid.UUID(int=0)
        lease_expires_at = now + timedelta(seconds=self._lease_ttl_seconds())

        hour_tag, hour_start, hour_expires = _hour_window_bounds(now)
        day_tag, day_start, day_expires = _day_window_bounds(now)

        buckets_to_charge: list[tuple[str, str, datetime, datetime, int, str]] = []
        if user_id is not None:
            buckets_to_charge.append(
                (
                    f"llm:user:{user_id}:hour:{hour_tag}",
                    "llm_user_hour",
                    hour_start,
                    hour_expires,
                    self._settings.quota_user_hourly_inference_limit,
                    "Your hourly AI inference limit has been reached. Please wait before sending another AI question.",
                )
            )
            buckets_to_charge.append(
                (
                    f"llm:user:{user_id}:day:{day_tag}",
                    "llm_user_day",
                    day_start,
                    day_expires,
                    self._settings.quota_user_daily_inference_limit,
                    "Your daily AI inference limit has been reached. Dashboard, profile, and history features remain available.",
                )
            )

        buckets_to_charge.append(
            (
                f"llm:global:hour:{hour_tag}",
                "llm_global_hour",
                hour_start,
                hour_expires,
                self._settings.quota_global_hourly_inference_limit,
                "The shared application hourly AI inference limit has been reached. Please try again shortly.",
            )
        )
        buckets_to_charge.append(
            (
                f"llm:global:day:{day_tag}",
                "llm_global_day",
                day_start,
                day_expires,
                self._settings.quota_global_daily_inference_limit,
                "The shared application daily AI inference budget has been reached. Please try again after reset.",
            )
        )

        lease_acquired = False
        try:
            async with self._db.session_scope() as session:
                # 1. Serialize concurrency checks atomically across workers with a xact advisory lock.
                await session.execute(
                    text("SELECT pg_advisory_xact_lock(:lock_key)"),
                    {"lock_key": _CONCURRENCY_ADVISORY_LOCK_KEY},
                )
                # Evict any expired leases from previously crashed workers.
                await session.execute(
                    delete(LLMConcurrencyLease).where(LLMConcurrencyLease.expires_at <= now)
                )

                active_global_count = int(
                    (
                        await session.execute(
                            select(func.count(LLMConcurrencyLease.id)).where(
                                LLMConcurrencyLease.expires_at > now
                            )
                        )
                    ).scalar_one()
                )
                if active_global_count >= self._settings.quota_max_concurrent_inferences:
                    raise LLMRateLimitError(
                        "Finance Copilot is currently handling the maximum number of simultaneous AI requests. "
                        "Please wait a few seconds and try again.",
                        rate_limit_info=LLMRateLimitInfo(retry_after_seconds=5.0),
                    )

                if user_id is not None:
                    active_user_count = int(
                        (
                            await session.execute(
                                select(func.count(LLMConcurrencyLease.id)).where(
                                    LLMConcurrencyLease.user_id == user_id,
                                    LLMConcurrencyLease.expires_at > now,
                                )
                            )
                        ).scalar_one()
                    )
                    if active_user_count >= self._settings.quota_max_concurrent_per_user:
                        raise LLMRateLimitError(
                            "You already have the maximum number of concurrent AI requests running. "
                            "Please wait for your current question to finish.",
                            rate_limit_info=LLMRateLimitInfo(retry_after_seconds=3.0),
                        )

                # 2. Atomically charge all hourly/daily buckets inside this single transaction.
                # If any later bucket (e.g., global limit) rejects, SQLAlchemy rolls back all
                # prior increments cleanly so no phantom quota units are consumed.
                for (
                    bucket_key,
                    scope,
                    win_start,
                    win_expires,
                    limit_val,
                    rejection_message,
                ) in buckets_to_charge:
                    row = (
                        await session.execute(
                            _ATOMIC_INCREMENT_BUCKET_SQL,
                            {
                                "bucket_key": bucket_key,
                                "scope": scope,
                                "window_start": win_start,
                                "window_expires_at": win_expires,
                                "now": now,
                                "limit": limit_val,
                            },
                        )
                    ).first()
                    if row is None:
                        existing_expires = (
                            await session.execute(
                                select(RateLimitCounter.window_expires_at).where(
                                    RateLimitCounter.bucket_key == bucket_key
                                )
                            )
                        ).scalar_one_or_none()
                        retry_seconds = (
                            max(1, math.ceil((existing_expires - now).total_seconds()))
                            if existing_expires is not None
                            else max(1, math.ceil((win_expires - now).total_seconds()))
                        )
                        raise LLMRateLimitError(
                            rejection_message,
                            rate_limit_info=LLMRateLimitInfo(
                                retry_after_seconds=float(retry_seconds)
                            ),
                        )

                # 3. Record concurrency lease and commit immediately (transaction closes here!).
                session.add(
                    LLMConcurrencyLease(
                        id=lease_id,
                        user_id=lease_owner,
                        created_at=now,
                        expires_at=lease_expires_at,
                    )
                )
                lease_acquired = True
        except LLMRateLimitError:
            raise
        except (DatabaseUnavailableError, SQLAlchemyError, OSError, TimeoutError) as exc:
            if (
                self._settings.is_local_dev_or_test_environment
                and _is_undefined_table_error(exc)
            ):
                logger.warning(
                    "Shared quota tables not yet migrated in local dev/test; skipping DB quota check."
                )
            else:
                logger.warning(
                    "Shared quota database check failed closed (type=%s).",
                    type(exc).__name__,
                )
                raise LLMProviderError(
                    "AI quota verification is temporarily unavailable. Please try again shortly.",
                    http_status_code=503,
                    error_title="Service Unavailable",
                    error_code="quota_service_unavailable",
                ) from exc

        try:
            yield
        finally:
            if lease_acquired:
                await self._release_lease(lease_id)


class QuotaEnforcedLLMProvider(BaseLLMProvider):
    """Decorator enforcing PostgreSQL shared quota & concurrency BEFORE every upstream LLM call."""

    def __init__(
        self,
        *,
        delegate: BaseLLMProvider,
        quota_service: SharedQuotaService,
    ) -> None:
        self._delegate = delegate
        self._quota_service = quota_service

    @property
    def provider_name(self) -> str:
        return self._delegate.provider_name

    @property
    def model_id(self) -> str:
        return self._delegate.model_id

    @property
    def is_mock(self) -> bool:
        return self._delegate.is_mock

    @property
    def session_request_count(self) -> int:
        return int(getattr(self._delegate, "session_request_count", 0))

    @property
    def max_session_requests(self) -> int:
        return int(getattr(self._delegate, "max_session_requests", 0))

    async def generate_response(
        self,
        user_message: str,
        system_prompt: str,
        conversation_history: Sequence[LLMMessage] = (),
    ) -> LLMGenerationResult:
        user_id = active_inference_user_id.get()
        async with self._quota_service.acquire_inference_slot(user_id=user_id):
            return await self._delegate.generate_response(
                user_message=user_message,
                system_prompt=system_prompt,
                conversation_history=conversation_history,
            )

    async def generate_with_tools(
        self,
        *,
        system_prompt: str,
        messages: Sequence[LLMToolConversationMessage],
        tools: Sequence[dict[str, Any]] = (),
        tool_choice: ToolChoiceMode | None = "auto",
    ) -> LLMGenerationResult:
        user_id = active_inference_user_id.get()
        async with self._quota_service.acquire_inference_slot(user_id=user_id):
            return await self._delegate.generate_with_tools(
                system_prompt=system_prompt,
                messages=messages,
                tools=tools,
                tool_choice=tool_choice,
            )

    async def close(self) -> None:
        await self._delegate.close()


class PostgresAuthRateLimiter:
    """PostgreSQL-backed auth abuse rate limiter persisting across worker restarts (Phase 7 / FC-016).

    Stores SHA-256 digests of raw keys (never plaintext emails or IP addresses) in
    `rate_limit_counters`. Falls back to `InMemoryAuthRateLimiter` ONLY in local dev/test
    environments when PostgreSQL is unconfigured or pre-0003 migrations are under test.
    """

    def __init__(
        self,
        *,
        database_manager: DatabaseManager,
        settings: ApplicationSettings,
        max_attempts: int | None = None,
        window_seconds: int | None = None,
    ) -> None:
        self._db = database_manager
        self._settings = settings
        self._max_attempts = max(
            1,
            max_attempts
            if max_attempts is not None
            else settings.auth_login_rate_limit_max_attempts,
        )
        self._window_seconds = max(
            10,
            window_seconds
            if window_seconds is not None
            else settings.auth_login_rate_limit_window_seconds,
        )
        self._local_fallback = InMemoryAuthRateLimiter(
            max_attempts=self._max_attempts,
            window_seconds=self._window_seconds,
        )

    @staticmethod
    def _bucket_key(raw_key: str) -> str:
        prefix = raw_key.split(":", 1)[0][:24]
        return f"auth:{prefix}:{_hash_rate_limit_identifier(raw_key)}"

    async def check_allowed(self, keys: tuple[str, ...]) -> None:
        if not self._db.is_configured:
            self._local_fallback.check_allowed(keys)
            return

        now = _utc_now()
        bucket_keys = [self._bucket_key(k) for k in keys]
        try:
            async with self._db.session_scope() as session:
                rows = (
                    await session.execute(
                        select(
                            RateLimitCounter.bucket_key,
                            RateLimitCounter.hit_count,
                            RateLimitCounter.window_expires_at,
                        ).where(RateLimitCounter.bucket_key.in_(bucket_keys))
                    )
                ).all()
                for _bkey, hit_count, expires_at in rows:
                    if expires_at > now and hit_count >= self._max_attempts:
                        retry_after = max(1, math.ceil((expires_at - now).total_seconds()))
                        raise AuthRateLimitError(
                            "Too many authentication attempts. Please wait a moment and try again.",
                            retry_after_seconds=retry_after,
                        )
        except AuthRateLimitError:
            raise
        except (DatabaseUnavailableError, SQLAlchemyError, OSError, TimeoutError) as exc:
            if (
                self._settings.is_local_dev_or_test_environment
                and _is_undefined_table_error(exc)
            ):
                self._local_fallback.check_allowed(keys)
                return
            logger.warning(
                "PostgreSQL auth rate-limit check unavailable (type=%s).",
                type(exc).__name__,
            )
            raise DatabaseUnavailableError(
                "Authentication rate-limit service is temporarily unavailable."
            ) from exc

    async def record_attempt(self, keys: tuple[str, ...]) -> None:
        if not self._db.is_configured:
            self._local_fallback.record_attempt(keys)
            return

        now = _utc_now()
        expires_at = now + timedelta(seconds=self._window_seconds)
        try:
            async with self._db.session_scope() as session:
                for raw_key in keys:
                    scope_prefix = f"auth_{raw_key.split(':', 1)[0][:20]}"
                    await session.execute(
                        _RECORD_HIT_BUCKET_SQL,
                        {
                            "bucket_key": self._bucket_key(raw_key),
                            "scope": scope_prefix,
                            "window_start": now,
                            "window_expires_at": expires_at,
                            "now": now,
                        },
                    )
        except (DatabaseUnavailableError, SQLAlchemyError, OSError, TimeoutError) as exc:
            if (
                self._settings.is_local_dev_or_test_environment
                and _is_undefined_table_error(exc)
            ):
                self._local_fallback.record_attempt(keys)
                return
            logger.warning(
                "PostgreSQL auth rate-limit record failed (type=%s).",
                type(exc).__name__,
            )
            raise DatabaseUnavailableError(
                "Authentication rate-limit service is temporarily unavailable."
            ) from exc

    async def reset_key(self, key: str) -> None:
        if not self._db.is_configured:
            self._local_fallback.reset_key(key)
            return

        try:
            async with self._db.session_scope() as session:
                await session.execute(
                    delete(RateLimitCounter).where(
                        RateLimitCounter.bucket_key == self._bucket_key(key)
                    )
                )
        except (DatabaseUnavailableError, SQLAlchemyError, OSError, TimeoutError) as exc:
            if (
                self._settings.is_local_dev_or_test_environment
                and _is_undefined_table_error(exc)
            ):
                self._local_fallback.reset_key(key)
                return
            logger.warning(
                "PostgreSQL auth rate-limit reset failed (type=%s).",
                type(exc).__name__,
            )
