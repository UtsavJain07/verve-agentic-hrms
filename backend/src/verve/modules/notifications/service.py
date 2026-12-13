"""Notifications: delivering events to inboxes and (mock) mailboxes, and reading the inbox.

`deliver` and `send_emails` are the two consumers of the outbox. Each runs in its own `system`
transaction and is idempotent: a notification is unique per (event, user) and an email per
(event, address), so an event delivered twice adds nothing the second time. `deliver` returns
only the notifications it really added, so the caller announces each one on the broker once,
after its transaction commits. `send_emails` also stores the emails some events send to people
without a user, such as candidates.
"""

import uuid
from collections.abc import Sequence
from typing import Final

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from verve.core.db import rows_changed, session_clock, session_ids
from verve.core.errors import NotFound
from verve.core.pagination import decode_cursor, key_uuid, page_of
from verve.core.security import Principal
from verve.modules.audit import service as audit
from verve.modules.events.models import DomainEvent, Topic
from verve.modules.events.service import NOTIFIED_TOPICS
from verve.modules.notifications.messages import Message, external_emails_for, messages_for
from verve.modules.notifications.models import EmailMessage, Notification, NotificationPreference
from verve.modules.notifications.rules import ExternalEmail
from verve.modules.notifications.schemas import (
    NotificationItem,
    NotificationPage,
    NotificationPreferences,
    PreferencesUpdate,
    StreamNotification,
)

LISTING: Final = "notifications"
# Every kind of notification: the topics people hear of (internal topics are no kind).
ALL_KINDS: Final = NOTIFIED_TOPICS
EMAIL_FOOTER: Final = "You receive this email because of your Verve notification settings."


async def deliver(session: AsyncSession, event: DomainEvent) -> list[tuple[uuid.UUID, uuid.UUID]]:
    """Add the event's notifications to its recipients' inboxes.

    Args:
        session: A session in a `system` context.
        event: The event.

    Returns:
        `(notification id, user id)` of each notification added now; none on a repeat.
    """
    messages = await messages_for(session, event)
    if not messages:
        return []
    ids, now = session_ids(session), session_clock(session).now()
    rows = [
        {
            "id": ids.new(),
            "user_id": message.recipient.user_id,
            "kind": message.kind,
            "title": message.title,
            "body": message.body,
            "link": message.link,
            "event_id": event.id,
            "created_at": now,
        }
        for message in messages
    ]
    added = await session.execute(
        insert(Notification)
        .values(rows)
        .on_conflict_do_nothing(index_elements=["event_id", "user_id"])
        .returning(Notification.id, Notification.user_id)
    )
    return [(notification_id, user_id) for notification_id, user_id in added]


async def send_emails(session: AsyncSession, event: DomainEvent) -> int:
    """Store the event's emails, for the users who want this kind by email and for candidates.

    People without a user, such as candidates, have no preferences to ask, so their emails are
    always stored. Nothing is sent anywhere: the mock outbox is where the email ends.

    Args:
        session: A session in a `system` context.
        event: The event.

    Returns:
        How many emails were added now; none on a repeat.
    """
    messages = await messages_for(session, event)
    wanted = await _emailed_kinds(session, [message.recipient.user_id for message in messages])
    chosen = [m for m in messages if m.kind.value in wanted.get(m.recipient.user_id, ALL_KINDS)]
    external = await external_emails_for(session, event)
    if not chosen and not external:
        return 0
    ids, now = session_ids(session), session_clock(session).now()
    rows = [_email_row(message, event.id, ids.new(), now) for message in chosen]
    rows += [_external_email_row(email, event, ids.new(), now) for email in external]
    # The ids returned are those of the rows really added: a repeat returns none.
    added = await session.scalars(
        insert(EmailMessage)
        .values(rows)
        .on_conflict_do_nothing(index_elements=["event_id", "to_address"])
        .returning(EmailMessage.id)
    )
    return len(added.all())


def _email_row(
    message: Message, event_id: uuid.UUID, email_id: uuid.UUID, now: object
) -> dict[str, object]:
    body = message.body if message.link is None else f"{message.body}\n\nOpen: {message.link}"
    return {
        "id": email_id,
        "to_address": message.recipient.email,
        "subject": message.title,
        "body_text": f"{body}\n\n{EMAIL_FOOTER}",
        "kind": message.kind,
        "event_id": event_id,
        "created_at": now,
    }


def _external_email_row(
    email: ExternalEmail, event: DomainEvent, email_id: uuid.UUID, now: object
) -> dict[str, object]:
    # The rule wrote the whole body, footer included.
    return {
        "id": email_id,
        "to_address": email.to,
        "subject": email.subject,
        "body_text": email.body,
        "kind": event.topic,
        "event_id": event.id,
        "created_at": now,
    }


async def _emailed_kinds(
    session: AsyncSession, user_ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, tuple[str, ...]]:
    """Return the email kinds of the users who chose; the others get every kind."""
    if not user_ids:
        return {}
    rows = await session.execute(
        select(NotificationPreference.user_id, NotificationPreference.email_kinds).where(
            NotificationPreference.user_id.in_(user_ids)
        )
    )
    return {user_id: tuple(kinds) for user_id, kinds in rows}


