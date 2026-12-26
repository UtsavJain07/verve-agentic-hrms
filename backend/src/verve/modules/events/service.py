"""The transactional outbox: recording events with a change, and handing them to consumers.

A service calls `record_event` inside the transaction that makes a change, so the event commits
or rolls back with it: no notification is ever sent for a change that did not happen, and none
is lost for one that did. The relay (`verve.jobs.relay`) later claims unpublished events with
`claim_unpublished`, defers one job per consumer and marks them with `mark_published`.
"""

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Any, Final

from sqlalchemy import delete, insert, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from verve.core.db import rows_changed, session_clock, session_ids
from verve.core.rls import system_role
from verve.modules.audit.service import jsonable
from verve.modules.events.models import DomainEvent, Topic

MAX_ERROR_LENGTH: Final = 500
# Published events stay a week, for looking into what happened, then the nightly prune drops them.
PUBLISHED_EVENTS_KEPT: Final = timedelta(days=7)


class Consumer(StrEnum):
    """A job that reacts to events; each is idempotent, so a repeated delivery adds nothing."""

    NOTIFY = "notify"
    EMAIL = "email"
    PAYROLL_COMPUTE = "payroll_compute"
    RESUME_EXTRACT = "resume_extract"
    KNOWLEDGE_INGEST = "knowledge_ingest"
    SCREEN = "screen"
    FAIRNESS_AUDIT = "fairness_audit"


# Internal topics start work in the background, and nobody is notified of them.
_INTERNAL: Final[Mapping[Topic, tuple[Consumer, ...]]] = {
    Topic.PAYROLL_COMPUTE_REQUESTED: (Consumer.PAYROLL_COMPUTE,),
    Topic.RESUME_UPLOADED: (Consumer.RESUME_EXTRACT,),
    Topic.DOCUMENT_UPLOADED: (Consumer.KNOWLEDGE_INGEST,),
    Topic.SCREENING_REQUESTED: (Consumer.SCREEN,),
    Topic.FAIRNESS_AUDIT_REQUESTED: (Consumer.FAIRNESS_AUDIT,),
}
# Every other topic is shown in the app and, by the recipient's preferences, sent as a (mock)
# email.
CONSUMERS: Final[Mapping[Topic, tuple[Consumer, ...]]] = {
    topic: _INTERNAL.get(topic, (Consumer.NOTIFY, Consumer.EMAIL)) for topic in Topic
}
# The topics people hear of: the kinds of notifications and emails, in the topics' order.
NOTIFIED_TOPICS: Final = tuple(topic for topic in Topic if Consumer.NOTIFY in CONSUMERS[topic])


@dataclass(frozen=True, slots=True)
class Aggregate:
    """The record an event is about.

    Attributes:
        type: Its kind, such as `leave_request`.
        id: Its id.
    """

    type: str
    id: uuid.UUID


@dataclass(frozen=True, slots=True)
class ClaimedEvent:
    """An unpublished event the relay holds a lock on.

    Attributes:
        id: The event's id.
        topic: Its topic.
    """

    id: uuid.UUID
    topic: Topic


def consumers_of(topic: Topic) -> tuple[Consumer, ...]:
    """Return the consumers an event of `topic` goes to."""
    return CONSUMERS[topic]


async def record_event(
    session: AsyncSession, topic: Topic, aggregate: Aggregate, payload: Mapping[str, Any]
) -> uuid.UUID:
    """Add an event to the outbox, in the caller's transaction.

    Args:
        session: The session making the change the event describes.
        topic: What happened.
        aggregate: The record it happened to.
        payload: What consumers need; ids, dates and decimals become strings.

    Returns:
        The event's id.
    """
    event_id = session_ids(session).new()
    # The outbox belongs to the system: users may cause events but never write or read them.
    async with system_role(session):
        await session.execute(
            insert(DomainEvent).values(
                id=event_id,
                topic=topic,
                aggregate_type=aggregate.type,
                aggregate_id=aggregate.id,
                payload=jsonable(payload) or {},
                occurred_at=session_clock(session).now(),
            )
        )
    return event_id


async def claim_unpublished(session: AsyncSession, limit: int) -> list[ClaimedEvent]:
    """Lock up to `limit` unpublished events, oldest first, skipping events others hold.

    Two relays (or a relay and its own sweep) never claim the same event at the same time.

    Args:
        session: A session in a `system` context.
        limit: The most events to claim.

    Returns:
        The claimed events; they stay locked until the transaction ends.
    """
    rows = await session.execute(
        select(DomainEvent.id, DomainEvent.topic)
        .where(DomainEvent.published_at.is_(None))
        .order_by(DomainEvent.id)
        .limit(limit)
        .with_for_update(skip_locked=True)
    )
    return [ClaimedEvent(id=event_id, topic=topic) for event_id, topic in rows]


async def mark_published(session: AsyncSession, event_ids: Sequence[uuid.UUID]) -> None:
    """Record that the claimed events were handed to their consumers.

    A plain update: the outbox has no version, and this is the relay's bookkeeping.
    """
    if not event_ids:
        return
    await session.execute(
        update(DomainEvent)
        .where(DomainEvent.id.in_(event_ids))
        .values(published_at=session_clock(session).now(), attempts=DomainEvent.attempts + 1),
        execution_options={"synchronize_session": False},
    )


async def mark_failed(session: AsyncSession, event_id: uuid.UUID, error: str) -> None:
    """Record a failed hand-over; the event stays unpublished and is tried again."""
    await session.execute(
        update(DomainEvent)
        .where(DomainEvent.id == event_id)
        .values(attempts=DomainEvent.attempts + 1, last_error=error[:MAX_ERROR_LENGTH]),
        execution_options={"synchronize_session": False},
    )


async def load_event(session: AsyncSession, event_id: uuid.UUID) -> DomainEvent | None:
    """Return an event for a consumer, or `None` if it was pruned."""
    return await session.get(DomainEvent, event_id)


async def prune_published(session: AsyncSession, older_than: datetime) -> int:
    """Delete events published before `older_than`; return how many."""
    result = await session.execute(
        delete(DomainEvent).where(DomainEvent.published_at < older_than),
        execution_options={"synchronize_session": False},
    )
    return rows_changed(result)
