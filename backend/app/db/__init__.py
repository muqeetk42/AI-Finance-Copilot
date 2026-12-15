"""PostgreSQL database foundation for Finance Copilot (Phase 6.1).

Exports declarative `Base`, SQLAlchemy ORM models (`User`, `UserSession`),
and async engine/session lifecycle helpers (`DatabaseManager`).
"""

from app.db.base import Base
from app.db.models import User, UserSession
from app.db.session import (
    DatabaseConfigurationError,
    DatabaseManager,
    DatabaseUnavailableError,
    normalize_async_database_url,
)

__all__ = [
    "Base",
    "DatabaseConfigurationError",
    "DatabaseManager",
    "DatabaseUnavailableError",
    "User",
    "UserSession",
    "normalize_async_database_url",
]
