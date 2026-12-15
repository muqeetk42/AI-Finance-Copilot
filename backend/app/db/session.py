"""Async PostgreSQL engine, session lifecycle, and fail-closed error handling.

Security invariants:
- Rejects non-PostgreSQL schemes (e.g., SQLite) so the app never silently falls back to
  an unintended local file database when PostgreSQL is missing or misconfigured.
- Never logs or includes raw `DATABASE_URL` strings (which contain credentials) in exceptions.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
import logging
from urllib.parse import urlsplit, urlunsplit

from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.core.config import ApplicationSettings

logger = logging.getLogger("finance_copilot.db")


class DatabaseConfigurationError(RuntimeError):
    """Raised when `DATABASE_URL` is missing or uses a non-PostgreSQL scheme."""


class DatabaseUnavailableError(RuntimeError):
    """Raised when PostgreSQL cannot be reached or fails during session execution."""


def normalize_async_database_url(raw_database_url: str) -> str:
    """Validate and normalize a PostgreSQL URL to use the asyncpg driver.

    Accepts `postgresql+asyncpg://`, `postgresql://`, or `postgres://` URLs and refuses
    all non-PostgreSQL backends (such as `sqlite://`) to enforce strict fail-closed semantics.
    """
    cleaned_url = raw_database_url.strip()
    if not cleaned_url:
        raise DatabaseConfigurationError(
            "DATABASE_URL is not configured. Configure a PostgreSQL connection string."
        )

    parsed_url = urlsplit(cleaned_url)
    normalized_scheme = parsed_url.scheme.lower()
    if normalized_scheme in {"postgres", "postgresql"}:
        target_scheme = "postgresql+asyncpg"
    elif normalized_scheme == "postgresql+asyncpg":
        target_scheme = "postgresql+asyncpg"
    else:
        raise DatabaseConfigurationError(
            "Unsupported database scheme. Finance Copilot requires PostgreSQL (postgresql+asyncpg://)."
        )

    if not parsed_url.hostname or not parsed_url.path or parsed_url.path == "/":
        raise DatabaseConfigurationError(
            "Invalid PostgreSQL DATABASE_URL format; expected host and database name."
        )

    return urlunsplit(
        (
            target_scheme,
            parsed_url.netloc,
            parsed_url.path,
            parsed_url.query,
            parsed_url.fragment,
        )
    )


class DatabaseManager:
    """Manages SQLAlchemy async PostgreSQL engine creation, transactions, and shutdown."""

    def __init__(self, settings: ApplicationSettings) -> None:
        self._settings = settings
        self._engine: AsyncEngine | None = None
        self._session_factory: async_sessionmaker[AsyncSession] | None = None

    @property
    def is_configured(self) -> bool:
        """Return True when a non-empty DATABASE_URL setting is present."""
        return self._settings.database_configured

    def _ensure_initialized(self) -> async_sessionmaker[AsyncSession]:
        """Lazily build the AsyncEngine on demand, failing closed when misconfigured."""
        if self._session_factory is not None:
            return self._session_factory

        try:
            async_database_url = normalize_async_database_url(self._settings.database_url)
        except DatabaseConfigurationError as config_exc:
            # Map missing/invalid DB URL to DatabaseUnavailableError so HTTP handlers return 503.
            raise DatabaseUnavailableError(
                "Authentication database is not configured or cannot be reached."
            ) from config_exc

        self._engine = create_async_engine(
            async_database_url,
            pool_pre_ping=True,
            pool_size=self._settings.db_pool_size,
            max_overflow=self._settings.db_max_overflow,
            connect_args={"timeout": self._settings.db_connect_timeout_seconds},
        )
        self._session_factory = async_sessionmaker(
            bind=self._engine,
            class_=AsyncSession,
            expire_on_commit=False,
            autoflush=False,
        )
        return self._session_factory

    @asynccontextmanager
    async def session_scope(self) -> AsyncIterator[AsyncSession]:
        """Provide an async transactional session that commits on success and rolls back on error."""
        session_factory = self._ensure_initialized()
        session = session_factory()
        try:
            yield session
            await session.commit()
        except Exception:
            try:
                await session.rollback()
            except Exception as rollback_exc:
                logger.warning(
                    "Database session rollback raised %s during cleanup.",
                    type(rollback_exc).__name__,
                )
            raise
        finally:
            await session.close()

    async def check_connection(self) -> bool:
        """Execute a lightweight `SELECT 1` probe to verify PostgreSQL connectivity."""
        try:
            async with self.session_scope() as session:
                await session.execute(text("SELECT 1"))
            return True
        except Exception as exc:
            logger.warning(
                "PostgreSQL connectivity check failed (type=%s).",
                type(exc).__name__,
            )
            return False

    async def dispose(self) -> None:
        """Dispose the pooled SQLAlchemy async engine cleanly during app shutdown."""
        if self._engine is not None:
            await self._engine.dispose()
            self._engine = None
            self._session_factory = None
