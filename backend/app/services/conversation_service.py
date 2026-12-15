"""PostgreSQL-backed conversation and message persistence service (Phase 6.2).

Design and Concurrency Guarantees:
- Ownership isolation: EVERY query explicitly filters by `Conversation.user_id == user_id`,
  raising `ResourceNotFoundError` (HTTP 404) for unknown or foreign UUIDs.
- Transaction discipline: PostgreSQL transactions NEVER remain open while awaiting
  external Groq/LLM inference. A chat turn runs in three distinct phases:
  1. Short Tx #1 (`prepare_turn`): verify ownership, check idempotency, read bounded history.
  2. External inference (`ChatService.generate_chat_response`) with NO DB connection held.
  3. Short Tx #2 (`persist_completed_exchange` / `persist_failed_exchange`): row-lock thread,
     assign monotonic `sequence_number`, store structured metadata, commit cleanly.
- Context hygiene: failed, truncated, cancelled, and unpaired turns are excluded from
  authoritative history passed to future inference calls.
"""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from datetime import datetime, timezone
import re
from typing import Any
import uuid

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.db.models import Conversation, Message
from app.db.session import DatabaseManager
from app.schemas.chat import ChatResponse, ConversationHistoryMessage, MAX_HISTORY_ITEMS_ACCEPTED
from app.schemas.conversations import (
    ConversationDetailResponse,
    ConversationSummaryResponse,
    DEFAULT_CONVERSATION_TITLE,
    PersistedMessageResponse,
    normalize_conversation_title,
)
from app.services.profile_service import ResourceNotFoundError

# Assistant/user message statuses permitted in future authoritative inference context.
_SAFE_CONTEXT_ASSISTANT_STATUSES: frozenset[str] = frozenset(
    {
        "completed",
        "clarification_required",
        "unsupported_request",
        "insufficient_evidence",
        "partial_fallback",
    }
)


def derive_title_from_first_message(message_text: str, max_length: int = 60) -> str:
    """Derive a clean, single-line title from the user's opening prompt."""
    collapsed = re.sub(r"\s+", " ", message_text.strip())
    if not collapsed:
        return DEFAULT_CONVERSATION_TITLE
    if len(collapsed) <= max_length:
        return collapsed
    return f"{collapsed[: max_length - 1].rstrip()}…"


def extract_authoritative_completed_history(
    persisted_messages: Sequence[Message],
    *,
    max_messages: int = MAX_HISTORY_ITEMS_ACCEPTED,
) -> list[ConversationHistoryMessage]:
    """Build bounded chronological inference history strictly from completed paired turns.

    Excludes any failed, truncated, or cancelled turns so incomplete exchanges never
    contaminate subsequent routing, calculator extraction, or LLM context.
    """
    ordered = sorted(persisted_messages, key=lambda msg: msg.sequence_number)
    paired_clean: list[ConversationHistoryMessage] = []
    pending_user: Message | None = None

    for msg in ordered:
        if msg.role == "user":
            if msg.status == "completed" and msg.content.strip():
                pending_user = msg
            else:
                pending_user = None
            continue

        if msg.role == "assistant":
            is_truncated = bool((msg.metadata_json or {}).get("was_truncated"))
            if (
                pending_user is not None
                and msg.status in _SAFE_CONTEXT_ASSISTANT_STATUSES
                and not is_truncated
                and msg.content.strip()
            ):
                paired_clean.append(
                    ConversationHistoryMessage(
                        role="user",
                        content=pending_user.content.strip()[:2000],
                    )
                )
                paired_clean.append(
                    ConversationHistoryMessage(
                        role="assistant",
                        content=msg.content.strip()[:4000],
                    )
                )
            pending_user = None

    if max_messages <= 0:
        return []
    return paired_clean[-max_messages:]


