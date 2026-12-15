"""Deterministic exact-Decimal dashboard aggregation service (Phase 6.3).

Design & Financial Integrity Guarantees:
- Zero AI/Groq inference calls and zero new database tables.
- Strict server-side `user_id` ownership isolation via `ProfileService` & `ConversationService`.
- Unknown (`NULL`) monetary fields NEVER default to zero (`0`), preventing misleading
  surpluses or understated outgoings when profile fields are incomplete.
- Essential expenses, other expenses, and debt payments remain strictly non-overlapping.
- General liquid savings are NEVER automatically allocated toward individual financial goals.
- Incompatible currencies across goals or profile are flagged explicitly and NEVER summed.
"""

from __future__ import annotations

from decimal import Decimal, ROUND_HALF_UP, localcontext
import uuid

from app.finance.models import (
    INTERNAL_DECIMAL_PRECISION,
    format_decimal_fixed,
    parse_exact_money_decimal,
    quantize_money,
)
from app.schemas.dashboard import (
    CashFlowStatusLiteral,
    DashboardCashFlowVisualizationPayload,
    DashboardGoalItemPayload,
    DashboardGoalsSummaryPayload,
    DashboardOverviewPayload,
    DashboardSummaryResponse,
    GoalProgressStatusLiteral,
    OutgoingsStatusLiteral,
)
from app.schemas.profile import (
    FinancialGoalResponse,
    FinancialProfileResponse,
    minor_unit_decimals_for_currency,
)
from app.services.conversation_service import ConversationService
from app.services.profile_service import ProfileService


def _parse_money_str(raw: str | None) -> Decimal | None:
    if raw is None:
        return None
    return parse_exact_money_decimal(raw)


def _format_money_exact(value: Decimal, *, minor_decimals: int) -> str:
    quantized = quantize_money(value, minor_unit_decimals=minor_decimals)
    return format_decimal_fixed(quantized)


def _decimal_percent_bounded(
    numerator: Decimal,
    denominator: Decimal,
    *,
    cap_at_100: bool = True,
) -> float:
    """Compute a presentation-only percentage (1 decimal place) from exact Decimals."""
    if denominator <= 0:
        return 0.0
    with localcontext() as ctx:
        ctx.prec = INTERNAL_DECIMAL_PRECISION
        raw_pct = (numerator * Decimal("100")) / denominator
    rounded = float(raw_pct.quantize(Decimal("0.1"), rounding=ROUND_HALF_UP))
    if rounded < 0.0:
        return 0.0
    if cap_at_100 and rounded > 100.0:
        return 100.0
    return rounded


