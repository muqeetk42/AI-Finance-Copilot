"""Create financial_profiles, financial_goals, conversations, and messages tables.

Revision ID: 0002_profiles_and_conversations
Revises: 0001_initial_users_and_sessions
Create Date: 2026-12-15 08:00:00+00:00
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# Revision identifiers used by Alembic (must fit Alembic's VARCHAR(32) version_num).
revision: str = "0002_profiles_and_conversations"
down_revision: str | Sequence[str] | None = "0001_initial_users_and_sessions"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Extend Phase 6.1 schema with user-owned profiles, goals, conversations, and messages."""
    op.create_table(
        "financial_profiles",
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("preferred_currency", sa.String(length=3), nullable=True),
        sa.Column("country_or_jurisdiction", sa.String(length=64), nullable=True),
        sa.Column("monthly_income", sa.Numeric(precision=18, scale=3), nullable=True),
        sa.Column(
            "monthly_essential_expenses",
            sa.Numeric(precision=18, scale=3),
            nullable=True,
        ),
        sa.Column(
            "monthly_other_expenses",
            sa.Numeric(precision=18, scale=3),
            nullable=True,
        ),
        sa.Column(
            "monthly_debt_payments",
            sa.Numeric(precision=18, scale=3),
            nullable=True,
        ),
        sa.Column(
            "existing_liquid_savings",
            sa.Numeric(precision=18, scale=3),
            nullable=True,
        ),
        sa.Column("risk_preference", sa.String(length=32), nullable=True),
        sa.Column(
            "personalization_enabled",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
        sa.Column(
            "personalization_consent_at",
            sa.DateTime(timezone=True),
            nullable=True,
        ),
        sa.Column(
            "onboarding_status",
            sa.String(length=20),
            server_default=sa.text("'not_started'"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "monthly_income IS NULL OR monthly_income >= 0",
            name=op.f("ck_financial_profiles_monthly_income_non_negative"),
        ),
        sa.CheckConstraint(
            "monthly_essential_expenses IS NULL OR monthly_essential_expenses >= 0",
            name=op.f("ck_financial_profiles_monthly_essential_expenses_non_negative"),
        ),
        sa.CheckConstraint(
            "monthly_other_expenses IS NULL OR monthly_other_expenses >= 0",
            name=op.f("ck_financial_profiles_monthly_other_expenses_non_negative"),
        ),
        sa.CheckConstraint(
            "monthly_debt_payments IS NULL OR monthly_debt_payments >= 0",
            name=op.f("ck_financial_profiles_monthly_debt_payments_non_negative"),
        ),
        sa.CheckConstraint(
            "existing_liquid_savings IS NULL OR existing_liquid_savings >= 0",
            name=op.f("ck_financial_profiles_existing_liquid_savings_non_negative"),
        ),
        sa.CheckConstraint(
            "risk_preference IS NULL OR risk_preference IN ('conservative', 'moderate', 'growth')",
            name=op.f("ck_financial_profiles_valid_risk_preference"),
        ),
        sa.CheckConstraint(
            "onboarding_status IN ('not_started', 'completed', 'skipped')",
            name=op.f("ck_financial_profiles_valid_onboarding_status"),
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_financial_profiles_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("user_id", name=op.f("pk_financial_profiles")),
    )

    op.create_table(
        "financial_goals",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("category", sa.String(length=40), nullable=False),
        sa.Column("target_amount", sa.Numeric(precision=18, scale=3), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column(
            "current_saved_amount",
            sa.Numeric(precision=18, scale=3),
            nullable=True,
        ),
        sa.Column("target_date", sa.Date(), nullable=True),
        sa.Column(
            "status",
            sa.String(length=20),
            server_default=sa.text("'active'"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "target_amount > 0",
            name=op.f("ck_financial_goals_target_amount_positive"),
        ),
        sa.CheckConstraint(
            "current_saved_amount IS NULL OR current_saved_amount >= 0",
            name=op.f("ck_financial_goals_current_saved_amount_non_negative"),
        ),
        sa.CheckConstraint(
            "category IN ('emergency_fund', 'education', 'home_purchase', 'retirement', "
            "'debt_payoff', 'travel', 'major_purchase', 'other')",
            name=op.f("ck_financial_goals_valid_goal_category"),
        ),
        sa.CheckConstraint(
            "status IN ('active', 'paused', 'completed', 'archived')",
            name=op.f("ck_financial_goals_valid_goal_status"),
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_financial_goals_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_financial_goals")),
    )
    op.create_index(
        op.f("ix_financial_goals_user_id"),
        "financial_goals",
        ["user_id"],
        unique=False,
    )
    op.create_index(
        "ix_financial_goals_user_updated",
        "financial_goals",
        ["user_id", "updated_at"],
        unique=False,
    )

    op.create_table(
        "conversations",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column(
            "title",
            sa.String(length=160),
            server_default=sa.text("'New conversation'"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_conversations_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_conversations")),
    )
    op.create_index(
        op.f("ix_conversations_user_id"),
        "conversations",
        ["user_id"],
        unique=False,
    )
    op.create_index(
        "ix_conversations_user_updated",
        "conversations",
        ["user_id", "updated_at"],
        unique=False,
    )

    op.create_table(
        "messages",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("conversation_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("sequence_number", sa.Integer(), nullable=False),
        sa.Column("role", sa.String(length=16), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column(
            "status",
            sa.String(length=40),
            server_default=sa.text("'completed'"),
            nullable=False,
        ),
        sa.Column("client_request_id", sa.String(length=64), nullable=True),
        sa.Column("metadata_json", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "sequence_number >= 1",
            name=op.f("ck_messages_sequence_number_positive"),
        ),
        sa.CheckConstraint(
            "role IN ('user', 'assistant')",
            name=op.f("ck_messages_valid_message_role"),
        ),
        sa.CheckConstraint(
            "status IN ('completed', 'failed', 'truncated', 'cancelled', "
            "'clarification_required', 'unsupported_request', 'insufficient_evidence', "
            "'partial_fallback')",
            name=op.f("ck_messages_valid_message_status"),
        ),
        sa.ForeignKeyConstraint(
            ["conversation_id"],
            ["conversations.id"],
            name=op.f("fk_messages_conversation_id_conversations"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_messages")),
        sa.UniqueConstraint(
            "conversation_id",
            "sequence_number",
            name="uq_messages_conversation_sequence",
        ),
    )
    op.create_index(
        op.f("ix_messages_conversation_id"),
        "messages",
        ["conversation_id"],
        unique=False,
    )
    op.create_index(
        "ix_messages_conversation_created",
        "messages",
        ["conversation_id", "created_at"],
        unique=False,
    )
    op.create_index(
        "uq_messages_conv_role_client_req",
        "messages",
        ["conversation_id", "role", "client_request_id"],
        unique=True,
        postgresql_where=sa.text("client_request_id IS NOT NULL"),
    )


def downgrade() -> None:
    """Drop Phase 6.2 tables cleanly while leaving Phase 6.1 `users` and `user_sessions` intact."""
    op.drop_index(
        "uq_messages_conv_role_client_req",
        table_name="messages",
        postgresql_where=sa.text("client_request_id IS NOT NULL"),
    )
    op.drop_index("ix_messages_conversation_created", table_name="messages")
    op.drop_index(op.f("ix_messages_conversation_id"), table_name="messages")
    op.drop_table("messages")

    op.drop_index("ix_conversations_user_updated", table_name="conversations")
    op.drop_index(op.f("ix_conversations_user_id"), table_name="conversations")
    op.drop_table("conversations")

    op.drop_index("ix_financial_goals_user_updated", table_name="financial_goals")
    op.drop_index(op.f("ix_financial_goals_user_id"), table_name="financial_goals")
    op.drop_table("financial_goals")

    op.drop_table("financial_profiles")