def build_assistant_metadata(chat_response: ChatResponse) -> dict[str, Any]:
    """Extract serializable structured artifacts needed to restore UI cards cleanly."""
    payload = chat_response.model_dump(mode="json")
    return {
        "is_mock": payload["is_mock"],
        "disclaimer": payload["disclaimer"],
        "timestamp": payload["timestamp"],
        "provider": payload["provider"],
        "model": payload["model"],
        "finish_reason": payload["finish_reason"],
        "was_truncated": payload["was_truncated"],
        "truncation_notice": payload["truncation_notice"],
        "latency_seconds": payload["latency_seconds"],
        "usage": payload["usage"],
        "context_messages_used": payload["context_messages_used"],
        "tools_enabled": payload["tools_enabled"],
        "orchestration_status": payload["orchestration_status"],
        "calculations": payload["calculations"],
        "failed_tool_calls": payload["failed_tool_calls"],
        "explanation_status": payload["explanation_status"],
        "explanation_source": payload["explanation_source"],
        "explanation_notice": payload["explanation_notice"],
        "deterministic_summary": payload["deterministic_summary"],
        "inference_request_count": payload["inference_request_count"],
        "tool_rounds_executed": payload["tool_rounds_executed"],
        "rate_limit_info": payload["rate_limit_info"],
        "intelligent_routing_enabled": payload["intelligent_routing_enabled"],
        "knowledge_retrieval_enabled": payload["knowledge_retrieval_enabled"],
        "query_route": payload["query_route"],
        "routing_reason_code": payload["routing_reason_code"],
        "retrieval_policy": payload["retrieval_policy"],
        "retrieval_status": payload["retrieval_status"],
        "generation_status": payload["generation_status"],
        "knowledge_citations": payload["knowledge_citations"],
        "retrieved_evidence_sources": payload["retrieved_evidence_sources"],
        "retrieved_source_ids": payload["retrieved_source_ids"],
        "cited_source_ids": payload["cited_source_ids"],
        "citation_validation_status": payload["citation_validation_status"],
        "evidence_jurisdictions": payload["evidence_jurisdictions"],
        "evidence_applicable_dates": payload["evidence_applicable_dates"],
        "knowledge_notices": payload["knowledge_notices"],
        "contains_unreviewed_preview_evidence": payload["contains_unreviewed_preview_evidence"],
        "contains_historical_evidence": payload["contains_historical_evidence"],
        "sources_human_approved": payload["sources_human_approved"],
        "grounding_verification_status": payload["grounding_verification_status"],
        "grounding_verification_issues": payload["grounding_verification_issues"],
        "calculator_verification_status": payload["calculator_verification_status"],
        "calculator_verification_issues": payload["calculator_verification_issues"],
        "approved_for_production_use": payload["approved_for_production_use"],
        "missing_information_fields": payload["missing_information_fields"],
        "clarification_reason": payload["clarification_reason"],
        "knowledge_limitation_reason": payload["knowledge_limitation_reason"],
        "is_evidence_only_fallback": payload["is_evidence_only_fallback"],
        "calculation_summary_text": payload["calculation_summary_text"],
        "knowledge_explanation_text": payload["knowledge_explanation_text"],
        "personalization_used": payload["personalization_used"],
        "personalization_fields_used": payload["personalization_fields_used"],
        "personalization_notice": payload["personalization_notice"],
    }


