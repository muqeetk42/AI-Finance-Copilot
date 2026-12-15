"""Real PostgreSQL database & Alembic migration integration tests (Phase 6.1).

IMPORTANT SAFETY GUARD:
- Skipped automatically unless `TEST_DATABASE_URL` is explicitly configured (loaded from
  process environment or `backend/.env`).
- Refuses to execute destructive schema drops unless the target database name includes
  `test` (or `ALLOW_DESTRUCTIVE_TEST_DB=true` is explicitly set).
- NEVER executes destructive operations against the application database `finance_copilot`.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
from urllib.parse import urlsplit
import uuid

from alembic import command as alembic_command
from alembic.config import Config as AlembicConfig
from dotenv import load_dotenv
import httpx
import pytest
from sqlalchemy import inspect, select, text
from sqlalchemy.exc import IntegrityError

from app.auth.passwords import hash_password, verify_password
from app.auth.repository import DuplicateEmailError, PostgresAuthRepository
from app.auth.tokens import hash_session_token
from app.core.config import ApplicationSettings
from app.db.models import User, UserSession
from app.db.session import DatabaseManager, normalize_async_database_url
from app.llm.mock_provider import MockLLMProvider
from app.main import create_application
from app.services.chat_service import ChatService

BACKEND_DIR = Path(__file__).resolve().parents[1]
load_dotenv(dotenv_path=BACKEND_DIR / ".env", override=False)

RAW_TEST_DATABASE_URL = os.getenv("TEST_DATABASE_URL", "").strip()
ALLOW_DESTRUCTIVE_TEST_DB = (
    os.getenv("ALLOW_DESTRUCTIVE_TEST_DB", "").strip().lower() == "true"
)

pytestmark = pytest.mark.skipif(
    not RAW_TEST_DATABASE_URL,
    reason="Requires an isolated PostgreSQL TEST_DATABASE_URL environment variable.",
)


def _validated_isolated_test_db_url() -> str:
    normalized = normalize_async_database_url(RAW_TEST_DATABASE_URL)
    db_name = urlsplit(normalized).path.lstrip("/").lower()
    if "test" not in db_name and not ALLOW_DESTRUCTIVE_TEST_DB:
        pytest.fail(
            f"Refusing destructive PostgreSQL integration test against non-test DB '{db_name}'. "
            "Use a database name containing 'test' or set ALLOW_DESTRUCTIVE_TEST_DB=true."
        )
    return normalized


def _alembic_config_for_url(database_url: str) -> AlembicConfig:
    cfg = AlembicConfig(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    cfg.set_main_option("sqlalchemy.url", database_url)
    return cfg


def _build_postgres_test_settings(db_url: str) -> ApplicationSettings:
    settings = ApplicationSettings()
    settings.environment_name = "test"
    settings.database_url = db_url
    settings.llm_provider = "mock"
    settings.enable_financial_tools = False
    settings.enable_intelligent_routing = False
    settings.enable_knowledge_retrieval = False
    settings.auth_allow_insecure_http_cookies = True
    settings.auth_login_rate_limit_max_attempts = 20
    return settings


def _reset_and_migrate_sync(database_url: str, *, cycles: int = 1) -> None:
    """Run Alembic downgrade+upgrade synchronously in a worker thread outside AnyIO's loop."""
    cfg = _alembic_config_for_url(database_url)
    for _ in range(cycles):
        alembic_command.downgrade(cfg, "base")
        alembic_command.upgrade(cfg, "head")


