"""Isolated in-memory authentication repository & test client helpers (TESTS ONLY).

NEVER import or enable `InMemoryAuthRepository` as a runtime fallback in production.
Production and staging ALWAYS require real PostgreSQL via `PostgresAuthRepository`.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from typing import Any
import uuid

from fastapi import FastAPI
from fastapi.testclient import TestClient
import httpx

from app.auth.repository import (
    DuplicateEmailError,
    SessionRecord,
    SessionWithUser,
    UserRecord,
)
from app.core.config import ApplicationSettings
from app.main import create_application
from app.services.chat_service import ChatService


class InMemoryAuthRepository:
    """Thread/async-safe in-memory `AuthRepository` preserving PostgreSQL semantics for tests."""

    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        self._users_by_id: dict[uuid.UUID, UserRecord] = {}
        self._user_ids_by_email: dict[str, uuid.UUID] = {}
        self._sessions_by_token_hash: dict[str, SessionRecord] = {}

    async def create_user(
        self,
        *,
        email: str,
        password_hash: str,
        display_name: str,
    ) -> UserRecord:
        async with self._lock:
            if email in self._user_ids_by_email:
                raise DuplicateEmailError("Duplicate user email address.")
            now = datetime.now(timezone.utc)
            user_record = UserRecord(
                id=uuid.uuid4(),
                email=email,
                password_hash=password_hash,
                display_name=display_name,
                is_active=True,
                created_at=now,
                updated_at=now,
            )
            self._users_by_id[user_record.id] = user_record
            self._user_ids_by_email[email] = user_record.id
            return user_record

    async def get_user_by_email(self, email: str) -> UserRecord | None:
        async with self._lock:
            user_id = self._user_ids_by_email.get(email)
            if user_id is None:
                return None
            return self._users_by_id.get(user_id)

    async def get_user_by_id(self, user_id: uuid.UUID) -> UserRecord | None:
        async with self._lock:
            return self._users_by_id.get(user_id)

    async def create_session(
        self,
        *,
        user_id: uuid.UUID,
        token_hash: str,
        expires_at: datetime,
    ) -> SessionRecord:
        async with self._lock:
            if user_id not in self._users_by_id:
                raise KeyError(f"Foreign key violation: unknown user_id {user_id}")
            session_record = SessionRecord(
                id=uuid.uuid4(),
                user_id=user_id,
                token_hash=token_hash,
                created_at=datetime.now(timezone.utc),
                expires_at=expires_at,
                revoked_at=None,
            )
            self._sessions_by_token_hash[token_hash] = session_record
            return session_record

    async def get_session_with_user_by_token_hash(
        self, token_hash: str
    ) -> SessionWithUser | None:
        async with self._lock:
            session_record = self._sessions_by_token_hash.get(token_hash)
            if session_record is None:
                return None
            user_record = self._users_by_id.get(session_record.user_id)
            if user_record is None:
                return None
            return SessionWithUser(session=session_record, user=user_record)

    async def revoke_session_by_token_hash(
        self,
        token_hash: str,
        *,
        revoked_at: datetime,
    ) -> bool:
        async with self._lock:
            existing = self._sessions_by_token_hash.get(token_hash)
            if existing is None or existing.revoked_at is not None:
                return False
            self._sessions_by_token_hash[token_hash] = SessionRecord(
                id=existing.id,
                user_id=existing.user_id,
                token_hash=existing.token_hash,
                created_at=existing.created_at,
                expires_at=existing.expires_at,
                revoked_at=revoked_at,
            )
            return True

    async def revoke_all_user_sessions(
        self,
        user_id: uuid.UUID,
        *,
        revoked_at: datetime,
    ) -> int:
        async with self._lock:
            count = 0
            for token_hash, existing in list(self._sessions_by_token_hash.items()):
                if existing.user_id == user_id and existing.revoked_at is None:
                    self._sessions_by_token_hash[token_hash] = SessionRecord(
                        id=existing.id,
                        user_id=existing.user_id,
                        token_hash=existing.token_hash,
                        created_at=existing.created_at,
                        expires_at=existing.expires_at,
                        revoked_at=revoked_at,
                    )
                    count += 1
            return count

    async def delete_user(
        self,
        user_id: uuid.UUID,
        *,
        revoked_at: datetime,
    ) -> bool:
        async with self._lock:
            existing = self._users_by_id.pop(user_id, None)
            if existing is None:
                return False
            self._user_ids_by_email.pop(existing.email, None)
            for token_hash, sess in list(self._sessions_by_token_hash.items()):
                if sess.user_id == user_id:
                    self._sessions_by_token_hash.pop(token_hash, None)
            return True

    # ------------------------------------------------------------------
    # Test-only inspection and mutation helpers
    # ------------------------------------------------------------------

    async def set_user_active(self, email: str, *, is_active: bool) -> None:
        """Toggle an account's `is_active` state in tests."""
        async with self._lock:
            user_id = self._user_ids_by_email[email.lower()]
            existing = self._users_by_id[user_id]
            self._users_by_id[user_id] = UserRecord(
                id=existing.id,
                email=existing.email,
                password_hash=existing.password_hash,
                display_name=existing.display_name,
                is_active=is_active,
                created_at=existing.created_at,
                updated_at=datetime.now(timezone.utc),
            )

    async def expire_all_sessions_for_user(self, user_id: uuid.UUID) -> None:
        """Backdate all sessions for `user_id` so tests can verify session expiry handling."""
        async with self._lock:
            expired_time = datetime.now(timezone.utc) - timedelta(minutes=5)
            for token_hash, existing in list(self._sessions_by_token_hash.items()):
                if existing.user_id == user_id:
                    self._sessions_by_token_hash[token_hash] = SessionRecord(
                        id=existing.id,
                        user_id=existing.user_id,
                        token_hash=existing.token_hash,
                        created_at=existing.created_at,
                        expires_at=expired_time,
                        revoked_at=existing.revoked_at,
                    )

    @property
    def stored_users(self) -> list[UserRecord]:
        """Expose stored user snapshots for white-box test assertions."""
        return list(self._users_by_id.values())

    @property
    def stored_sessions(self) -> list[SessionRecord]:
        """Expose stored session snapshots for white-box test assertions."""
        return list(self._sessions_by_token_hash.values())


