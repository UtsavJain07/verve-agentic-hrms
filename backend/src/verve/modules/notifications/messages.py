"""What each event tells whom: the recipients, titles and texts of notifications and emails.

An event's payload carries the names, dates and ids its messages need, written by the service
that recorded it, so a consumer only has to find the recipients' users. Requests that HR decides
as a group (no named approver) reach every active HR user except the person who asked; reminders
of a payroll run reach the HR users who may finalize it.

This module holds the rules of leave, attendance, approvals and people's exits, and merges them
with the rules each later module keeps in its own `messages.py`, the emails to people without a
user (candidates) among them.
"""

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from verve.modules.approvals.models import Approval, SubjectType
from verve.modules.comms import messages as comms
from verve.modules.events.models import DomainEvent, Topic
from verve.modules.knowledge import messages as knowledge
from verve.modules.notifications.rules import (
    ExternalEmail,
    Recipient,
    RecipientRule,
    TextRule,
    Wording,
    date_text,
    days_text,
    hr_users,
    range_text,
    users_of,
)
from verve.modules.onboarding import messages as onboarding
from verve.modules.payroll import messages as payroll
from verve.modules.payroll.finalize import eligible_finalizers
from verve.modules.performance import messages as performance
from verve.modules.recruiting import messages as recruiting

APPROVALS_LINK: Final = "/app/approvals"
LEAVE_LINK: Final = "/app/leave"
CALENDAR_LINK: Final = "/app/leave/calendar"
ATTENDANCE_LINK: Final = "/app/attendance"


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


async def messages_for(session: AsyncSession, event: DomainEvent) -> list[Message]:
    """Return the messages an event leads to, one per recipient.

    Args:
        session: A session in a `system` context.
        event: The event.

    Returns:
        The messages; empty when nobody needs to hear about it.

    Raises:
        LookupError: If no module defines the messages of the event's topic.
    """
    recipient_rule, text_rule = RECIPIENTS.get(event.topic), TEXTS.get(event.topic)
    if recipient_rule is None or text_rule is None:
        raise LookupError(f"No messages are defined for {event.topic} events.")
    payload = event.payload
    recipients = await recipient_rule(session, payload)
    words = text_rule(payload)
    return [
        Message(recipient, event.topic, words.title, words.body, words.link)
        for recipient in recipients
    ]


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


async def _reminded(session: AsyncSession, payload: Mapping[str, Any]) -> list[Recipient]:
    """Whoever may decide; for a payroll run, the HR users who may finalize it (four eyes)."""
    if payload.get("subject_type") != SubjectType.PAYROLL_RUN:
        return await _approvers(session, payload)
    run_id = await session.scalar(
        select(Approval.subject_id).where(Approval.id == uuid.UUID(payload["approval_id"]))
    )
    return [] if run_id is None else await eligible_finalizers(session, run_id)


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


_RECIPIENTS: Final[Mapping[Topic, RecipientRule]] = {
    Topic.LEAVE_REQUESTED: _approvers,
    Topic.LEAVE_DECIDED: _employee,
    Topic.LEAVE_CANCELLED: _cancelled_leave,
    Topic.LEAVE_WITHDRAWN: _manager,
    Topic.REGULARISATION_REQUESTED: _approvers,
    Topic.REGULARISATION_DECIDED: _employee,
    Topic.APPROVAL_REMINDER: _reminded,
    Topic.EMPLOYEE_EXITED: _manager,
}
_TEXTS: Final[Mapping[Topic, TextRule]] = {
    Topic.LEAVE_REQUESTED: _leave_requested,
    Topic.LEAVE_DECIDED: _leave_decided,
    Topic.LEAVE_CANCELLED: _leave_cancelled,
    Topic.LEAVE_WITHDRAWN: _leave_withdrawn,
    Topic.REGULARISATION_REQUESTED: _regularisation_requested,
    Topic.REGULARISATION_DECIDED: _regularisation_decided,
    Topic.APPROVAL_REMINDER: _approval_reminder,
    Topic.EMPLOYEE_EXITED: _employee_exited,
}


def merged[Rule](*parts: Mapping[Topic, Rule]) -> Mapping[Topic, Rule]:
    """Return the rules of every part in one mapping.

    Raises:
        ValueError: If two parts define the same topic, which would leave one of them unused.
    """
    rules: dict[Topic, Rule] = {}
    for part in parts:
        if twice := sorted(rules.keys() & part.keys()):
            raise ValueError(f"Messages are defined twice for {', '.join(twice)}.")
        rules.update(part)
    return rules


RECIPIENTS: Final = merged(
    _RECIPIENTS,
    payroll.RECIPIENTS,
    performance.RECIPIENTS,
    comms.RECIPIENTS,
    recruiting.RECIPIENTS,
    onboarding.RECIPIENTS,
    knowledge.RECIPIENTS,
)
TEXTS: Final = merged(
    _TEXTS,
    payroll.TEXTS,
    performance.TEXTS,
    comms.TEXTS,
    recruiting.TEXTS,
    onboarding.TEXTS,
    knowledge.TEXTS,
)
# Candidates have no user: recruiting writes their emails whole.
EXTERNAL_EMAILS: Final = merged(recruiting.EXTERNAL_EMAILS)


async def external_emails_for(session: AsyncSession, event: DomainEvent) -> Sequence[ExternalEmail]:
    """Return the emails an event sends to people without a user, such as a candidate.

    Args:
        session: A session in a `system` context.
        event: The event.

    Returns:
        The emails, written whole; none for most topics.
    """
    rule = EXTERNAL_EMAILS.get(event.topic)
    return [] if rule is None else await rule(session, event)
