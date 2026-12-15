"""PostgreSQL-backed services for user financial profiles and financial goals (Phase 6.2).

Strict security and precision rules:
- Every query filters explicitly by the server-verified `user_id`.
- Unconfigured/unreachable PostgreSQL fails closed via `DatabaseUnavailableError`.
- Monetary amounts remain exact SQL NUMERIC / Python Decimal values; unknown remains NULL.
- Cross-account goal lookups raise `ResourceNotFoundError` (HTTP 404) without revealing ownership.
"""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
import uuid

from sqlalchemy import select

from app.db.models import FinancialGoal, FinancialProfile
from app.db.session import DatabaseManager
from app.schemas.profile import (
    FINANCIAL_DATA_COLLECTION_DISCLOSURE,
    FinancialGoalCreateRequest,
    FinancialGoalResponse,
    FinancialGoalUpdateRequest,
    FinancialProfileResponse,
    FinancialProfileUpdateRequest,
    PROFILE_MONETARY_FIELD_NAMES,
    format_persisted_money,
    validate_money_against_currency,
)
from app.services.personalization import (
    PersonalizationGoalSnapshot,
    PersonalizationProfileSnapshot,
)


class ResourceNotFoundError(LookupError):
    """Raised when an owned resource UUID does not exist or belongs to another user."""


