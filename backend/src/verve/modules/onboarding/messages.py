"""Who hears of each hire and checklist event, and what they read.

`RECIPIENTS` and `TEXTS` map each onboarding topic to its rules; the notifications registry
merges them with the other modules'. A topic without rules has no messages, and the notify
consumer refuses its events.

A hire reaches the hiring manager, the new person's manager and HR (but whoever hired). A new
checklist sends one event to each owner of its tasks (a named person, the HR group, or the admins
for IT), so each reads their own count; whoever made it hears nothing. An overdue reminder reaches
the owners of the overdue tasks.
"""

import uuid
from collections.abc import Iterable, Mapping
from typing import Any, Final

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from verve.core.security import Role
from verve.modules.events.models import Topic
from verve.modules.identity.models import User
from verve.modules.notifications.rules import (
    Recipient,
    RecipientRule,
    TextRule,
    Wording,
    date_text,
    hr_users,
    users_of,
)

KIND_NAMES: Final = {"onboarding": "Onboarding", "offboarding": "Offboarding"}
# How many overdue tasks a reminder names before it says how many more there are.
NAMED_TASKS: Final = 3


def _checklist_link(payload: Mapping[str, Any]) -> str:
    return f"/app/onboarding/{payload['checklist_id']}"


def _tasks_text(count: int) -> str:
    return "1 task" if count == 1 else f"{count} tasks"


async def _admins(session: AsyncSession, except_employee: str | None) -> list[Recipient]:
    """Return every active admin, leaving out the person who acted."""
    query = select(User.id, User.email).where(User.role == Role.ADMIN, User.is_active)
    if except_employee:
        query = query.where(User.employee_id.is_distinct_from(uuid.UUID(except_employee)))
    rows = await session.execute(query.order_by(User.id))
    return [Recipient(user_id, email) for user_id, email in rows]


def _unique(groups: Iterable[list[Recipient]]) -> list[Recipient]:
    """Join lists of recipients, keeping each user once, in a stable order."""
    seen: dict[uuid.UUID, Recipient] = {}
    for group in groups:
        for recipient in group:
            seen.setdefault(recipient.user_id, recipient)
    return sorted(seen.values(), key=lambda recipient: recipient.user_id)


async def _hire_audience(session: AsyncSession, payload: Mapping[str, Any]) -> list[Recipient]:
    """The hiring manager, the new person's manager, and HR but whoever hired."""
    managers = await users_of(
        session, [payload.get("hiring_manager_id"), payload.get("manager_id")]
    )
    return _unique([managers, await hr_users(session, payload.get("actor_id"))])


async def _checklist_audience(session: AsyncSession, payload: Mapping[str, Any]) -> list[Recipient]:
    """The owner of some of the new checklist's tasks that the event counts, but its maker."""
    actor = payload.get("actor_id")
    match payload["audience"]:
        case "person":
            if payload["assignee_id"] == actor:
                return []
            return await users_of(session, [payload["assignee_id"]])
        case "it":
            return await _admins(session, actor)
        case _:
            return await hr_users(session, actor)


async def _overdue_audience(session: AsyncSession, payload: Mapping[str, Any]) -> list[Recipient]:
    """The owners of the overdue tasks: the named people, and the groups' users."""
    tasks = payload["tasks"]
    named = await users_of(session, [task["assignee_id"] for task in tasks])
    groups: list[list[Recipient]] = [named]
    unassigned = {task["owner_role"] for task in tasks if not task["assignee_id"]}
    if unassigned & {"hr", "manager"}:
        groups.append(await hr_users(session, None))
    if "it" in unassigned:
        groups.append(await _admins(session, None))
    return _unique(groups)


def _hired(payload: Mapping[str, Any]) -> Wording:
    return Wording(
        title=f"{payload['employee_name']} joins {payload['department_name']} on "
        f"{date_text(payload['start_date'])}",
        body=f"{payload['employee_name']} was hired for {payload['job_title']}.",
        link=f"/app/recruiting/jobs/{payload['requisition_id']}"
        f"?application={payload['application_id']}",
    )


def _checklist_created(payload: Mapping[str, Any]) -> Wording:
    kind = KIND_NAMES[payload["kind"]]
    return Wording(
        title=f"{kind} for {payload['employee_name']}: {_tasks_text(payload['tasks'])} for you",
        body=f"The first is due {date_text(payload['first_due'])}.",
        link=_checklist_link(payload),
    )


def _task_overdue(payload: Mapping[str, Any]) -> Wording:
    tasks = payload["tasks"]
    verb = "is" if len(tasks) == 1 else "are"
    named = ", ".join(
        f"{task['title']} (due {date_text(task['due_on'])})" for task in tasks[:NAMED_TASKS]
    )
    more = len(tasks) - NAMED_TASKS
    return Wording(
        title=f"{_tasks_text(len(tasks))} for {payload['employee_name']}'s {payload['kind']} "
        f"{verb} overdue",
        body=named + (f", and {more} more." if more > 0 else "."),
        link=_checklist_link(payload),
    )


RECIPIENTS: Final[Mapping[Topic, RecipientRule]] = {
    Topic.APPLICATION_HIRED: _hire_audience,
    Topic.CHECKLIST_CREATED: _checklist_audience,
    Topic.CHECKLIST_TASK_OVERDUE: _overdue_audience,
}
TEXTS: Final[Mapping[Topic, TextRule]] = {
    Topic.APPLICATION_HIRED: _hired,
    Topic.CHECKLIST_CREATED: _checklist_created,
    Topic.CHECKLIST_TASK_OVERDUE: _task_overdue,
}