def _reconstruct_chat_response_from_message(msg: Message) -> ChatResponse:
    """Rebuild a complete `ChatResponse` from a persisted assistant `Message` row."""
    meta = msg.metadata_json or {}
    return ChatResponse(
        reply=msg.content,
        conversation_id=msg.conversation_id,
        message_id=msg.id,
        is_mock=bool(meta.get("is_mock", False)),
        disclaimer=str(meta.get("disclaimer") or ""),
        timestamp=meta.get("timestamp") or msg.created_at,
        provider=str(meta.get("provider") or "mock"),
        model=meta.get("model"),
        finish_reason=meta.get("finish_reason"),
        was_truncated=bool(meta.get("was_truncated", False)),
        truncation_notice=meta.get("truncation_notice"),
        latency_seconds=meta.get("latency_seconds"),
        usage=meta.get("usage"),
        context_messages_used=int(meta.get("context_messages_used", 0)),
        tools_enabled=bool(meta.get("tools_enabled", False)),
        orchestration_status=str(meta.get("orchestration_status") or "completed_direct"),
        calculations=meta.get("calculations") or [],
        failed_tool_calls=meta.get("failed_tool_calls") or [],
        explanation_status=meta.get("explanation_status") or "ai_generated",
        explanation_source=meta.get("explanation_source") or "llm",
        explanation_notice=meta.get("explanation_notice"),
        deterministic_summary=meta.get("deterministic_summary"),
        inference_request_count=int(meta.get("inference_request_count", 0)),
        tool_rounds_executed=int(meta.get("tool_rounds_executed", 0)),
        rate_limit_info=meta.get("rate_limit_info"),
        intelligent_routing_enabled=bool(meta.get("intelligent_routing_enabled", False)),
        knowledge_retrieval_enabled=bool(meta.get("knowledge_retrieval_enabled", False)),
        query_route=meta.get("query_route"),
        routing_reason_code=meta.get("routing_reason_code"),
        retrieval_policy=meta.get("retrieval_policy"),
        retrieval_status=meta.get("retrieval_status"),
        generation_status=meta.get("generation_status"),
        knowledge_citations=meta.get("knowledge_citations") or [],
        retrieved_evidence_sources=meta.get("retrieved_evidence_sources") or [],
        retrieved_source_ids=meta.get("retrieved_source_ids") or [],
        cited_source_ids=meta.get("cited_source_ids") or [],
        citation_validation_status=meta.get("citation_validation_status"),
        evidence_jurisdictions=meta.get("evidence_jurisdictions") or [],
        evidence_applicable_dates=meta.get("evidence_applicable_dates") or [],
        knowledge_notices=meta.get("knowledge_notices") or [],
        contains_unreviewed_preview_evidence=bool(
            meta.get("contains_unreviewed_preview_evidence", False)
        ),
        contains_historical_evidence=bool(meta.get("contains_historical_evidence", False)),
        sources_human_approved=bool(meta.get("sources_human_approved", False)),
        grounding_verification_status=meta.get("grounding_verification_status"),
        grounding_verification_issues=meta.get("grounding_verification_issues") or [],
        calculator_verification_status=meta.get("calculator_verification_status"),
        calculator_verification_issues=meta.get("calculator_verification_issues") or [],
        approved_for_production_use=bool(meta.get("approved_for_production_use", False)),
        missing_information_fields=meta.get("missing_information_fields") or [],
        clarification_reason=meta.get("clarification_reason"),
        knowledge_limitation_reason=meta.get("knowledge_limitation_reason"),
        is_evidence_only_fallback=bool(meta.get("is_evidence_only_fallback", False)),
        calculation_summary_text=meta.get("calculation_summary_text"),
        knowledge_explanation_text=meta.get("knowledge_explanation_text"),
        personalization_used=bool(meta.get("personalization_used", False)),
        personalization_fields_used=list(meta.get("personalization_fields_used") or []),
        personalization_notice=meta.get("personalization_notice"),
    )


def _derive_assistant_message_status(chat_response: ChatResponse) -> str:
    """Classify the persisted assistant turn status consistently with context filtering."""
    if chat_response.was_truncated or chat_response.explanation_status == "truncated":
        return "truncated"
    if chat_response.orchestration_status == "failed" and not chat_response.calculations:
        return "failed"
    if chat_response.routing_reason_code and chat_response.query_route == "clarification_required":
        return "clarification_required"
    if chat_response.query_route == "unsupported_request":
        return "unsupported_request"
    if chat_response.generation_status == "insufficient_evidence":
        return "insufficient_evidence"
    if chat_response.explanation_status == "deterministic_fallback" or chat_response.is_evidence_only_fallback:
        return "partial_fallback"
    return "completed"


def _consume_unretrieved_future_exception(fut: asyncio.Future[ChatResponse]) -> None:
    """Prevent asyncio from emitting unretrieved-exception warnings when zero waiters joined."""
    if not fut.cancelled():
        _ = fut.exception()


