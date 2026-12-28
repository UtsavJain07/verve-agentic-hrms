"""Recording guardrail events, listing them for HR and admins, and pruning them after 90 days.

`record_guardrail_event` writes in the caller's transaction, so an event commits or rolls back
with the work it concerns. Its writers: the assistant's event log for every `guard.flagged`
event, the policy-answer gate, the MCP server for denials, refusals and flags, and analytics for
a flagged or blocked question. The row's id comes from the database's `uuidv7()`, never from the
application's id factory: drawing from that seeded sequence would move every id made after the
event, and with them what later rows (and recorded requests) hold.
"""

import uuid
from collections.abc import Sequence
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Final

import structlog
from sqlalchemy import ForeignKey, Numeric, Select, delete, insert, select, text, tuple_
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from verve.ai.guardrails.schemas import (
    GuardrailChannel,
    GuardrailEvent,
    GuardrailEventCreate,
    GuardrailSource,
)
from verve.ai.guardrails.verdicts import GuardAction, GuardCheck
from verve.core.db import rows_changed, session_clock
from verve.core.models import Base, TextEnum
from verve.core.pagination import decode_cursor, key_text, key_uuid, page_of
from verve.metrics import metrics

EVENTS_KEPT: Final = timedelta(days=90)
SCORE_PLACES: Final = Decimal("0.0001")
EVENTS_LISTING: Final = "guardrail-events:at"
# The longest request id the table keeps (the middleware's own ids are 8 to 64 characters).
REQUEST_ID_MAX: Final = 64

log = structlog.get_logger(__name__)


class GuardrailEventRow(Base):
    """One guardrail event (migration 0039): append-only, never the text the check read.

    HR, admins and the system read a row; the person concerned (or the system) writes it;
    nobody changes it; only the system deletes it, after 90 days.

    Attributes:
        id: The event's id (UUIDv7, from the database).
        at: When it happened, from the Clock.
        channel: Where the guarded text came from.
        check: Which check spoke.
        action: What was done about it.
        source: What decided.
        score: The model's score, 0 to 1 to four places, when a model decided.
        detail: The check's reasons, at most 300 characters.
        user_id: The person concerned, if any.
        run_id: The assistant's run or policy answer, if any (no foreign key).
        mcp_call_id: The MCP call, if any (no foreign key).
        token_id: The personal access token of the MCP call, if any (no foreign key).
        request_id: The HTTP request, if any.
    """

    __tablename__ = "guardrail_events"
    # Only HR, admins and the system read the events, so an insert cannot return the new row.
    __table_args__ = {"schema": "ai", "implicit_returning": False}  # noqa: RUF012

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, server_default=text("uuidv7()"))
    at: Mapped[datetime]
    channel: Mapped[GuardrailChannel] = mapped_column(TextEnum(GuardrailChannel))
    check: Mapped[GuardCheck] = mapped_column(TextEnum(GuardCheck))
    action: Mapped[GuardAction] = mapped_column(TextEnum(GuardAction))
    source: Mapped[GuardrailSource] = mapped_column(TextEnum(GuardrailSource))
    score: Mapped[Decimal | None] = mapped_column(Numeric(5, 4))
    detail: Mapped[str]
    user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("app.users.id"))
    run_id: Mapped[uuid.UUID | None]
    mcp_call_id: Mapped[uuid.UUID | None]
    token_id: Mapped[uuid.UUID | None]
    request_id: Mapped[str | None]


async def record_guardrail_event(
    session: AsyncSession,
    event: GuardrailEventCreate,
    *,
    at: datetime | None = None,
) -> None:
    """Record one guardrail event in the session's current transaction.

    The insert reads nothing back, so a context that may write an event but not read one (the
    person whose message was flagged) still records it.

    Args:
        session: The session of the work the event concerns.
        event: The event.
        at: When it happened, when the caller already read the Clock for the work (a run's
            event, an answer); the session's Clock is read otherwise. Passing the work's own
            instant keeps a frozen clock's later instants where they were.
    """
    if at is None:
        at = session_clock(session).now()
    await session.execute(
        insert(GuardrailEventRow).values(
            at=at,
            channel=event.channel,
            check=event.check,
            action=event.action,
            source=event.source,
            score=_score(event.score),
            detail=event.detail,
            user_id=event.user_id,
            run_id=event.run_id,
            mcp_call_id=event.mcp_call_id,
            token_id=event.token_id,
            request_id=_request_id(event.request_id),
        )
    )
    metrics().guardrail_event(event.check.value, event.action.value)
    log.info(
        "guardrail_event",
        channel=event.channel.value,
        check=event.check.value,
        action=event.action.value,
        source=event.source.value,
        score=event.score,
        user_id=_text(event.user_id),
        run_id=_text(event.run_id),
        mcp_call_id=_text(event.mcp_call_id),
        token_id=_text(event.token_id),
    )


