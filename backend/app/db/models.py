"""SQLAlchemy ORM models for Finance Copilot PostgreSQL schemas.

Phase 6.1 introduced `users` and `user_sessions`.
Phase 6.2 extends the schema (via migration 0002) with:
- `financial_profiles`: optional, user-owned financial baseline using exact PostgreSQL NUMERIC(18, 3).
- `financial_goals`: user-owned savings/financial goals separated from profile cash-flow fields.
- `conversations`: user-owned conversation threads.
- `messages`: ordered persisted user/assistant turns with structured JSONB response metadata.
"""

from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Any
import uuid

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base


def utc_now() -> datetime:
    """Return a timezone-aware UTC timestamp for database defaults and updates."""
    return datetime.now(timezone.utc)


class User(Base):
    """Registered Finance Copilot user account stored in PostgreSQL."""

    __tablename__ = "users"

    # Globally unique UUID primary key prevents sequential enumeration of user accounts.
    id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    # Canonical normalized lowercase email address enforced unique at the PostgreSQL layer.
    email: Mapped[str] = mapped_column(
        String(320),
        nullable=False,
        unique=True,
        index=True,
    )
    # Argon2id password hash produced by `argon2-cffi`; never returned in API schemas.
    password_hash: Mapped[str] = mapped_column(
        String(512),
        nullable=False,
    )
    display_name: Mapped[str] = mapped_column(
        String(100),
        nullable=False,
    )
    # Supports server-side account deactivation without deleting audit/session relationships.
    is_active: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        server_default=text("true"),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utc_now,
        server_default=func.now(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utc_now,
        onupdate=utc_now,
        server_default=func.now(),
    )

    sessions: Mapped[list["UserSession"]] = relationship(
        back_populates="user",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    financial_profile: Mapped["FinancialProfile | None"] = relationship(
        back_populates="user",
        uselist=False,
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    financial_goals: Mapped[list["FinancialGoal"]] = relationship(
        back_populates="user",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    conversations: Mapped[list["Conversation"]] = relationship(
        back_populates="user",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )


class UserSession(Base):
    """Server-side opaque authentication session storing ONLY a SHA-256 token digest."""

    __tablename__ = "user_sessions"

    id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    # 64-char hex SHA-256 hash of the raw opaque HttpOnly cookie token (never store raw tokens).
    token_hash: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        unique=True,
        index=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utc_now,
        server_default=func.now(),
    )
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        index=True,
    )
    # Populated on explicit logout or administrative invalidation; null means unrevoked.
    revoked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    user: Mapped[User] = relationship(back_populates="sessions")


class FinancialProfile(Base):
    """Optional, single-per-user financial baseline stored with exact Decimal precision.

    Expense categories are kept mutually exclusive to prevent double-counting:
    - `monthly_essential_expenses`: core living expenses EXCLUDING debt repayments.
    - `monthly_other_expenses`: discretionary/other recurring expenses EXCLUDING debt repayments.
    - `monthly_debt_payments`: recurring debt servicing tracked separately.
    Any omitted monetary field remains SQL NULL (unknown) rather than defaulting to zero.
    """

    __tablename__ = "financial_profiles"
    __table_args__ = (
        CheckConstraint(
            "monthly_income IS NULL OR monthly_income >= 0",
            name="monthly_income_non_negative",
        ),
        CheckConstraint(
            "monthly_essential_expenses IS NULL OR monthly_essential_expenses >= 0",
            name="monthly_essential_expenses_non_negative",
        ),
        CheckConstraint(
            "monthly_other_expenses IS NULL OR monthly_other_expenses >= 0",
            name="monthly_other_expenses_non_negative",
        ),
        CheckConstraint(
            "monthly_debt_payments IS NULL OR monthly_debt_payments >= 0",
            name="monthly_debt_payments_non_negative",
        ),
        CheckConstraint(
            "existing_liquid_savings IS NULL OR existing_liquid_savings >= 0",
            name="existing_liquid_savings_non_negative",
        ),
        CheckConstraint(
            "risk_preference IS NULL OR risk_preference IN ('conservative', 'moderate', 'growth')",
            name="valid_risk_preference",
        ),
        CheckConstraint(
            "onboarding_status IN ('not_started', 'completed', 'skipped')",
            name="valid_onboarding_status",
        ),
    )

    # Enforces strictly one financial profile row per registered user account.
    user_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        primary_key=True,
    )
    preferred_currency: Mapped[str | None] = mapped_column(String(3), nullable=True)
    # Explicitly user-provided country or tax jurisdiction (never inferred from currency symbols).
    country_or_jurisdiction: Mapped[str | None] = mapped_column(String(64), nullable=True)
    monthly_income: Mapped[Decimal | None] = mapped_column(Numeric(18, 3), nullable=True)
    monthly_essential_expenses: Mapped[Decimal | None] = mapped_column(Numeric(18, 3), nullable=True)
    monthly_other_expenses: Mapped[Decimal | None] = mapped_column(Numeric(18, 3), nullable=True)
    monthly_debt_payments: Mapped[Decimal | None] = mapped_column(Numeric(18, 3), nullable=True)
    existing_liquid_savings: Mapped[Decimal | None] = mapped_column(Numeric(18, 3), nullable=True)
    risk_preference: Mapped[str | None] = mapped_column(String(32), nullable=True)
    # Explicit opt-in consent required before saved profile/goal context may inform AI turns.
    personalization_enabled: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=text("false"),
    )
    personalization_consent_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    onboarding_status: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default="not_started",
        server_default=text("'not_started'"),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utc_now,
        server_default=func.now(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utc_now,
        onupdate=utc_now,
        server_default=func.now(),
    )

    user: Mapped[User] = relationship(back_populates="financial_profile")