class ProfileService:
    """Manages per-user financial profiles and goals in PostgreSQL."""

    def __init__(self, database_manager: DatabaseManager) -> None:
        self._db = database_manager

    @staticmethod
    def _to_profile_response(
        user_id: uuid.UUID,
        record: FinancialProfile | None,
    ) -> FinancialProfileResponse:
        if record is None:
            return FinancialProfileResponse(
                user_id=user_id,
                personalization_enabled=False,
                onboarding_status="not_started",
                has_profile_data=False,
                data_use_disclosure=FINANCIAL_DATA_COLLECTION_DISCLOSURE,
            )

        currency = record.preferred_currency
        has_data = any(
            getattr(record, field_name) is not None
            for field_name in (
                "preferred_currency",
                "country_or_jurisdiction",
                "risk_preference",
                *PROFILE_MONETARY_FIELD_NAMES,
            )
        )
        return FinancialProfileResponse(
            user_id=record.user_id,
            preferred_currency=currency,
            country_or_jurisdiction=record.country_or_jurisdiction,
            monthly_income=format_persisted_money(record.monthly_income, currency_code=currency),
            monthly_essential_expenses=format_persisted_money(
                record.monthly_essential_expenses, currency_code=currency
            ),
            monthly_other_expenses=format_persisted_money(
                record.monthly_other_expenses, currency_code=currency
            ),
            monthly_debt_payments=format_persisted_money(
                record.monthly_debt_payments, currency_code=currency
            ),
            existing_liquid_savings=format_persisted_money(
                record.existing_liquid_savings, currency_code=currency
            ),
            risk_preference=record.risk_preference,  # type: ignore[arg-type]
            personalization_enabled=record.personalization_enabled,
            personalization_consent_at=record.personalization_consent_at,
            onboarding_status=record.onboarding_status,  # type: ignore[arg-type]
            has_profile_data=has_data,
            data_use_disclosure=FINANCIAL_DATA_COLLECTION_DISCLOSURE,
            created_at=record.created_at,
            updated_at=record.updated_at,
        )

    @staticmethod
    def _to_goal_response(goal: FinancialGoal) -> FinancialGoalResponse:
        target_str = format_persisted_money(goal.target_amount, currency_code=goal.currency)
        assert target_str is not None
        return FinancialGoalResponse(
            id=goal.id,
            user_id=goal.user_id,
            name=goal.name,
            category=goal.category,  # type: ignore[arg-type]
            target_amount=target_str,
            currency=goal.currency,
            current_saved_amount=format_persisted_money(
                goal.current_saved_amount, currency_code=goal.currency
            ),
            target_date=goal.target_date,
            status=goal.status,  # type: ignore[arg-type]
            created_at=goal.created_at,
            updated_at=goal.updated_at,
        )

    async def get_profile(self, user_id: uuid.UUID) -> FinancialProfileResponse:
        """Load the authenticated user's profile without fabricating defaults when absent."""
        async with self._db.session_scope() as session:
            result = await session.execute(
                select(FinancialProfile).where(FinancialProfile.user_id == user_id)
            )
            record = result.scalar_one_or_none()
            return self._to_profile_response(user_id, record)

    async def get_profile_snapshot_for_ai(
        self,
        user_id: uuid.UUID,
    ) -> PersonalizationProfileSnapshot | None:
        """Load a non-PII profile + active goals snapshot ONLY when personalization is enabled."""
        if not self._db.is_configured:
            return None

        async with self._db.session_scope() as session:
            profile_result = await session.execute(
                select(FinancialProfile).where(FinancialProfile.user_id == user_id)
            )
            profile = profile_result.scalar_one_or_none()
            if profile is None or not profile.personalization_enabled:
                return None

            goals_result = await session.execute(
                select(FinancialGoal)
                .where(
                    FinancialGoal.user_id == user_id,
                    FinancialGoal.status == "active",
                )
                .order_by(FinancialGoal.updated_at.desc())
                .limit(10)
            )
            active_goals = tuple(
                PersonalizationGoalSnapshot(
                    id=str(goal.id),
                    name=goal.name,
                    category=goal.category,
                    target_amount=goal.target_amount,
                    currency=goal.currency,
                    current_saved_amount=goal.current_saved_amount,
                    target_date=goal.target_date,
                    status=goal.status,
                )
                for goal in goals_result.scalars().all()
            )
            return PersonalizationProfileSnapshot(
                preferred_currency=profile.preferred_currency,
                country_or_jurisdiction=profile.country_or_jurisdiction,
                monthly_income=profile.monthly_income,
                monthly_essential_expenses=profile.monthly_essential_expenses,
                monthly_other_expenses=profile.monthly_other_expenses,
                monthly_debt_payments=profile.monthly_debt_payments,
                existing_liquid_savings=profile.existing_liquid_savings,
                risk_preference=profile.risk_preference,
                personalization_enabled=profile.personalization_enabled,
                goals=active_goals,
            )

    async def upsert_profile(
        self,
        user_id: uuid.UUID,
        payload: FinancialProfileUpdateRequest,
    ) -> FinancialProfileResponse:
        """Create or update the authenticated user's profile with cross-field precision checks."""
        async with self._db.session_scope() as session:
            result = await session.execute(
                select(FinancialProfile).where(FinancialProfile.user_id == user_id)
            )
            record = result.scalar_one_or_none()
            if record is None:
                record = FinancialProfile(user_id=user_id)
                session.add(record)

            provided = payload.model_fields_set
            for field_name in (
                "preferred_currency",
                "country_or_jurisdiction",
                "monthly_income",
                "monthly_essential_expenses",
                "monthly_other_expenses",
                "monthly_debt_payments",
                "existing_liquid_savings",
                "risk_preference",
                "onboarding_status",
            ):
                if field_name in provided:
                    setattr(record, field_name, getattr(payload, field_name))

            if "personalization_enabled" in provided and payload.personalization_enabled is not None:
                record.personalization_enabled = payload.personalization_enabled
                if payload.personalization_enabled:
                    if record.personalization_consent_at is None:
                        record.personalization_consent_at = datetime.now(timezone.utc)
                else:
                    record.personalization_consent_at = None

            # Enforce currency minor-unit precision across the full merged profile state.
            effective_currency = record.preferred_currency
            for money_field in PROFILE_MONETARY_FIELD_NAMES:
                amount = getattr(record, money_field)
                if isinstance(amount, Decimal):
                    validate_money_against_currency(
                        amount,
                        field_name=money_field,
                        currency_code=effective_currency,
                    )

            record.updated_at = datetime.now(timezone.utc)
            await session.flush()
            await session.refresh(record)
            return self._to_profile_response(user_id, record)

    async def clear_profile(self, user_id: uuid.UUID) -> FinancialProfileResponse:
        """Reset all saved financial profile figures to NULL and revoke personalization consent."""
        async with self._db.session_scope() as session:
            result = await session.execute(
                select(FinancialProfile).where(FinancialProfile.user_id == user_id)
            )
            record = result.scalar_one_or_none()
            if record is not None:
                record.preferred_currency = None
                record.country_or_jurisdiction = None
                for field_name in PROFILE_MONETARY_FIELD_NAMES:
                    setattr(record, field_name, None)
                record.risk_preference = None
                record.personalization_enabled = False
                record.personalization_consent_at = None
                record.onboarding_status = "skipped"
                record.updated_at = datetime.now(timezone.utc)
                await session.flush()
                await session.refresh(record)
            return self._to_profile_response(user_id, record)

    async def list_goals(self, user_id: uuid.UUID) -> list[FinancialGoalResponse]:
        """List financial goals owned by the authenticated user."""
        async with self._db.session_scope() as session:
            result = await session.execute(
                select(FinancialGoal)
                .where(FinancialGoal.user_id == user_id)
                .order_by(FinancialGoal.updated_at.desc(), FinancialGoal.created_at.desc())
            )
            return [self._to_goal_response(goal) for goal in result.scalars().all()]

    async def create_goal(
        self,
        user_id: uuid.UUID,
        payload: FinancialGoalCreateRequest,
    ) -> FinancialGoalResponse:
        """Create a new financial goal strictly owned by `user_id`."""
        async with self._db.session_scope() as session:
            goal = FinancialGoal(
                user_id=user_id,
                name=payload.name,
                category=payload.category,
                target_amount=payload.target_amount,
                currency=payload.currency,
                current_saved_amount=payload.current_saved_amount,
                target_date=payload.target_date,
                status=payload.status,
            )
            session.add(goal)
            await session.flush()
            await session.refresh(goal)
            return self._to_goal_response(goal)

    async def update_goal(
        self,
        user_id: uuid.UUID,
        goal_id: uuid.UUID,
        payload: FinancialGoalUpdateRequest,
    ) -> FinancialGoalResponse:
        """Update an owned financial goal, rejecting nonexistent or other-user UUIDs with 404."""
        async with self._db.session_scope() as session:
            result = await session.execute(
                select(FinancialGoal).where(
                    FinancialGoal.id == goal_id,
                    FinancialGoal.user_id == user_id,
                )
            )
            goal = result.scalar_one_or_none()
            if goal is None:
                raise ResourceNotFoundError("Financial goal not found.")

            provided = payload.model_fields_set
            for field_name in (
                "name",
                "category",
                "target_amount",
                "currency",
                "current_saved_amount",
                "target_date",
                "status",
            ):
                if field_name in provided:
                    setattr(goal, field_name, getattr(payload, field_name))

            validate_money_against_currency(
                goal.target_amount,
                field_name="target_amount",
                currency_code=goal.currency,
            )
            if goal.current_saved_amount is not None:
                validate_money_against_currency(
                    goal.current_saved_amount,
                    field_name="current_saved_amount",
                    currency_code=goal.currency,
                )

            goal.updated_at = datetime.now(timezone.utc)
            await session.flush()
            await session.refresh(goal)
            return self._to_goal_response(goal)

    async def delete_goal(self, user_id: uuid.UUID, goal_id: uuid.UUID) -> None:
        """Delete an owned financial goal cleanly without leaking cross-user existence."""
        async with self._db.session_scope() as session:
            result = await session.execute(
                select(FinancialGoal).where(
                    FinancialGoal.id == goal_id,
                    FinancialGoal.user_id == user_id,
                )
            )
            goal = result.scalar_one_or_none()
            if goal is None:
                raise ResourceNotFoundError("Financial goal not found.")
            await session.delete(goal)
