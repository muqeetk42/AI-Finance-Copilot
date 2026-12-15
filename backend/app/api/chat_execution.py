"""Shared authenticated chat orchestration bridge for persisted conversations and personalization."""

from __future__ import annotations

import asyncio
import uuid

from fastapi import HTTPException, Request, status

from app.core.config import ApplicationSettings
from app.db.session import DatabaseUnavailableError
from app.schemas.chat import ChatResponse, ConversationHistoryMessage
from app.services.chat_service import ChatService
from app.services.conversation_service import ConversationService
from app.services.dashboard_service import DashboardService
from app.services.personalization import PersonalizationPlan, build_personalization_plan
from app.services.profile_service import ProfileService, ResourceNotFoundError
from app.services.quota_service import active_inference_user_id


def get_chat_service(request: Request) -> ChatService:
    """Resolve the application-scoped ChatService instance."""
    return request.app.state.chat_service


def get_profile_service(request: Request) -> ProfileService:
    """Resolve the application-scoped ProfileService instance."""
    return request.app.state.profile_service


def get_conversation_service(request: Request) -> ConversationService:
    """Resolve the application-scoped ConversationService instance."""
    return request.app.state.conversation_service


def get_dashboard_service(request: Request) -> DashboardService:
    """Resolve the application-scoped DashboardService instance."""
    return request.app.state.dashboard_service


def get_settings(request: Request) -> ApplicationSettings:
    """Resolve application settings."""
    return request.app.state.settings


async def _execute_authenticated_chat_turn_core(
    *,
    user_id: uuid.UUID,
    user_message: str,
    fallback_client_history: list[ConversationHistoryMessage],
    conversation_id: uuid.UUID | None,
    client_request_id: str | None,
    chat_service: ChatService,
    profile_service: ProfileService,
    conversation_service: ConversationService,
    settings: ApplicationSettings,
) -> ChatResponse:
    """Run short Tx #1, lock-free external AI inference, and short Tx #2 persistence."""
    effective_history = fallback_client_history
    max_history_messages = max(0, settings.llm_max_history_turns * 2)

    # Phase 1 (Short DB Tx #1): verify conversation ownership, deduplicate, and load history.
    if conversation_id is not None:
        try:
            effective_history, cached_reply = await conversation_service.prepare_turn(
                user_id=user_id,
                conversation_id=conversation_id,
                client_request_id=client_request_id,
                max_history_messages=max(max_history_messages, 20),
            )
        except ResourceNotFoundError as exc:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=str(exc),
            ) from exc
        except DatabaseUnavailableError as exc:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Database service is unavailable. Please verify PostgreSQL connectivity.",
            ) from exc

        if cached_reply is not None:
            return cached_reply

    # Phase 1b (Short DB Read): load minimal non-PII personalization snapshot if opted in.
    personalization_plan: PersonalizationPlan | None = None
    try:
        profile_snapshot = await profile_service.get_profile_snapshot_for_ai(user_id)
        if profile_snapshot is not None:
            personalization_plan = build_personalization_plan(
                user_message=user_message,
                profile_snapshot=profile_snapshot,
            )
    except DatabaseUnavailableError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Database service is unavailable. Please verify PostgreSQL connectivity.",
        ) from exc

    # Phase 2 (NO open DB transaction): run routing, calculators, RAG, and bounded inference.
    user_context_token = active_inference_user_id.set(user_id)
    try:
        chat_response = await chat_service.generate_chat_response(
            user_message=user_message,
            conversation_history=effective_history,
            personalization_plan=personalization_plan,
        )
    finally:
        active_inference_user_id.reset(user_context_token)

    # Phase 3 (Short DB Tx #2): persist user + assistant turn atomically when conversation_id is active.
    if conversation_id is not None:
        try:
            return await conversation_service.persist_completed_exchange(
                user_id=user_id,
                conversation_id=conversation_id,
                user_message=user_message,
                chat_response=chat_response,
                client_request_id=client_request_id,
            )
        except ResourceNotFoundError as exc:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=str(exc),
            ) from exc
        except DatabaseUnavailableError as exc:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Database service is unavailable. Please verify PostgreSQL connectivity.",
            ) from exc

    return chat_response


async def execute_authenticated_chat_turn(
    *,
    user_id: uuid.UUID,
    user_message: str,
    fallback_client_history: list[ConversationHistoryMessage],
    conversation_id: uuid.UUID | None,
    client_request_id: str | None,
    chat_service: ChatService,
    profile_service: ProfileService,
    conversation_service: ConversationService,
    settings: ApplicationSettings,
) -> ChatResponse:
    """Execute one chat turn with single-flight deduplication and strict DB transaction bounds."""
    coordinator = getattr(conversation_service, "in_flight_coordinator", None)
    if coordinator is None or conversation_id is None or client_request_id is None:
        return await _execute_authenticated_chat_turn_core(
            user_id=user_id,
            user_message=user_message,
            fallback_client_history=fallback_client_history,
            conversation_id=conversation_id,
            client_request_id=client_request_id,
            chat_service=chat_service,
            profile_service=profile_service,
            conversation_service=conversation_service,
            settings=settings,
        )

    flight_key = (user_id, conversation_id, client_request_id)
    is_leader, flight_future = coordinator.acquire(flight_key)
    if not is_leader:
        # Join the leader's in-flight request via shield so waiter cancellation cannot abort leader.
        return await asyncio.shield(flight_future)

    try:
        response = await _execute_authenticated_chat_turn_core(
            user_id=user_id,
            user_message=user_message,
            fallback_client_history=fallback_client_history,
            conversation_id=conversation_id,
            client_request_id=client_request_id,
            chat_service=chat_service,
            profile_service=profile_service,
            conversation_service=conversation_service,
            settings=settings,
        )
        if not flight_future.done():
            flight_future.set_result(response)
        return response
    except asyncio.CancelledError:
        if not flight_future.done():
            flight_future.cancel()
        raise
    except BaseException as exc:
        if not flight_future.done():
            flight_future.set_exception(exc)
        raise
    finally:
        coordinator.release(flight_key, flight_future)