class FinancialGoal(Base):
    """User-owned financial savings or payoff goal persisted in PostgreSQL."""

    __tablename__ = "financial_goals"
    __table_args__ = (
        CheckConstraint("target_amount > 0", name="target_amount_positive"),
        CheckConstraint(
            "current_saved_amount IS NULL OR current_saved_amount >= 0",
            name="current_saved_amount_non_negative",
        ),
        CheckConstraint(
            "category IN ('emergency_fund', 'education', 'home_purchase', 'retirement', "
            "'debt_payoff', 'travel', 'major_purchase', 'other')",
            name="valid_goal_category",
        ),
        CheckConstraint(
            "status IN ('active', 'paused', 'completed', 'archived')",
            name="valid_goal_status",
        ),
        Index("ix_financial_goals_user_updated", "user_id", "updated_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    category: Mapped[str] = mapped_column(String(40), nullable=False)
    target_amount: Mapped[Decimal] = mapped_column(Numeric(18, 3), nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    # Remains SQL NULL when unknown rather than coercing missing progress to zero.
    current_saved_amount: Mapped[Decimal | None] = mapped_column(Numeric(18, 3), nullable=True)
    target_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    status: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default="active",
        server_default=text("'active'"),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utc_now,
        server_default=func.now(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utc_now,
        onupdate=utc_now,
        server_default=func.now(),
    )

    user: Mapped[User] = relationship(back_populates="financial_goals")


class Conversation(Base):
    """Persistent user-owned chat thread."""

    __tablename__ = "conversations"
    __table_args__ = (
        Index("ix_conversations_user_updated", "user_id", "updated_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    title: Mapped[str] = mapped_column(
        String(160),
        nullable=False,
        default="New conversation",
        server_default=text("'New conversation'"),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utc_now,
        server_default=func.now(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utc_now,
        onupdate=utc_now,
        server_default=func.now(),
    )

    user: Mapped[User] = relationship(back_populates="conversations")
    messages: Mapped[list["Message"]] = relationship(
        back_populates="conversation",
        order_by="Message.sequence_number",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )


class Message(Base):
    """Ordered persisted chat turn inside a user-owned conversation.

    Structured assistant artifacts (deterministic calculation cards, currency provenance,
    validated citations, notices, and personalization disclosures) are persisted inside
    `metadata_json` so full UI cards restore deterministically across reloads/restarts.
    """

    __tablename__ = "messages"
    __table_args__ = (
        CheckConstraint("sequence_number >= 1", name="sequence_number_positive"),
        CheckConstraint("role IN ('user', 'assistant')", name="valid_message_role"),
        CheckConstraint(
            "status IN ('completed', 'failed', 'truncated', 'cancelled', "
            "'clarification_required', 'unsupported_request', 'insufficient_evidence', "
            "'partial_fallback')",
            name="valid_message_status",
        ),
        UniqueConstraint(
            "conversation_id",
            "sequence_number",
            name="uq_messages_conversation_sequence",
        ),
        # Partial unique index enforces request idempotency without blocking NULL client_request_ids.
        Index(
            "uq_messages_conv_role_client_req",
            "conversation_id",
            "role",
            "client_request_id",
            unique=True,
            postgresql_where=text("client_request_id IS NOT NULL"),
        ),
        Index("ix_messages_conversation_created", "conversation_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    conversation_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("conversations.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    sequence_number: Mapped[int] = mapped_column(Integer, nullable=False)
    role: Mapped[str] = mapped_column(String(16), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(
        String(40),
        nullable=False,
        default="completed",
        server_default=text("'completed'"),
    )
    # Optional client-generated idempotency identifier preventing duplicate exchange writes.
    client_request_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    metadata_json: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utc_now,
        server_default=func.now(),
    )

    conversation: Mapped[Conversation] = relationship(back_populates="messages")


class RateLimitCounter(Base):
    """Atomic PostgreSQL-backed fixed-window counter for shared LLM quotas and auth rate limits (Phase 7).

    Replaces single-process memory ceilings when PostgreSQL is configured so quotas and login/
    registration limits persist across server restarts and coordinate atomically across workers.
    Auth keys are hashed with SHA-256 before storage so raw emails and client IPs are not stored.
    """

    __tablename__ = "rate_limit_counters"
    __table_args__ = (
        CheckConstraint("hit_count >= 0", name="hit_count_non_negative"),
        Index("ix_rate_limit_counters_expires_at", "window_expires_at"),
        Index("ix_rate_limit_counters_scope", "scope"),
    )

    bucket_key: Mapped[str] = mapped_column(String(192), primary_key=True)
    scope: Mapped[str] = mapped_column(String(32), nullable=False)
    window_start: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    window_expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    hit_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default=text("0"),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utc_now,
        onupdate=utc_now,
        server_default=func.now(),
    )


class LLMConcurrencyLease(Base):
    """Short-lived PostgreSQL lease bounding simultaneous upstream AI inference dispatches (Phase 7).

    Acquired in a short committed transaction immediately before dispatching an LLM call and
    deleted in `finally`. The short `expires_at` TTL guarantees crashed workers never leak slots.
    """

    __tablename__ = "llm_concurrency_leases"
    __table_args__ = (
        Index("ix_llm_concurrency_leases_user_id", "user_id"),
        Index("ix_llm_concurrency_leases_expires_at", "expires_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utc_now,
        server_default=func.now(),
    )
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
    )
