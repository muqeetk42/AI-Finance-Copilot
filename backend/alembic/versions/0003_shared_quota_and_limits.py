"""Create rate_limit_counters and llm_concurrency_leases tables for shared PostgreSQL quota protection.

Revision ID: 0003_shared_quota_and_limits
Revises: 0002_profiles_and_conversations
Create Date: 2026-12-15 18:40:00+00:00
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# Revision identifiers used by Alembic (must fit Alembic's VARCHAR(32) version_num).
revision: str = "0003_shared_quota_and_limits"
down_revision: str | Sequence[str] | None = "0002_profiles_and_conversations"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add PostgreSQL-backed shared quota counters and bounded inference concurrency leases."""
    op.create_table(
        "rate_limit_counters",
        sa.Column("bucket_key", sa.String(length=192), nullable=False),
        sa.Column("scope", sa.String(length=32), nullable=False),
        sa.Column("window_start", sa.DateTime(timezone=True), nullable=False),
        sa.Column("window_expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "hit_count",
            sa.Integer(),
            server_default=sa.text("0"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "hit_count >= 0",
            name=op.f("ck_rate_limit_counters_hit_count_non_negative"),
        ),
        sa.PrimaryKeyConstraint("bucket_key", name=op.f("pk_rate_limit_counters")),
    )
    op.create_index(
        "ix_rate_limit_counters_expires_at",
        "rate_limit_counters",
        ["window_expires_at"],
        unique=False,
    )
    op.create_index(
        "ix_rate_limit_counters_scope",
        "rate_limit_counters",
        ["scope"],
        unique=False,
    )

    op.create_table(
        "llm_concurrency_leases",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_llm_concurrency_leases")),
    )
    op.create_index(
        "ix_llm_concurrency_leases_user_id",
        "llm_concurrency_leases",
        ["user_id"],
        unique=False,
    )
    op.create_index(
        "ix_llm_concurrency_leases_expires_at",
        "llm_concurrency_leases",
        ["expires_at"],
        unique=False,
    )


def downgrade() -> None:
    """Drop Phase 7 shared quota tables while preserving all user, profile, and conversation data."""
    op.drop_index("ix_llm_concurrency_leases_expires_at", table_name="llm_concurrency_leases")
    op.drop_index("ix_llm_concurrency_leases_user_id", table_name="llm_concurrency_leases")
    op.drop_table("llm_concurrency_leases")

    op.drop_index("ix_rate_limit_counters_scope", table_name="rate_limit_counters")
    op.drop_index("ix_rate_limit_counters_expires_at", table_name="rate_limit_counters")
    op.drop_table("rate_limit_counters")