def _compute_overview(profile: FinancialProfileResponse) -> DashboardOverviewPayload:
    minor_decimals = minor_unit_decimals_for_currency(profile.preferred_currency)

    income_dec = _parse_money_str(profile.monthly_income)
    essential_dec = _parse_money_str(profile.monthly_essential_expenses)
    other_dec = _parse_money_str(profile.monthly_other_expenses)
    debt_dec = _parse_money_str(profile.monthly_debt_payments)

    outgoing_parts: list[tuple[str, Decimal | None]] = [
        ("monthly_essential_expenses", essential_dec),
        ("monthly_other_expenses", other_dec),
        ("monthly_debt_payments", debt_dec),
    ]
    missing_outgoing_fields = [name for name, val in outgoing_parts if val is None]
    provided_outgoings = [val for _, val in outgoing_parts if val is not None]

    outgoings_status: OutgoingsStatusLiteral
    total_outgoings_dec: Decimal | None = None
    known_subtotal_dec: Decimal | None = None

    if not missing_outgoing_fields:
        outgoings_status = "complete"
        with localcontext() as ctx:
            ctx.prec = INTERNAL_DECIMAL_PRECISION
            total_outgoings_dec = sum(provided_outgoings, start=Decimal("0"))
        known_subtotal_dec = total_outgoings_dec
    elif provided_outgoings:
        outgoings_status = "partial"
        with localcontext() as ctx:
            ctx.prec = INTERNAL_DECIMAL_PRECISION
            known_subtotal_dec = sum(provided_outgoings, start=Decimal("0"))
    else:
        outgoings_status = "missing"

    missing_cash_flow_fields: list[str] = []
    if income_dec is None:
        missing_cash_flow_fields.append("monthly_income")
    missing_cash_flow_fields.extend(missing_outgoing_fields)

    cash_flow_status: CashFlowStatusLiteral = "incomplete"
    surplus_dec: Decimal | None = None
    if income_dec is not None and total_outgoings_dec is not None:
        with localcontext() as ctx:
            ctx.prec = INTERNAL_DECIMAL_PRECISION
            surplus_dec = income_dec - total_outgoings_dec
        if surplus_dec > 0:
            cash_flow_status = "surplus"
        elif surplus_dec < 0:
            cash_flow_status = "deficit"
        else:
            cash_flow_status = "balanced"

    # Presentation-only visualization ratios derived deterministically from Decimals.
    effective_outgoings_for_viz = (
        total_outgoings_dec if total_outgoings_dec is not None else known_subtotal_dec
    )
    scale_candidates = [
        val
        for val in (
            income_dec,
            effective_outgoings_for_viz,
            abs(surplus_dec) if surplus_dec is not None else None,
        )
        if val is not None
    ]
    viz_max = max(scale_candidates) if scale_candidates else Decimal("0")

    income_bar_percent: float | None = None
    if income_dec is not None:
        income_bar_percent = (
            _decimal_percent_bounded(income_dec, viz_max) if viz_max > 0 else 0.0
        )

    outgoings_bar_percent: float | None = None
    if effective_outgoings_for_viz is not None:
        outgoings_bar_percent = (
            _decimal_percent_bounded(effective_outgoings_for_viz, viz_max)
            if viz_max > 0
            else 0.0
        )

    surplus_bar_percent: float | None = None
    if surplus_dec is not None:
        surplus_bar_percent = (
            _decimal_percent_bounded(abs(surplus_dec), viz_max)
            if viz_max > 0
            else 0.0
        )

    essential_share_percent: float | None = None
    other_share_percent: float | None = None
    debt_share_percent: float | None = None
    if known_subtotal_dec is not None:
        if known_subtotal_dec > 0:
            if essential_dec is not None:
                essential_share_percent = _decimal_percent_bounded(essential_dec, known_subtotal_dec)
            if other_dec is not None:
                other_share_percent = _decimal_percent_bounded(other_dec, known_subtotal_dec)
            if debt_dec is not None:
                debt_share_percent = _decimal_percent_bounded(debt_dec, known_subtotal_dec)
        else:
            if essential_dec is not None:
                essential_share_percent = 0.0
            if other_dec is not None:
                other_share_percent = 0.0
            if debt_dec is not None:
                debt_share_percent = 0.0

    return DashboardOverviewPayload(
        monthly_income=profile.monthly_income,
        monthly_essential_expenses=profile.monthly_essential_expenses,
        monthly_other_expenses=profile.monthly_other_expenses,
        monthly_debt_payments=profile.monthly_debt_payments,
        existing_liquid_savings=profile.existing_liquid_savings,
        outgoings_status=outgoings_status,
        missing_outgoing_fields=missing_outgoing_fields,
        total_monthly_outgoings=(
            _format_money_exact(total_outgoings_dec, minor_decimals=minor_decimals)
            if total_outgoings_dec is not None
            else None
        ),
        known_monthly_outgoings_subtotal=(
            _format_money_exact(known_subtotal_dec, minor_decimals=minor_decimals)
            if known_subtotal_dec is not None
            else None
        ),
        cash_flow_status=cash_flow_status,
        missing_cash_flow_fields=missing_cash_flow_fields,
        monthly_surplus_or_deficit=(
            _format_money_exact(surplus_dec, minor_decimals=minor_decimals)
            if surplus_dec is not None
            else None
        ),
        visualization=DashboardCashFlowVisualizationPayload(
            income_bar_percent=income_bar_percent,
            outgoings_bar_percent=outgoings_bar_percent,
            surplus_or_deficit_bar_percent=surplus_bar_percent,
            essential_share_percent=essential_share_percent,
            other_share_percent=other_share_percent,
            debt_share_percent=debt_share_percent,
            is_single_point_snapshot=True,
        ),
    )