@pytest.mark.anyio
async def test_postgres_migrations_constraints_rollback_and_cascade() -> None:
    db_url = _validated_isolated_test_db_url()

    # Verify clean migration lifecycle & reproducibility (downgrade base -> upgrade head twice).
    await asyncio.to_thread(_reset_and_migrate_sync, db_url, cycles=2)

    settings = _build_postgres_test_settings(db_url)
    db_manager = DatabaseManager(settings)
    repo = PostgresAuthRepository(db_manager)

    try:
        assert await db_manager.check_connection() is True

        # Inspect actual PostgreSQL tables.
        async with db_manager.session_scope() as session:
            conn = await session.connection()
            table_names = await conn.run_sync(
                lambda sync_conn: inspect(sync_conn).get_table_names()
            )
            assert {"users", "user_sessions"}.issubset(set(table_names))

        # Unique email enforcement in real PostgreSQL.
        pw_hash = hash_password("postgres integration passphrase")
        created_user = await repo.create_user(
            email="pg.alice@example.com",
            password_hash=pw_hash,
            display_name="PG Alice",
        )
        with pytest.raises(DuplicateEmailError):
            await repo.create_user(
                email="pg.alice@example.com",
                password_hash=pw_hash,
                display_name="PG Alice Duplicate",
            )

        # Foreign key integrity rejects orphan session user_id.
        with pytest.raises(IntegrityError):
            async with db_manager.session_scope() as session:
                session.add(
                    UserSession(
                        id=uuid.uuid4(),
                        user_id=uuid.uuid4(),
                        token_hash=hash_session_token("orphan-token"),
                        expires_at=datetime.now(timezone.utc) + timedelta(hours=1),
                    )
                )
                await session.flush()

        # Transaction rollback leaves DB unchanged after intentional exception.
        with pytest.raises(RuntimeError, match="force_rollback"):
            async with db_manager.session_scope() as session:
                session.add(
                    User(
                        id=uuid.uuid4(),
                        email="pg.rolledback@example.com",
                        password_hash=pw_hash,
                        display_name="Rolled Back User",
                    )
                )
                await session.flush()
                raise RuntimeError("force_rollback")
        assert await repo.get_user_by_email("pg.rolledback@example.com") is None

        # ON DELETE CASCADE removes child sessions cleanly when user is deleted.
        token_digest = hash_session_token("valid-pg-token")
        await repo.create_session(
            user_id=created_user.id,
            token_hash=token_digest,
            expires_at=datetime.now(timezone.utc) + timedelta(hours=1),
        )
        async with db_manager.session_scope() as session:
            await session.execute(
                text("DELETE FROM users WHERE id = :uid"),
                {"uid": created_user.id},
            )
        async with db_manager.session_scope() as session:
            remaining = (
                await session.execute(
                    select(UserSession).where(UserSession.token_hash == token_digest)
                )
            ).scalar_one_or_none()
            assert remaining is None
    finally:
        await db_manager.dispose()