async def list_events(  # noqa: PLR0913 - the listing's filters and page, each named
    session: AsyncSession,
    *,
    check: GuardCheck | None = None,
    channel: GuardrailChannel | None = None,
    action: GuardAction | None = None,
    since: datetime | None = None,
    cursor: str | None = None,
    limit: int,
) -> tuple[list[GuardrailEvent], str | None]:
    """Return a page of guardrail events, newest first, and the cursor of the next page.

    Args:
        session: A session whose context may read the events (HR, an admin, the system).
        check: Only events of this check.
        channel: Only events from this channel.
        action: Only events with this action.
        since: Only events at or after this instant.
        cursor: The `next_cursor` of the previous page.
        limit: The page size.

    Returns:
        The page's events and the next page's cursor (`None` on the last page).

    Raises:
        InvalidCursor: If the cursor is not one this listing made.
    """
    query = _filtered(check=check, channel=channel, action=action, since=since)
    if cursor is not None:
        at, after = decode_cursor(cursor, EVENTS_LISTING, (key_instant, key_uuid))
        query = query.where(tuple_(GuardrailEventRow.at, GuardrailEventRow.id) < tuple_(at, after))
    ordered = query.order_by(GuardrailEventRow.at.desc(), GuardrailEventRow.id.desc())
    rows: Sequence[GuardrailEventRow] = (await session.scalars(ordered.limit(limit + 1))).all()
    page, next_cursor = page_of(
        rows, limit, EVENTS_LISTING, lambda row: (row.at.isoformat(), str(row.id))
    )
    return [event_of(row) for row in page], next_cursor


async def prune_events(session: AsyncSession, before: datetime) -> int:
    """Delete the events recorded before `before`.

    Args:
        session: A system session (the nightly prune's).
        before: The cutoff.

    Returns:
        How many events were deleted.
    """
    deleted = await session.execute(
        delete(GuardrailEventRow).where(GuardrailEventRow.at < before),
        execution_options={"synchronize_session": False},
    )
    return rows_changed(deleted)


def key_instant(value: object) -> datetime:
    """Cursor key parser for an instant written with its offset."""
    instant = datetime.fromisoformat(key_text(value))
    if instant.tzinfo is None:
        raise ValueError("expected an instant with its offset")
    return instant


def event_of(row: GuardrailEventRow) -> GuardrailEvent:
    """Return a stored event as HR and admins read it."""
    return GuardrailEvent(
        id=row.id,
        at=row.at,
        channel=row.channel,
        check=row.check,
        action=row.action,
        source=row.source,
        score=None if row.score is None else float(row.score),
        detail=row.detail,
        user_id=row.user_id,
        run_id=row.run_id,
        mcp_call_id=row.mcp_call_id,
        token_id=row.token_id,
        request_id=row.request_id,
    )


def _filtered(
    *,
    check: GuardCheck | None,
    channel: GuardrailChannel | None,
    action: GuardAction | None,
    since: datetime | None,
) -> Select[GuardrailEventRow]:
    query = select(GuardrailEventRow)
    if check is not None:
        query = query.where(GuardrailEventRow.check == check)
    if channel is not None:
        query = query.where(GuardrailEventRow.channel == channel)
    if action is not None:
        query = query.where(GuardrailEventRow.action == action)
    if since is not None:
        query = query.where(GuardrailEventRow.at >= since)
    return query


def _score(score: float | None) -> Decimal | None:
    return None if score is None else Decimal(repr(score)).quantize(SCORE_PLACES)


def _text(value: uuid.UUID | None) -> str | None:
    return None if value is None else str(value)


def _request_id(value: str | None) -> str | None:
    """The request id as the table keeps it: an id it cannot hold is left out, never fatal.

    An event is written in the transaction of the work it concerns, so a value the table's
    CHECK refuses would undo that work; the middleware's ids always fit.
    """
    return value if value is not None and 1 <= len(value) <= REQUEST_ID_MAX else None