class InFlightTurnCoordinator:
    """Per-process single-flight registry preventing duplicate upstream AI calls for concurrent retries."""

    def __init__(self) -> None:
        self._in_flight: dict[
            tuple[uuid.UUID, uuid.UUID, str], asyncio.Future[ChatResponse]
        ] = {}

    def acquire(
        self, key: tuple[uuid.UUID, uuid.UUID, str]
    ) -> tuple[bool, asyncio.Future[ChatResponse]]:
        existing = self._in_flight.get(key)
        if existing is not None and not existing.done():
            return False, existing
        fut: asyncio.Future[ChatResponse] = asyncio.get_running_loop().create_future()
        fut.add_done_callback(_consume_unretrieved_future_exception)
        self._in_flight[key] = fut
        return True, fut

    def release(
        self,
        key: tuple[uuid.UUID, uuid.UUID, str],
        future: asyncio.Future[ChatResponse],
    ) -> None:
        if self._in_flight.get(key) is future:
            self._in_flight.pop(key, None)


class ConversationService:
    """Manages persistent user-owned conversations and ordered messages in PostgreSQL."""

    def __init__(self, database_manager: DatabaseManager) -> None:
        self._db = database_manager
        self._in_flight_coordinator = InFlightTurnCoordinator()

    @property
    def in_flight_coordinator(self) -> InFlightTurnCoordinator:
        """Expose single-flight coordinator scoped to this service instance."""
        return self._in_flight_coordinator

    async def count_conversations(self, user_id: uuid.UUID) -> int:
        """Return total count of persisted conversations owned by `user_id`."""
        async with self._db.session_scope() as session:
            count_val = (
                await session.execute(
                    select(func.count(Conversation.id)).where(
                        Conversation.user_id == user_id
                    )
                )
            ).scalar_one()
            return int(count_val)

    async def export_all_conversations_with_messages(
        self,
        user_id: uuid.UUID,
    ) -> list[tuple[Conversation, list[PersistedMessageResponse]]]:
        """Load all conversations and ordered messages owned strictly by `user_id` for JSON export."""
        async with self._db.session_scope() as session:
            conversations = list(
                (
                    await session.execute(
                        select(Conversation)
                        .where(Conversation.user_id == user_id)
                        .order_by(Conversation.created_at.asc())
                    )
                )
                .scalars()
                .all()
            )
            if not conversations:
                return []

            conv_ids = [conv.id for conv in conversations]
            messages = list(
                (
                    await session.execute(
                        select(Message)
                        .where(Message.conversation_id.in_(conv_ids))
                        .order_by(Message.conversation_id.asc(), Message.sequence_number.asc())
                    )
                )
                .scalars()
                .all()
            )
            messages_by_conv: dict[uuid.UUID, list[PersistedMessageResponse]] = {
                cid: [] for cid in conv_ids
            }
            for msg in messages:
                messages_by_conv[msg.conversation_id].append(self._to_message_response(msg))

            return [(conv, messages_by_conv[conv.id]) for conv in conversations]

    @staticmethod
    def _to_summary(conv: Conversation, message_count: int) -> ConversationSummaryResponse:
        return ConversationSummaryResponse(
            id=conv.id,
            title=conv.title,
            message_count=message_count,
            created_at=conv.created_at,
            updated_at=conv.updated_at,
        )

    @staticmethod
    def _to_message_response(msg: Message) -> PersistedMessageResponse:
        return PersistedMessageResponse(
            id=msg.id,
            conversation_id=msg.conversation_id,
            sequence_number=msg.sequence_number,
            role=msg.role,  # type: ignore[arg-type]
            content=msg.content,
            status=msg.status,  # type: ignore[arg-type]
            client_request_id=msg.client_request_id,
            metadata=msg.metadata_json,
            created_at=msg.created_at,
        )

    async def list_conversations(
        self,
        user_id: uuid.UUID,
        *,
        limit: int = 50,
        offset: int = 0,
    ) -> list[ConversationSummaryResponse]:
        """List conversations owned by `user_id` sorted by most recent activity."""
        bounded_limit = max(1, min(limit, 100))
        bounded_offset = max(0, offset)
        async with self._db.session_scope() as session:
            count_subq = (
                select(
                    Message.conversation_id,
                    func.count(Message.id).label("msg_count"),
                )
                .group_by(Message.conversation_id)
                .subquery()
            )
            stmt = (
                select(
                    Conversation,
                    func.coalesce(count_subq.c.msg_count, 0),
                )
                .outerjoin(count_subq, Conversation.id == count_subq.c.conversation_id)
                .where(Conversation.user_id == user_id)
                .order_by(Conversation.updated_at.desc(), Conversation.created_at.desc())
                .limit(bounded_limit)
                .offset(bounded_offset)
            )
            rows = (await session.execute(stmt)).all()
            return [self._to_summary(conv, int(cnt)) for conv, cnt in rows]

    async def create_conversation(
        self,
        user_id: uuid.UUID,
        *,
        title: str | None = None,
    ) -> ConversationSummaryResponse:
        """Create a new empty conversation owned strictly by `user_id`."""
        cleaned_title = normalize_conversation_title(title) if title else DEFAULT_CONVERSATION_TITLE
        async with self._db.session_scope() as session:
            conv = Conversation(user_id=user_id, title=cleaned_title)
            session.add(conv)
            await session.flush()
            await session.refresh(conv)
            return self._to_summary(conv, 0)

    async def get_conversation_detail(
        self,
        user_id: uuid.UUID,
        conversation_id: uuid.UUID,
        *,
        limit: int = 50,
        before_sequence: int | None = None,
    ) -> ConversationDetailResponse:
        """Fetch an owned conversation and a bounded slice of ordered messages."""
        bounded_limit = max(1, min(limit, 100))
        async with self._db.session_scope() as session:
            conv_result = await session.execute(
                select(Conversation).where(
                    Conversation.id == conversation_id,
                    Conversation.user_id == user_id,
                )
            )
            conv = conv_result.scalar_one_or_none()
            if conv is None:
                raise ResourceNotFoundError("Conversation not found.")

            total_count = int(
                (
                    await session.execute(
                        select(func.count(Message.id)).where(
                            Message.conversation_id == conversation_id
                        )
                    )
                ).scalar_one()
            )

            msg_query = select(Message).where(Message.conversation_id == conversation_id)
            if before_sequence is not None:
                msg_query = msg_query.where(Message.sequence_number < before_sequence)
            msg_query = msg_query.order_by(Message.sequence_number.desc()).limit(bounded_limit + 1)
            fetched = list((await session.execute(msg_query)).scalars().all())
            has_more = len(fetched) > bounded_limit
            slice_rows = fetched[:bounded_limit]
            slice_rows.reverse()

            next_before = slice_rows[0].sequence_number if has_more and slice_rows else None
            return ConversationDetailResponse(
                conversation=self._to_summary(conv, total_count),
                messages=[self._to_message_response(m) for m in slice_rows],
                has_more=has_more,
                next_before_sequence=next_before,
            )

    async def rename_conversation(
        self,
        user_id: uuid.UUID,
        conversation_id: uuid.UUID,
        *,
        title: str,
    ) -> ConversationSummaryResponse:
        """Rename a user-owned conversation cleanly."""
        cleaned_title = normalize_conversation_title(title)
        async with self._db.session_scope() as session:
            conv = (
                await session.execute(
                    select(Conversation).where(
                        Conversation.id == conversation_id,
                        Conversation.user_id == user_id,
                    )
                )
            ).scalar_one_or_none()
            if conv is None:
                raise ResourceNotFoundError("Conversation not found.")
            conv.title = cleaned_title
            conv.updated_at = datetime.now(timezone.utc)
            msg_count = int(
                (
                    await session.execute(
                        select(func.count(Message.id)).where(
                            Message.conversation_id == conversation_id
                        )
                    )
                ).scalar_one()
            )
            await session.flush()
            await session.refresh(conv)
            return self._to_summary(conv, msg_count)

    async def delete_conversation(
        self,
        user_id: uuid.UUID,
        conversation_id: uuid.UUID,
    ) -> None:
        """Delete an owned conversation and cascade its messages."""
        async with self._db.session_scope() as session:
            conv = (
                await session.execute(
                    select(Conversation).where(
                        Conversation.id == conversation_id,
                        Conversation.user_id == user_id,
                    )
                )
            ).scalar_one_or_none()
            if conv is None:
                raise ResourceNotFoundError("Conversation not found.")
            await session.delete(conv)

    async def prepare_turn(
        self,
        user_id: uuid.UUID,
        conversation_id: uuid.UUID,
        *,
        client_request_id: str | None,
        max_history_messages: int = MAX_HISTORY_ITEMS_ACCEPTED,
    ) -> tuple[list[ConversationHistoryMessage], ChatResponse | None]:
        """Short Tx #1: verify ownership, check duplicate idempotency, load authoritative history.

        Closes the database session BEFORE returning so no PostgreSQL transaction stays open
        during upstream AI inference.
        """
        async with self._db.session_scope() as session:
            conv = (
                await session.execute(
                    select(Conversation).where(
                        Conversation.id == conversation_id,
                        Conversation.user_id == user_id,
                    )
                )
            ).scalar_one_or_none()
            if conv is None:
                raise ResourceNotFoundError("Conversation not found.")

            if client_request_id is not None:
                existing_assistant = (
                    await session.execute(
                        select(Message).where(
                            Message.conversation_id == conversation_id,
                            Message.role == "assistant",
                            Message.client_request_id == client_request_id,
                        )
                    )
                ).scalar_one_or_none()
                if existing_assistant is not None and existing_assistant.status != "failed":
                    return [], _reconstruct_chat_response_from_message(existing_assistant)

            recent_rows = list(
                (
                    await session.execute(
                        select(Message)
                        .where(Message.conversation_id == conversation_id)
                        .order_by(Message.sequence_number.desc())
                        .limit(max(max_history_messages * 2, 20))
                    )
                )
                .scalars()
                .all()
            )
            recent_rows.reverse()
            history = extract_authoritative_completed_history(
                recent_rows,
                max_messages=max_history_messages,
            )
            return history, None

    async def persist_completed_exchange(
        self,
        user_id: uuid.UUID,
        conversation_id: uuid.UUID,
        *,
        user_message: str,
        chat_response: ChatResponse,
        client_request_id: str | None,
    ) -> ChatResponse:
        """Short Tx #2: lock owned conversation row and persist user + assistant exchange atomically."""
        async with self._db.session_scope() as session:
            conv = (
                await session.execute(
                    select(Conversation)
                    .where(
                        Conversation.id == conversation_id,
                        Conversation.user_id == user_id,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if conv is None:
                raise ResourceNotFoundError("Conversation not found.")

            if client_request_id is not None:
                existing_assistant = (
                    await session.execute(
                        select(Message).where(
                            Message.conversation_id == conversation_id,
                            Message.role == "assistant",
                            Message.client_request_id == client_request_id,
                        )
                    )
                ).scalar_one_or_none()
                if existing_assistant is not None and existing_assistant.status != "failed":
                    return _reconstruct_chat_response_from_message(existing_assistant)

            max_seq = int(
                (
                    await session.execute(
                        select(func.coalesce(func.max(Message.sequence_number), 0)).where(
                            Message.conversation_id == conversation_id
                        )
                    )
                ).scalar_one()
            )

            user_row = Message(
                conversation_id=conversation_id,
                sequence_number=max_seq + 1,
                role="user",
                content=user_message.strip(),
                status="completed",
                client_request_id=client_request_id,
                metadata_json=None,
            )
            assistant_row = Message(
                conversation_id=conversation_id,
                sequence_number=max_seq + 2,
                role="assistant",
                content=chat_response.reply,
                status=_derive_assistant_message_status(chat_response),
                client_request_id=client_request_id,
                metadata_json=build_assistant_metadata(chat_response),
            )
            session.add(user_row)
            session.add(assistant_row)

            # Auto-title untitled conversations cleanly from the user's opening prompt.
            if max_seq == 0 and conv.title == DEFAULT_CONVERSATION_TITLE:
                conv.title = derive_title_from_first_message(user_message)
            conv.updated_at = datetime.now(timezone.utc)

            try:
                async with session.begin_nested():
                    await session.flush()
            except IntegrityError:
                if client_request_id is not None:
                    existing = (
                        await session.execute(
                            select(Message).where(
                                Message.conversation_id == conversation_id,
                                Message.role == "assistant",
                                Message.client_request_id == client_request_id,
                            )
                        )
                    ).scalar_one_or_none()
                    if existing is not None:
                        return _reconstruct_chat_response_from_message(existing)
                raise

            await session.refresh(assistant_row)
            return chat_response.model_copy(
                update={
                    "conversation_id": conversation_id,
                    "message_id": assistant_row.id,
                }
            )
