"""Repository abstraction and PostgreSQL implementation for users and sessions."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
import logging
from typing import Protocol
import uuid

from sqlalchemy import delete, select, update
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from app.db.models import User, UserSession, utc_now
from app.db.session import DatabaseManager, DatabaseUnavailableError

logger = logging.getLogger("finance_copilot.auth.repository")


class DuplicateEmailError(RuntimeError):
    """Raised when attempting to create a user with an already-registered email."""


@dataclass(frozen=True)
class UserRecord:
    """Internal repository representation of a user account."""

    id: uuid.UUID
    email: str
    password_hash: str
    display_name: str
    is_active: bool
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True)
class SessionRecord:
    """Internal repository representation of a persisted hashed user session."""

    id: uuid.UUID
    user_id: uuid.UUID
    token_hash: str
    created_at: datetime
    expires_at: datetime
    revoked_at: datetime | None


@dataclass(frozen=True)
class SessionWithUser:
    """Combined session and user record returned from single-query token lookups."""

    session: SessionRecord
    user: UserRecord


class AuthRepository(Protocol):
    """Typed storage contract separating authentication logic from ORM/driver details."""

    async def create_user(
        self,
        *,
        email: str,
        password_hash: str,
        display_name: str,
    ) -> UserRecord:
        """Persist a new user row and raise DuplicateEmailError on email collision."""
        ...

    async def get_user_by_email(self, email: str) -> UserRecord | None:
        """Fetch a user by canonical lowercase email, or return None if absent."""
        ...

    async def get_user_by_id(self, user_id: uuid.UUID) -> UserRecord | None:
        """Fetch a user by UUID primary key, or return None if absent."""
        ...

    async def create_session(
        self,
        *,
        user_id: uuid.UUID,
        token_hash: str,
        expires_at: datetime,
    ) -> SessionRecord:
        """Persist a hashed session record linked to `user_id`."""
        ...

    async def get_session_with_user_by_token_hash(
        self, token_hash: str
    ) -> SessionWithUser | None:
        """Look up a session and its owner atomically by SHA-256 token digest."""
        ...

    async def revoke_session_by_token_hash(
        self,
        token_hash: str,
        *,
        revoked_at: datetime,
    ) -> bool:
        """Mark an active session revoked; returns True if an unrevoked row was updated."""
        ...

    async def revoke_all_user_sessions(
        self,
        user_id: uuid.UUID,
        *,
        revoked_at: datetime,
    ) -> int:
        """Revoke all unrevoked sessions belonging to `user_id`."""
        ...

    async def delete_user(
        self,
        user_id: uuid.UUID,
        *,
        revoked_at: datetime,
    ) -> bool:
        """Atomically revoke sessions and delete `user_id` (cascading all owned records)."""
        ...


def _orm_user_to_record(orm_user: User) -> UserRecord:
    """Copy SQLAlchemy `User` columns into an immutable `UserRecord` snapshot."""
    return UserRecord(
        id=orm_user.id,
        email=orm_user.email,
        password_hash=orm_user.password_hash,
        display_name=orm_user.display_name,
        is_active=orm_user.is_active,
        created_at=orm_user.created_at,
        updated_at=orm_user.updated_at,
    )


def _orm_session_to_record(orm_session: UserSession) -> SessionRecord:
    """Copy SQLAlchemy `UserSession` columns into an immutable `SessionRecord` snapshot."""
    return SessionRecord(
        id=orm_session.id,
        user_id=orm_session.user_id,
        token_hash=orm_session.token_hash,
        created_at=orm_session.created_at,
        expires_at=orm_session.expires_at,
        revoked_at=orm_session.revoked_at,
    )


def _is_unique_violation(integrity_exc: IntegrityError) -> bool:
    """Detect PostgreSQL unique-constraint violations cleanly across asyncpg/psycopg wrappers."""
    orig = getattr(integrity_exc, "orig", None)
    sqlstate = getattr(orig, "sqlstate", None)
    if sqlstate == "23505":
        return True
    detail_text = str(orig or integrity_exc).lower()
    return "unique" in detail_text or "duplicate" in detail_text or "uq_users_email" in detail_text


class PostgresAuthRepository:
    """PostgreSQL implementation of `AuthRepository` using SQLAlchemy 2.x AsyncSession."""

    def __init__(self, database_manager: DatabaseManager) -> None:
        self._db = database_manager

    async def create_user(
        self,
        *,
        email: str,
        password_hash: str,
        display_name: str,
    ) -> UserRecord:
        try:
            async with self._db.session_scope() as session:
                new_user = User(
                    id=uuid.uuid4(),
                    email=email,
                    password_hash=password_hash,
                    display_name=display_name,
                    is_active=True,
                )
                session.add(new_user)
                await session.flush()
                await session.refresh(new_user)
                return _orm_user_to_record(new_user)
        except IntegrityError as exc:
            if _is_unique_violation(exc):
                raise DuplicateEmailError("Duplicate user email address.") from exc
            logger.warning("Database integrity error creating user (type=%s).", type(exc).__name__)
            raise DatabaseUnavailableError(
                "Authentication database error while creating account."
            ) from exc
        except (SQLAlchemyError, OSError, TimeoutError) as exc:
            logger.warning(
                "PostgreSQL unavailable in create_user (type=%s).",
                type(exc).__name__,
            )
            raise DatabaseUnavailableError(
                "Authentication database is temporarily unavailable."
            ) from exc

    async def get_user_by_email(self, email: str) -> UserRecord | None:
        try:
            async with self._db.session_scope() as session:
                stmt = select(User).where(User.email == email)
                result = await session.execute(stmt)
                orm_user = result.scalar_one_or_none()
                return _orm_user_to_record(orm_user) if orm_user is not None else None
        except (SQLAlchemyError, OSError, TimeoutError) as exc:
            logger.warning(
                "PostgreSQL unavailable in get_user_by_email (type=%s).",
                type(exc).__name__,
            )
            raise DatabaseUnavailableError(
                "Authentication database is temporarily unavailable."
            ) from exc

    async def get_user_by_id(self, user_id: uuid.UUID) -> UserRecord | None:
        try:
            async with self._db.session_scope() as session:
                stmt = select(User).where(User.id == user_id)
                result = await session.execute(stmt)
                orm_user = result.scalar_one_or_none()
                return _orm_user_to_record(orm_user) if orm_user is not None else None
        except (SQLAlchemyError, OSError, TimeoutError) as exc:
            logger.warning(
                "PostgreSQL unavailable in get_user_by_id (type=%s).",
                type(exc).__name__,
            )
            raise DatabaseUnavailableError(
                "Authentication database is temporarily unavailable."
            ) from exc

    async def create_session(
        self,
        *,
        user_id: uuid.UUID,
        token_hash: str,
        expires_at: datetime,
    ) -> SessionRecord:
        try:
            async with self._db.session_scope() as session:
                new_session = UserSession(
                    id=uuid.uuid4(),
                    user_id=user_id,
                    token_hash=token_hash,
                    created_at=utc_now(),
                    expires_at=expires_at,
                    revoked_at=None,
                )
                session.add(new_session)
                await session.flush()
                await session.refresh(new_session)
                return _orm_session_to_record(new_session)
        except (SQLAlchemyError, OSError, TimeoutError) as exc:
            logger.warning(
                "PostgreSQL unavailable in create_session (type=%s).",
                type(exc).__name__,
            )
            raise DatabaseUnavailableError(
                "Authentication database is temporarily unavailable."
            ) from exc

    async def get_session_with_user_by_token_hash(
        self, token_hash: str
    ) -> SessionWithUser | None:
        try:
            async with self._db.session_scope() as session:
                stmt = (
                    select(UserSession, User)
                    .join(User, UserSession.user_id == User.id)
                    .where(UserSession.token_hash == token_hash)
                )
                row = (await session.execute(stmt)).first()
                if row is None:
                    return None
                orm_session, orm_user = row
                return SessionWithUser(
                    session=_orm_session_to_record(orm_session),
                    user=_orm_user_to_record(orm_user),
                )
        except (SQLAlchemyError, OSError, TimeoutError) as exc:
            logger.warning(
                "PostgreSQL unavailable in get_session_with_user_by_token_hash (type=%s).",
                type(exc).__name__,
            )
            raise DatabaseUnavailableError(
                "Authentication database is temporarily unavailable."
            ) from exc

    async def revoke_session_by_token_hash(
        self,
        token_hash: str,
        *,
        revoked_at: datetime,
    ) -> bool:
        try:
            async with self._db.session_scope() as session:
                stmt = (
                    update(UserSession)
                    .where(
                        UserSession.token_hash == token_hash,
                        UserSession.revoked_at.is_(None),
                    )
                    .values(revoked_at=revoked_at)
                )
                result = await session.execute(stmt)
                return bool(result.rowcount and result.rowcount > 0)
        except (SQLAlchemyError, OSError, TimeoutError) as exc:
            logger.warning(
                "PostgreSQL unavailable in revoke_session_by_token_hash (type=%s).",
                type(exc).__name__,
            )
            raise DatabaseUnavailableError(
                "Authentication database is temporarily unavailable."
            ) from exc

    async def revoke_all_user_sessions(
        self,
        user_id: uuid.UUID,
        *,
        revoked_at: datetime,
    ) -> int:
        try:
            async with self._db.session_scope() as session:
                stmt = (
                    update(UserSession)
                    .where(
                        UserSession.user_id == user_id,
                        UserSession.revoked_at.is_(None),
                    )
                    .values(revoked_at=revoked_at)
                )
                result = await session.execute(stmt)
                return int(result.rowcount or 0)
        except (SQLAlchemyError, OSError, TimeoutError) as exc:
            logger.warning(
                "PostgreSQL unavailable in revoke_all_user_sessions (type=%s).",
                type(exc).__name__,
            )
            raise DatabaseUnavailableError(
                "Authentication database is temporarily unavailable."
            ) from exc

    async def delete_user(
        self,
        user_id: uuid.UUID,
        *,
        revoked_at: datetime,
    ) -> bool:
        """Transactionally revoke all sessions and delete the user row (cascading all owned tables)."""
        try:
            async with self._db.session_scope() as session:
                await session.execute(
                    update(UserSession)
                    .where(
                        UserSession.user_id == user_id,
                        UserSession.revoked_at.is_(None),
                    )
                    .values(revoked_at=revoked_at)
                )
                result = await session.execute(delete(User).where(User.id == user_id))
                return bool(result.rowcount and result.rowcount > 0)
        except (SQLAlchemyError, OSError, TimeoutError) as exc:
            logger.warning(
                "PostgreSQL unavailable in delete_user (type=%s).",
                type(exc).__name__,
            )
            raise DatabaseUnavailableError(
                "Authentication database is temporarily unavailable."
            ) from exc
