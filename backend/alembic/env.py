"""Async Alembic migration environment for Finance Copilot PostgreSQL schemas.

Reads `DATABASE_URL` from the process environment or `backend/.env` (or an explicit
`sqlalchemy.url` override provided by isolated test harnesses) and validates it through
`normalize_async_database_url` so migrations never silently run against SQLite.
"""

from __future__ import annotations

import asyncio
from logging.config import fileConfig
import os
from pathlib import Path
import sys

from alembic import context
from dotenv import load_dotenv
from sqlalchemy import pool
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import async_engine_from_config

# Ensure `backend/` is importable regardless of where `alembic` is invoked.
BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.db.base import Base  # noqa: E402
from app.db.models import (  # noqa: F401, E402  (register all ORM models)
    Conversation,
    FinancialGoal,
    FinancialProfile,
    LLMConcurrencyLease,
    Message,
    RateLimitCounter,
    User,
    UserSession,
)
from app.db.session import (  # noqa: E402
    _extract_asyncpg_ssl_and_clean_url,
    normalize_async_database_url,
)

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

# Load local `.env` without overriding explicit process environment variables (e.g., test DB URL).
load_dotenv(dotenv_path=BACKEND_ROOT / ".env", override=False)

target_metadata = Base.metadata


def _resolve_migration_database_url() -> str:
    """Resolve and validate the PostgreSQL URL used for offline or online migrations."""
    configured_option = config.get_main_option("sqlalchemy.url")
    env_database_url = os.getenv("DATABASE_URL", "")
    raw_url = configured_option or env_database_url
    return normalize_async_database_url(raw_url)


def run_migrations_offline() -> None:
    """Generate SQL scripts in offline mode using an explicit PostgreSQL URL."""
    url = _resolve_migration_database_url()
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
    )

    with context.begin_transaction():
        context.run_migrations()


def do_run_migrations(connection: Connection) -> None:
    """Execute migrations synchronously within an async connection's run_sync callback."""
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        compare_type=True,
    )

    with context.begin_transaction():
        context.run_migrations()


async def run_async_migrations() -> None:
    """Connect to PostgreSQL via SQLAlchemy AsyncEngine and apply pending migrations."""
    configured_option = config.get_main_option("sqlalchemy.url")
    raw_url = configured_option or os.getenv("DATABASE_URL", "")
    resolved_url, ssl_arg = _extract_asyncpg_ssl_and_clean_url(
        raw_url,
        configured_ssl_mode=os.getenv("DB_SSL_MODE", ""),
    )
    configuration_section = config.get_section(config.config_ini_section, {})
    configuration_section["sqlalchemy.url"] = resolved_url

    connect_args: dict[str, object] = {}
    if ssl_arg is not None:
        connect_args["ssl"] = ssl_arg

    connectable = async_engine_from_config(
        configuration_section,
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
        connect_args=connect_args,
    )

    try:
        async with connectable.connect() as connection:
            await connection.run_sync(do_run_migrations)
    finally:
        await connectable.dispose()


def run_migrations_online() -> None:
    """Invoke the async migration runner."""
    asyncio.run(run_async_migrations())


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