def _compute_goal_item(
    goal: FinancialGoalResponse,
    *,
    profile_currency: str | None,
) -> DashboardGoalItemPayload:
    goal_decimals = minor_unit_decimals_for_currency(goal.currency)
    target_dec = parse_exact_money_decimal(goal.target_amount)
    saved_dec = _parse_money_str(goal.current_saved_amount)

    remaining_amount: str | None = None
    surplus_above_target: str | None = None
    progress_percent: float | None = None
    bar_fill_percent: float | None = None
    progress_status: GoalProgressStatusLiteral = "unknown"

    if saved_dec is not None:
        with localcontext() as ctx:
            ctx.prec = INTERNAL_DECIMAL_PRECISION
            difference = target_dec - saved_dec
        if difference > 0:
            remaining_amount = _format_money_exact(difference, minor_decimals=goal_decimals)
            progress_status = "not_started" if saved_dec == 0 else "in_progress"
        elif difference == 0:
            remaining_amount = _format_money_exact(Decimal("0"), minor_decimals=goal_decimals)
            progress_status = "achieved"
        else:
            remaining_amount = _format_money_exact(Decimal("0"), minor_decimals=goal_decimals)
            surplus_above_target = _format_money_exact(
                abs(difference), minor_decimals=goal_decimals
            )
            progress_status = "exceeded"

        progress_percent = _decimal_percent_bounded(
            saved_dec, target_dec, cap_at_100=False
        )
        bar_fill_percent = min(100.0, max(0.0, progress_percent))

    currency_matches = (
        None if profile_currency is None else (goal.currency == profile_currency)
    )

    return DashboardGoalItemPayload(
        id=goal.id,
        user_id=goal.user_id,
        name=goal.name,
        category=goal.category,
        target_amount=goal.target_amount,
        currency=goal.currency,
        current_saved_amount=goal.current_saved_amount,
        target_date=goal.target_date,
        status=goal.status,
        created_at=goal.created_at,
        updated_at=goal.updated_at,
        remaining_amount=remaining_amount,
        surplus_above_target=surplus_above_target,
        progress_percent=progress_percent,
        bar_fill_percent=bar_fill_percent,
        progress_status=progress_status,
        currency_matches_profile=currency_matches,
    )


def build_dashboard_summary_from_records(
    *,
    profile: FinancialProfileResponse,
    goals: list[FinancialGoalResponse],
    recent_conversations: list,
    total_conversation_count: int,
) -> DashboardSummaryResponse:
    """Pure deterministic builder transforming validated user records into dashboard metrics."""
    overview = _compute_overview(profile)
    profile_currency = profile.preferred_currency
    goal_items = [
        _compute_goal_item(goal, profile_currency=profile_currency) for goal in goals
    ]
    currencies_present = sorted({goal.currency for goal in goals})
    has_multiple_currencies = len(currencies_present) > 1
    has_currency_mismatch = bool(
        profile_currency is not None
        and any(code != profile_currency for code in currencies_present)
    )

    return DashboardSummaryResponse(
        profile=profile,
        currency=profile_currency,
        minor_unit_decimals=minor_unit_decimals_for_currency(profile_currency),
        overview=overview,
        goals=goal_items,
        goals_summary=DashboardGoalsSummaryPayload(
            total_count=len(goal_items),
            active_count=sum(1 for g in goal_items if g.status == "active"),
            completed_count=sum(1 for g in goal_items if g.status == "completed"),
            currencies_present=currencies_present,
            has_multiple_currencies=has_multiple_currencies,
            has_currency_mismatch_with_profile=has_currency_mismatch,
        ),
        recent_conversations=list(recent_conversations),
        total_conversation_count=total_conversation_count,
    )


class DashboardService:
    """Coordinates read-only PostgreSQL dashboard aggregation per authenticated user."""

    def __init__(
        self,
        *,
        profile_service: ProfileService,
        conversation_service: ConversationService,
    ) -> None:
        self._profile_service = profile_service
        self._conversation_service = conversation_service

    async def get_dashboard_summary(self, user_id: uuid.UUID) -> DashboardSummaryResponse:
        """Assemble the signed-in user's financial overview, goals, and recent chats."""
        profile = await self._profile_service.get_profile(user_id)
        goals = await self._profile_service.list_goals(user_id)
        recent_conversations = await self._conversation_service.list_conversations(
            user_id, limit=5, offset=0
        )
        total_conversations = await self._conversation_service.count_conversations(user_id)
        return build_dashboard_summary_from_records(
            profile=profile,
            goals=goals,
            recent_conversations=recent_conversations,
            total_conversation_count=total_conversations,
        )
