"""What every module's messages are built from: recipients, wording and the types of their rules.

A module that records events says in its own `messages.py` who hears of each of its topics
(`RECIPIENTS: Mapping[Topic, RecipientRule]`) and what the message says
(`TEXTS: Mapping[Topic, TextRule]`); `verve.modules.notifications.messages` merges them. Both
rules read the event's payload, which the service that recorded the event filled with the names,
dates and ids the messages need.

Some events also email people who have no user, such as a candidate
(`EXTERNAL_EMAILS: Mapping[Topic, ExternalEmailRule]`). Those emails skip email preferences, since
nobody without a user has any, and their rule writes the whole body, its footer included.
"""

import uuid
from collections.abc import Awaitable, Callable, Coroutine, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from verve.core.security import Role
from verve.modules.events.models import DomainEvent
from verve.modules.identity.models import User


@dataclass(frozen=True, slots=True)
class Recipient:
    """A user who receives a message.

    Attributes:
        user_id: The user.
        email: Their sign-in email, where (mock) emails go.
    """

    user_id: uuid.UUID
    email: str


@dataclass(frozen=True, slots=True)
class Wording:
    """The words of a message, the same for each of its recipients.

    Attributes:
        title: One line.
        body: More detail.
        link: Where in the app it leads.
    """

    title: str
    body: str
    link: str | None


@dataclass(frozen=True, slots=True)
class ExternalEmail:
    """An email to someone without a user, such as a candidate.

    Attributes:
        to: Their address.
        subject: The subject line.
        body: The whole plain-text body, its footer included.
    """

    to: str
    subject: str
    body: str


# Who hears of an event, given a session in a `system` context and the event's payload.
type RecipientRule = Callable[
    [AsyncSession, Mapping[str, Any]], Coroutine[Any, Any, list[Recipient]]
]
# What the message says, given the event's payload.
type TextRule = Callable[[Mapping[str, Any]], Wording]
# The emails an event sends to people without a user, given a session in a `system` context.
type ExternalEmailRule = Callable[[AsyncSession, DomainEvent], Awaitable[Sequence[ExternalEmail]]]


async def users_of(session: AsyncSession, employee_ids: Iterable[str | None]) -> list[Recipient]:
    """Return the active users of the given people, in a stable order."""
    wanted = sorted({uuid.UUID(value) for value in employee_ids if value})
    if not wanted:
        return []
    rows = await session.execute(
        select(User.id, User.email)
        .where(User.employee_id.in_(wanted), User.is_active)
        .order_by(User.id)
    )
    return [Recipient(user_id, email) for user_id, email in rows]


async def users_by_id(session: AsyncSession, user_ids: Iterable[Any]) -> list[Recipient]:
    """Return the given users that are still active, in a stable order."""
    wanted = sorted({uuid.UUID(str(value)) for value in user_ids if value})
    if not wanted:
        return []
    rows = await session.execute(
        select(User.id, User.email).where(User.id.in_(wanted), User.is_active).order_by(User.id)
    )
    return [Recipient(user_id, email) for user_id, email in rows]


async def hr_users(session: AsyncSession, except_employee: str | None) -> list[Recipient]:
    """Return every active HR user, leaving out the person who asked."""
    query = select(User.id, User.email).where(User.role == Role.HR, User.is_active)
    if except_employee:
        query = query.where(User.employee_id.is_distinct_from(uuid.UUID(except_employee)))
    rows = await session.execute(query.order_by(User.id))
    return [Recipient(user_id, email) for user_id, email in rows]


def days_text(value: Any) -> str:
    """Return `2 days`, `1 day` or `1.5 days` from a number of days."""
    try:
        days = Decimal(str(value)).normalize()
    except InvalidOperation:
        return f"{value} days"
    number = f"{days:f}"
    return f"{number} day" if days == 1 else f"{number} days"


def date_text(value: Any) -> str:
    """Return a date such as `Mon 2 Nov 2026` from its ISO form."""
    day = date.fromisoformat(str(value))
    return f"{day:%a} {day.day} {day:%b %Y}"


def range_text(start: Any, end: Any) -> str:
    """Return `Mon 2 Nov 2026` or `Mon 2 Nov 2026 to Wed 4 Nov 2026`."""
    if start == end:
        return date_text(start)
    return f"{date_text(start)} to {date_text(end)}"
