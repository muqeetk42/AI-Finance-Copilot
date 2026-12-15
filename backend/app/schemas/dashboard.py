"""Pydantic response schemas for the deterministic Financial Dashboard (Phase 6.3).

All monetary totals and cash-flow deltas are serialized as exact fixed-point strings
(or `null` when required components are unknown) computed strictly via Python `Decimal`.
Bounded numeric percentages in `visualization` are strictly presentation-only bar ratios.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Literal
import uuid

from pydantic import BaseModel, ConfigDict

from app.schemas.conversations import ConversationSummaryResponse
from app.schemas.profile import (
    FinancialProfileResponse,
    GoalCategoryLiteral,
    GoalStatusLiteral,
)

OutgoingsStatusLiteral = Literal["complete", "partial", "missing"]
CashFlowStatusLiteral = Literal["surplus", "balanced", "deficit", "incomplete"]
GoalProgressStatusLiteral = Literal["unknown", "not_started", "in_progress", "achieved", "exceeded"]


class DashboardCashFlowVisualizationPayload(BaseModel):
    """Presentation-only percentages (0..100) scaled deterministically from Decimal values."""

    model_config = ConfigDict(extra="forbid")

    income_bar_percent: float | None = None
    outgoings_bar_percent: float | None = None
    surplus_or_deficit_bar_percent: float | None = None
    essential_share_percent: float | None = None
    other_share_percent: float | None = None
    debt_share_percent: float | None = None
    is_single_point_snapshot: Literal[True] = True


class DashboardOverviewPayload(BaseModel):
    """Exact Decimal monthly cash-flow, expense breakdown, and liquid savings snapshot."""

    model_config = ConfigDict(extra="forbid")

    monthly_income: str | None = None
    monthly_essential_expenses: str | None = None
    monthly_other_expenses: str | None = None
    monthly_debt_payments: str | None = None
    existing_liquid_savings: str | None = None

    outgoings_status: OutgoingsStatusLiteral = "missing"
    missing_outgoing_fields: list[str]
    total_monthly_outgoings: str | None = None
    known_monthly_outgoings_subtotal: str | None = None

    cash_flow_status: CashFlowStatusLiteral = "incomplete"
    missing_cash_flow_fields: list[str]
    monthly_surplus_or_deficit: str | None = None

    visualization: DashboardCashFlowVisualizationPayload


class DashboardGoalItemPayload(BaseModel):
    """Persisted financial goal enriched with deterministic remaining/progress metrics."""

    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    user_id: uuid.UUID
    name: str
    category: GoalCategoryLiteral
    target_amount: str
    currency: str
    current_saved_amount: str | None = None
    target_date: date | None = None
    status: GoalStatusLiteral
    created_at: datetime
    updated_at: datetime

    remaining_amount: str | None = None
    surplus_above_target: str | None = None
    progress_percent: float | None = None
    bar_fill_percent: float | None = None
    progress_status: GoalProgressStatusLiteral = "unknown"
    currency_matches_profile: bool | None = None


class DashboardGoalsSummaryPayload(BaseModel):
    """Aggregate goal counts and explicit currency compatibility indicators (never summed across currencies)."""

    model_config = ConfigDict(extra="forbid")

    total_count: int
    active_count: int
    completed_count: int
    currencies_present: list[str]
    has_multiple_currencies: bool
    has_currency_mismatch_with_profile: bool


class DashboardSummaryResponse(BaseModel):
    """Complete PostgreSQL-backed financial overview returned by `GET /dashboard`."""

    model_config = ConfigDict(extra="forbid")

    profile: FinancialProfileResponse
    currency: str | None = None
    minor_unit_decimals: int
    overview: DashboardOverviewPayload
    goals: list[DashboardGoalItemPayload]
    goals_summary: DashboardGoalsSummaryPayload
    recent_conversations: list[ConversationSummaryResponse]
    total_conversation_count: int
