"""SQLAlchemy declarative base with deterministic constraint naming conventions.

Explicit naming conventions ensure Alembic generates reproducible constraint and
index names across clean PostgreSQL installs, upgrades, and rollbacks.
"""

from __future__ import annotations

from sqlalchemy import MetaData
from sqlalchemy.orm import DeclarativeBase

# Standard naming convention shared across all SQLAlchemy models and Alembic migrations.
POSTGRES_NAMING_CONVENTION: dict[str, str] = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    """Shared declarative base class for Finance Copilot PostgreSQL ORM models."""

    metadata = MetaData(naming_convention=POSTGRES_NAMING_CONVENTION)