def register_sync_test_session(
    client: TestClient,
    *,
    display_name: str = "Test Copilot User",
    email: str = "test.user@example.com",
    password: str = "correct horse battery staple",
) -> tuple[dict[str, Any], dict[str, str]]:
    """Register an isolated user via `/auth/register`, attach CSRF header, and return `(payload, csrf_headers)`."""
    response = client.post(
        "/auth/register",
        json={
            "display_name": display_name,
            "email": email,
            "password": password,
        },
    )
    assert response.status_code == 201, f"Test registration failed: {response.text}"
    payload = response.json()
    csrf_headers = {"X-CSRF-Token": payload["csrf_token"]}
    client.headers.update(csrf_headers)
    return payload, csrf_headers


async def register_async_test_session(
    client: httpx.AsyncClient,
    *,
    display_name: str = "Async Copilot User",
    email: str = "async.user@example.com",
    password: str = "correct horse battery staple",
) -> tuple[dict[str, Any], dict[str, str]]:
    """Register an isolated user via async `/auth/register`, attach CSRF header, and return `(payload, csrf_headers)`."""
    response = await client.post(
        "/auth/register",
        json={
            "display_name": display_name,
            "email": email,
            "password": password,
        },
    )
    assert response.status_code == 201, f"Async test registration failed: {response.text}"
    payload = response.json()
    csrf_headers = {"X-CSRF-Token": payload["csrf_token"]}
    client.headers.update(csrf_headers)
    return payload, csrf_headers


def create_authenticated_sync_client(
    *,
    settings: ApplicationSettings | None = None,
    chat_service: ChatService | None = None,
    auth_repository: InMemoryAuthRepository | None = None,
    email: str = "test.user@example.com",
    display_name: str = "Test Copilot User",
    password: str = "correct horse battery staple",
) -> TestClient:
    """Create a FastAPI `TestClient` backed by `InMemoryAuthRepository` and signed in as a real test user."""
    repo = auth_repository or InMemoryAuthRepository()
    app: FastAPI = create_application(
        settings=settings,
        chat_service=chat_service,
        auth_repository=repo,
    )
    client = TestClient(app)
    register_sync_test_session(
        client,
        display_name=display_name,
        email=email,
        password=password,
    )
    return client
