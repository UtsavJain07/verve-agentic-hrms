"""What each event tells whom: the recipients, titles and texts of notifications and emails.

An event's payload carries the names, dates and ids its messages need, written by the service
that recorded it, so a consumer only has to find the recipients' users. Requests that HR decides
as a group (no named approver) reach every active HR user except the person who asked.
"""

import uuid
from collections.abc import Callable, Coroutine, Iterable, Mapping
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any, Final

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from verve.core.security import Role
from verve.modules.events.models import DomainEvent, Topic
from verve.modules.identity.models import User

APPROVALS_LINK: Final = "/app/approvals"
LEAVE_LINK: Final = "/app/leave"
CALENDAR_LINK: Final = "/app/leave/calendar"
ATTENDANCE_LINK: Final = "/app/attendance"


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
class Message:
    """One notification for one user.

    Attributes:
        recipient: Who receives it.
        kind: The event's topic.
        title: One line.
        body: More detail.
        link: Where in the app it leads.
    """

    recipient: Recipient
    kind: Topic
    title: str
    body: str
    link: str | None


@dataclass(frozen=True, slots=True)
class Wording:
    """The words of a message, the same for each of its recipients."""

    title: str
    body: str
    link: str | None


async def messages_for(session: AsyncSession, event: DomainEvent) -> list[Message]:
    """Return the messages an event leads to, one per recipient.

    Args:
        session: A session in a `system` context.
        event: The event.

    Returns:
        The messages; empty when nobody needs to hear about it.
    """
    payload = event.payload
    recipients = await RECIPIENTS[event.topic](session, payload)
    words = TEXTS[event.topic](payload)
    return [
        Message(recipient, event.topic, words.title, words.body, words.link)
        for recipient in recipients
    ]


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


async def hr_users(session: AsyncSession, except_employee: str | None) -> list[Recipient]:
    """Return every active HR user, leaving out the person who asked."""
    query = select(User.id, User.email).where(User.role == Role.HR, User.is_active)
    if except_employee:
        query = query.where(User.employee_id.is_distinct_from(uuid.UUID(except_employee)))
    rows = await session.execute(query.order_by(User.id))
    return [Recipient(user_id, email) for user_id, email in rows]


async def _approvers(session: AsyncSession, payload: Mapping[str, Any]) -> list[Recipient]:
    """The named approver, or HR when HR decides as a group."""
    if payload.get("approver_id"):
        return await users_of(session, [payload["approver_id"]])
    return await hr_users(session, payload.get("employee_id"))


async def _employee(session: AsyncSession, payload: Mapping[str, Any]) -> list[Recipient]:
    return await users_of(session, [payload.get("employee_id")])


async def _manager(session: AsyncSession, payload: Mapping[str, Any]) -> list[Recipient]:
    return await users_of(session, [payload.get("manager_id")])


async def _cancelled_leave(session: AsyncSession, payload: Mapping[str, Any]) -> list[Recipient]:
    """Whoever was deciding a pending request, or the manager of someone whose leave was off."""
    if payload.get("was") == "pending":
        return await _approvers(session, payload)
    return await _manager(session, payload)


type RecipientRule = Callable[
    [AsyncSession, Mapping[str, Any]], Coroutine[Any, Any, list[Recipient]]
]
type TextRule = Callable[[Mapping[str, Any]], Wording]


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


def _leave_requested(payload: Mapping[str, Any]) -> Wording:
    return Wording(
        title=f"{payload['employee_name']} asked for {days_text(payload['days'])} off",
        body=f"{payload['leave_type']}, {range_text(payload['start_date'], payload['end_date'])} "
        f"({payload['code']}).",
        link=APPROVALS_LINK,
    )


def _leave_decided(payload: Mapping[str, Any]) -> Wording:
    note = f" Note: {payload['note']}" if payload.get("note") else ""
    return Wording(
        title=f"Your leave {payload['code']} was {payload['decision']}",
        body=f"{payload['leave_type']}, "
        f"{range_text(payload['start_date'], payload['end_date'])}.{note}",
        link=LEAVE_LINK,
    )


def _leave_cancelled(payload: Mapping[str, Any]) -> Wording:
    return Wording(
        title=f"{payload['employee_name']} cancelled leave {payload['code']}",
        body=f"{range_text(payload['start_date'], payload['end_date'])} is no longer off.",
        link=APPROVALS_LINK if payload.get("was") == "pending" else CALENDAR_LINK,
    )


def _leave_withdrawn(payload: Mapping[str, Any]) -> Wording:
    return Wording(
        title=f"{payload['employee_name']} is back early from leave {payload['code']}",
        body=f"The leave now ends on {date_text(payload['end_date'])}; "
        f"{days_text(payload['days_returned'])} returned to the balance.",
        link=CALENDAR_LINK,
    )


def _regularisation_requested(payload: Mapping[str, Any]) -> Wording:
    return Wording(
        title=f"{payload['employee_name']} asked to correct their attendance",
        body=f"For {date_text(payload['work_date'])}.",
        link=APPROVALS_LINK,
    )


def _regularisation_decided(payload: Mapping[str, Any]) -> Wording:
    note = f" Note: {payload['note']}" if payload.get("note") else ""
    return Wording(
        title=f"Your attendance correction was {payload['decision']}",
        body=f"For {date_text(payload['work_date'])}.{note}",
        link=ATTENDANCE_LINK,
    )


def _approval_reminder(payload: Mapping[str, Any]) -> Wording:
    return Wording(
        title=f"{payload['employee_name']}'s request is waiting for your decision",
        body=f"It is due {date_text(payload['due_on'])}.",
        link=APPROVALS_LINK,
    )


def _employee_exited(payload: Mapping[str, Any]) -> Wording:
    return Wording(
        title=f"{payload['employee_name']} has left",
        body=f"Their last working day was {date_text(payload['exit_date'])}.",
        link=f"/app/people/{payload['employee_id']}",
    )


RECIPIENTS: Final[Mapping[Topic, RecipientRule]] = {
    Topic.LEAVE_REQUESTED: _approvers,
    Topic.LEAVE_DECIDED: _employee,
    Topic.LEAVE_CANCELLED: _cancelled_leave,
    Topic.LEAVE_WITHDRAWN: _manager,
    Topic.REGULARISATION_REQUESTED: _approvers,
    Topic.REGULARISATION_DECIDED: _employee,
    Topic.APPROVAL_REMINDER: _approvers,
    Topic.EMPLOYEE_EXITED: _manager,
}
TEXTS: Final[Mapping[Topic, TextRule]] = {
    Topic.LEAVE_REQUESTED: _leave_requested,
    Topic.LEAVE_DECIDED: _leave_decided,
    Topic.LEAVE_CANCELLED: _leave_cancelled,
    Topic.LEAVE_WITHDRAWN: _leave_withdrawn,
    Topic.REGULARISATION_REQUESTED: _regularisation_requested,
    Topic.REGULARISATION_DECIDED: _regularisation_decided,
    Topic.APPROVAL_REMINDER: _approval_reminder,
    Topic.EMPLOYEE_EXITED: _employee_exited,
}