@pytest.mark.anyio
async def test_postgres_auth_lifecycle_expiration_revocation_and_account_isolation() -> None:
    """Exercise full FastAPI auth lifecycle against real PostgreSQL with zero mock repos."""
    db_url = _validated_isolated_test_db_url()
    await asyncio.to_thread(_reset_and_migrate_sync, db_url, cycles=1)

    settings = _build_postgres_test_settings(db_url)
    chat_service = ChatService(settings=settings, llm_provider=MockLLMProvider())
    app = create_application(settings=settings, chat_service=chat_service)

    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://localhost:8000",
        ) as client_a, httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://localhost:8000",
        ) as client_b:
            # 1. Unauthenticated /chat fails closed cleanly against real Postgres wiring.
            unauth = await client_a.post(
                "/chat", json={"message": "What is compound interest?"}
            )
            assert unauth.status_code == 401

            # 2. Register two independent fictional accounts persisted in PostgreSQL.
            pass_a = "alice real postgres passphrase"
            pass_b = "bob real postgres passphrase"

            reg_a = await client_a.post(
                "/auth/register",
                headers={"Origin": "http://localhost:3000"},
                json={
                    "display_name": "Alice PG",
                    "email": "pg.user.a@example.com",
                    "password": pass_a,
                },
            )
            assert reg_a.status_code == 201
            csrf_a = reg_a.json()["csrf_token"]
            cookie_a = client_a.cookies.get(settings.auth_cookie_name)
            assert cookie_a is not None

            reg_b = await client_b.post(
                "/auth/register",
                headers={"Origin": "http://localhost:3000"},
                json={
                    "display_name": "Bob PG",
                    "email": "pg.user.b@example.com",
                    "password": pass_b,
                },
            )
            assert reg_b.status_code == 201
            csrf_b = reg_b.json()["csrf_token"]

            # Verify hashed password & SHA-256 session digest in PostgreSQL directly.
            async with app.state.database_manager.session_scope() as db_session:
                user_a_row = (
                    await db_session.execute(
                        select(User).where(User.email == "pg.user.a@example.com")
                    )
                ).scalar_one()
                assert user_a_row.password_hash.startswith("$argon2id$")
                assert verify_password(user_a_row.password_hash, pass_a) is True

                sess_a_row = (
                    await db_session.execute(
                        select(UserSession).where(UserSession.user_id == user_a_row.id)
                    )
                ).scalar_one()
                assert sess_a_row.token_hash == hash_session_token(cookie_a)
                assert sess_a_row.token_hash != cookie_a
                assert sess_a_row.revoked_at is None

            # 3. Verify /auth/me + authenticated /chat (0 Groq calls) for both users.
            me_a = await client_a.get("/auth/me")
            assert me_a.status_code == 200
            assert me_a.json()["user"]["email"] == "pg.user.a@example.com"

            chat_a = await client_a.post(
                "/chat",
                headers={"Origin": "http://localhost:3000", "X-CSRF-Token": csrf_a},
                json={"message": "What is diversification?"},
            )
            assert chat_a.status_code == 200
            assert chat_a.json()["is_mock"] is True

            me_b = await client_b.get("/auth/me")
            assert me_b.status_code == 200
            assert me_b.json()["user"]["email"] == "pg.user.b@example.com"

            # 4. Simulate session expiration in PostgreSQL -> verify 401 on /auth/me & /chat.
            expired_at = datetime.now(timezone.utc) - timedelta(minutes=10)
            async with app.state.database_manager.session_scope() as db_session:
                await db_session.execute(
                    text(
                        "UPDATE user_sessions SET expires_at = :exp WHERE token_hash = :thash"
                    ),
                    {"exp": expired_at, "thash": hash_session_token(cookie_a)},
                )
            assert (await client_a.get("/auth/me")).status_code == 401
            assert (
                await client_a.post(
                    "/chat",
                    headers={"Origin": "http://localhost:3000", "X-CSRF-Token": csrf_a},
                    json={"message": "Still allowed?"},
                )
            ).status_code == 401

            # 5. Re-login Account A (wrong password rejected -> valid login succeeds) & revoke via logout.
            bad_login = await client_a.post(
                "/auth/login",
                headers={"Origin": "http://localhost:3000"},
                json={"email": "pg.user.a@example.com", "password": "wrong passphrase"},
            )
            assert bad_login.status_code == 401

            good_login = await client_a.post(
                "/auth/login",
                headers={"Origin": "http://localhost:3000"},
                json={"email": "pg.user.a@example.com", "password": pass_a},
            )
            assert good_login.status_code == 200
            csrf_a2 = good_login.json()["csrf_token"]
            cookie_a2 = client_a.cookies.get(settings.auth_cookie_name)
            assert cookie_a2 is not None and cookie_a2 != cookie_a

            logout_a = await client_a.post(
                "/auth/logout",
                headers={"Origin": "http://localhost:3000", "X-CSRF-Token": csrf_a2},
            )
            assert logout_a.status_code == 200
            assert (await client_a.get("/auth/me")).status_code == 401

            # Verify revoked_at populated in PostgreSQL and Account A's invalidated cookie fails closed.
            async with app.state.database_manager.session_scope() as db_session:
                revoked_row = (
                    await db_session.execute(
                        select(UserSession).where(
                            UserSession.token_hash == hash_session_token(cookie_a2)
                        )
                    )
                ).scalar_one()
                assert revoked_row.revoked_at is not None

            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url="http://localhost:8000",
                cookies={settings.auth_cookie_name: cookie_a2},
            ) as hijacked:
                assert (await hijacked.get("/auth/me")).status_code == 401

            # 6. Account B remains completely unaffected and isolated on its own DB session.
            chat_b = await client_b.post(
                "/chat",
                headers={"Origin": "http://localhost:3000", "X-CSRF-Token": csrf_b},
                json={"message": "Account B isolated check"},
            )
            assert chat_b.status_code == 200
            assert (await client_b.get("/auth/me")).json()["user"]["id"] == reg_b.json()["user"]["id"]
    finally:
        await app.state.database_manager.dispose()