async def list_notifications(
    session: AsyncSession,
    principal: Principal,
    *,
    unread_only: bool,
    cursor: str | None,
    limit: int,
) -> NotificationPage:
    """Return one page of the caller's inbox, newest first, with the unread count."""
    listing = f"{LISTING}:{'unread' if unread_only else 'all'}"
    query = select(Notification).where(Notification.user_id == principal.user_id)
    if unread_only:
        query = query.where(Notification.read_at.is_(None))
    if cursor is not None:
        (before,) = decode_cursor(cursor, listing, [key_uuid])
        query = query.where(Notification.id < before)
    rows = (await session.scalars(query.order_by(Notification.id.desc()).limit(limit + 1))).all()
    items, next_cursor = page_of(rows, limit, listing, lambda row: [row.id])
    return NotificationPage(
        items=[_item(row) for row in items],
        next_cursor=next_cursor,
        unread=await unread_count(session, principal.user_id),
    )


async def unread_count(session: AsyncSession, user_id: uuid.UUID) -> int:
    """Return how many of the user's notifications are unread."""
    count = await session.scalar(
        select(func.count())
        .select_from(Notification)
        .where(Notification.user_id == user_id, Notification.read_at.is_(None))
    )
    return int(count or 0)


async def mark_read(
    session: AsyncSession, principal: Principal, notification_id: uuid.UUID
) -> NotificationItem:
    """Mark one of the caller's notifications read; marking it again changes nothing.

    Raises:
        NotFound: If the caller has no such notification.
    """
    # Bookkeeping of the user's own inbox: `read_at` is the only column users may change.
    row = await session.scalar(
        update(Notification)
        .where(Notification.id == notification_id, Notification.user_id == principal.user_id)
        .values(read_at=func.coalesce(Notification.read_at, session_clock(session).now()))
        .returning(Notification),
        execution_options={"synchronize_session": False},
    )
    if row is None:
        raise NotFound("There is no such notification.")
    return _item(row)


async def mark_all_read(session: AsyncSession, principal: Principal) -> int:
    """Mark every unread notification of the caller read; return how many."""
    result = await session.execute(
        update(Notification)
        .where(Notification.user_id == principal.user_id, Notification.read_at.is_(None))
        .values(read_at=session_clock(session).now()),
        execution_options={"synchronize_session": False},
    )
    return rows_changed(result)


async def stream_item(
    session: AsyncSession, user_id: uuid.UUID, notification_id: uuid.UUID
) -> StreamNotification | None:
    """Return what the stream sends for a new notification, or `None` if it is not the user's."""
    row = await session.get(Notification, notification_id)
    if row is None or row.user_id != user_id:
        return None
    return StreamNotification(
        id=row.id,
        kind=row.kind,
        title=row.title,
        link=row.link,
        created_at=row.created_at,
        unread=await unread_count(session, user_id),
    )


async def get_preferences(session: AsyncSession, principal: Principal) -> NotificationPreferences:
    """Return the caller's email preferences; every kind until they choose."""
    row = await session.get(NotificationPreference, principal.user_id)
    kinds = list(ALL_KINDS) if row is None else [Topic(kind) for kind in row.email_kinds]
    return NotificationPreferences(email_kinds=kinds, available_kinds=list(ALL_KINDS))


async def set_preferences(
    session: AsyncSession, principal: Principal, change: PreferencesUpdate
) -> NotificationPreferences:
    """Replace the caller's email preferences; the change is audited."""
    before = await get_preferences(session, principal)
    chosen = set(change.email_kinds)
    kinds = [kind.value for kind in ALL_KINDS if kind in chosen]
    now = session_clock(session).now()
    # One statement, so two tabs saving at once cannot both try to create the row.
    statement = insert(NotificationPreference).values(
        user_id=principal.user_id, email_kinds=kinds, created_at=now, updated_at=now, version=1
    )
    await session.execute(
        statement.on_conflict_do_update(
            index_elements=["user_id"],
            set_={
                "email_kinds": statement.excluded.email_kinds,
                "updated_at": now,
                "version": NotificationPreference.version + 1,
            },
        ),
        execution_options={"synchronize_session": False},
    )
    old, new = audit.changed_fields(
        {"email_kinds": [kind.value for kind in before.email_kinds]}, {"email_kinds": kinds}
    )
    if new:
        await audit.record(
            session,
            action="notification_preferences.updated",
            entity_type="user",
            entity_id=principal.user_id,
            before=old,
            after=new,
        )
    return NotificationPreferences(
        email_kinds=[Topic(kind) for kind in kinds], available_kinds=list(ALL_KINDS)
    )


def _item(row: Notification) -> NotificationItem:
    return NotificationItem(
        id=row.id,
        kind=row.kind,
        title=row.title,
        body=row.body,
        link=row.link,
        created_at=row.created_at,
        read_at=row.read_at,
    )
