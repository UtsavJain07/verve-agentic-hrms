"""Checklists: started for the people who join or leave, their status, and access revocation.

A new checklist copies the tasks of every active template of its kind that matches the person:
the company-wide template first, then the department's, then the employment type's, then the one
for both, each in its own order. A checklist has at most one task the system completes itself
(turning a leaver's sign-in off); a later one is dropped. When no template matches, or the matching
templates have no tasks, no checklist is made.

Each task gets its owner when the checklist is made: the person for their own tasks, their manager
for a manager's task (the HR group when they have none), and nobody for HR's and IT's tasks, which
are their group's (HR, or the admins for IT).
"""

import uuid
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any, Final

from sqlalchemy import ColumnElement, and_, case, exists, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from verve.core.db import session_clock
from verve.core.rls import session_context, system_role
from verve.modules.audit import service as audit
from verve.modules.events.models import Topic
from verve.modules.events.service import Aggregate, record_event
from verve.modules.onboarding.models import (
    ChecklistKind,
    ChecklistRow,
    ChecklistStatus,
    ChecklistTaskRow,
    ChecklistTemplateRow,
    OwnerRole,
    TaskAction,
    TaskStatus,
    TemplateTaskRow,
)
from verve.modules.org.cards import full_name
from verve.modules.org.models import Employee as EmployeeRow
from verve.modules.org.models import EmploymentType

REVOKED_NOTE: Final = "Sign-in turned off after the last working day."


@dataclass(frozen=True, slots=True)
class Plan:
    """What a new checklist would hold.

    Attributes:
        templates: The names of the matching templates, in the order their tasks come.
        tasks: The template tasks it would copy, in order.
    """

    templates: list[str]
    tasks: list[TemplateTaskRow]


def specificity() -> ColumnElement[int]:
    """Rank a template: company-wide, then a department's, then a type's, then both."""
    template = ChecklistTemplateRow
    return case(
        (and_(template.department_id.is_(None), template.employment_type.is_(None)), 0),
        (template.employment_type.is_(None), 1),
        (template.department_id.is_(None), 2),
        else_=3,
    )


async def plan_checklist(
    session: AsyncSession,
    kind: ChecklistKind,
    department_id: uuid.UUID,
    employment_type: EmploymentType,
) -> Plan:
    """Return the templates and tasks a new checklist of `kind` would take for such a person.

    Args:
        session: An HR, admin or system session.
        kind: Onboarding or offboarding.
        department_id: The person's department.
        employment_type: How the person is employed.

    Returns:
        The plan; empty when no active template matches.
    """
    template = ChecklistTemplateRow
    rows = (
        await session.execute(
            select(template.name, TemplateTaskRow)
            .outerjoin(TemplateTaskRow, TemplateTaskRow.template_id == template.id)
            .where(
                template.kind == kind,
                template.active,
                or_(template.department_id.is_(None), template.department_id == department_id),
                or_(
                    template.employment_type.is_(None),
                    template.employment_type == employment_type,
                ),
            )
            .order_by(specificity(), TemplateTaskRow.sort_order, TemplateTaskRow.id)
        )
    ).all()
    names: list[str] = []
    tasks: list[TemplateTaskRow] = []
    revokes_access = False
    for row in rows:
        # A template without tasks comes once, with no task (an outer join).
        name: str = row[0]
        task: TemplateTaskRow | None = row[1]
        if name not in names:
            names.append(name)
        if task is None:
            continue
        if task.action is TaskAction.REVOKE_ACCESS:
            if revokes_access:
                continue
            revokes_access = True
        tasks.append(task)
    return Plan(templates=names, tasks=tasks)


async def start_onboarding(
    session: AsyncSession, employee: EmployeeRow, *, application_id: uuid.UUID | None
) -> ChecklistRow | None:
    """Start a new employee's onboarding checklist from the matching templates, if any match.

    Args:
        session: The session that created the employee: HR's or an admin's.
        employee: The new employee.
        application_id: The application they were hired from, for a hire.

    Returns:
        The checklist, or `None` when no template matched.
    """
    return await _start(
        session, employee, ChecklistKind.ONBOARDING, employee.join_date, application_id
    )


async def start_offboarding(
    session: AsyncSession, employee: EmployeeRow, *, last_day: date
) -> ChecklistRow | None:
    """Start a leaver's offboarding checklist from the matching templates, if any match.

    Their active onboarding checklist, if they still have one, is cancelled first.

    Args:
        session: The session that recorded the exit: HR's or an admin's.
        employee: The leaver.
        last_day: Their last working day, which the due dates count from.

    Returns:
        The checklist, or `None` when no template matched.
    """
    onboarding = await session.scalar(
        select(ChecklistRow)
        .where(
            ChecklistRow.employee_id == employee.id,
            ChecklistRow.kind == ChecklistKind.ONBOARDING,
            ChecklistRow.status == ChecklistStatus.ACTIVE,
        )
        .with_for_update()
    )
    if onboarding is not None:
        onboarding.status = ChecklistStatus.CANCELLED
        await session.flush()
        await audit.record(
            session,
            action="checklist.cancelled",
            entity_type="checklist",
            entity_id=onboarding.id,
            before={"status": ChecklistStatus.ACTIVE},
            after={"status": ChecklistStatus.CANCELLED},
        )
    return await _start(session, employee, ChecklistKind.OFFBOARDING, last_day, None)


async def access_revoked(session: AsyncSession, employee_id: uuid.UUID) -> None:
    """Complete the leaver's open revoke-access task now that their sign-in is off.

    The system completes it (nobody is named as having done it), and the checklist completes
    when nothing is left open. Without an active offboarding checklist, nothing changes.

    Args:
        session: The session that turned the sign-in off.
        employee_id: The leaver.
    """
    async with system_role(session):
        task = await session.scalar(
            select(ChecklistTaskRow)
            .join(ChecklistRow, ChecklistRow.id == ChecklistTaskRow.checklist_id)
            .where(
                ChecklistRow.employee_id == employee_id,
                ChecklistRow.kind == ChecklistKind.OFFBOARDING,
                ChecklistRow.status == ChecklistStatus.ACTIVE,
                ChecklistTaskRow.action == TaskAction.REVOKE_ACCESS,
                ChecklistTaskRow.status == TaskStatus.OPEN,
            )
            .with_for_update(of=ChecklistTaskRow)
        )
        if task is None:
            return
        task.status = TaskStatus.DONE
        task.done_by = None
        task.done_at = session_clock(session).now()
        task.note = REVOKED_NOTE
        await session.flush()
        await audit.record(
            session,
            action="checklist_task.completed",
            entity_type="checklist_task",
            entity_id=task.id,
            before={"status": TaskStatus.OPEN},
            after={"status": TaskStatus.DONE, "note": REVOKED_NOTE},
        )
        await settle(session, task.checklist_id)


async def settle(session: AsyncSession, checklist_id: uuid.UUID) -> None:
    """Complete a checklist whose tasks are all closed, or make it active again when one opens.

    A cancelled checklist stays cancelled. The status follows the tasks, so the change is made
    as the system: the person who closed a task may not change the checklist itself.

    Args:
        session: The session that changed one of the checklist's tasks.
        checklist_id: The checklist.
    """
    async with system_role(session):
        checklist = await session.scalar(
            select(ChecklistRow)
            .where(ChecklistRow.id == checklist_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if checklist is None or checklist.status is ChecklistStatus.CANCELLED:
            return
        still_open = await session.scalar(
            select(
                exists().where(
                    ChecklistTaskRow.checklist_id == checklist_id,
                    ChecklistTaskRow.status == TaskStatus.OPEN,
                )
            )
        )
        if checklist.status is ChecklistStatus.ACTIVE and not still_open:
            checklist.status = ChecklistStatus.COMPLETED
            checklist.completed_at = session_clock(session).now()
        elif checklist.status is ChecklistStatus.COMPLETED and still_open:
            checklist.status = ChecklistStatus.ACTIVE
            checklist.completed_at = None
        await session.flush()


def assignee_for(owner_role: OwnerRole, employee: EmployeeRow) -> uuid.UUID | None:
    """Return who does a task of `owner_role` for `employee`; `None` means the owner's group."""
    match owner_role:
        case OwnerRole.EMPLOYEE:
            return employee.id
        case OwnerRole.MANAGER:
            # Without a manager, the task is the HR group's.
            return employee.manager_id
        case _:
            return None


async def _start(
    session: AsyncSession,
    employee: EmployeeRow,
    kind: ChecklistKind,
    anchor: date,
    application_id: uuid.UUID | None,
) -> ChecklistRow | None:
    """Make a checklist of `kind` for `employee` from the matching templates, if any."""
    plan = await plan_checklist(session, kind, employee.department_id, employee.employment_type)
    if not plan.tasks:
        return None
    context = session_context(session)
    actor = None if context is None else context.principal
    checklist = ChecklistRow(
        kind=kind,
        employee_id=employee.id,
        anchor_date=anchor,
        status=ChecklistStatus.ACTIVE,
        application_id=application_id,
        created_by=None if actor is None else actor.user_id,
        completed_at=None,
    )
    session.add(checklist)
    await session.flush()
    tasks = [
        ChecklistTaskRow(
            checklist_id=checklist.id,
            template_task_id=task.id,
            title=task.title,
            description=task.description,
            owner_role=task.owner_role,
            assignee_id=assignee_for(task.owner_role, employee),
            due_on=anchor + timedelta(days=task.due_offset_days),
            action=task.action,
            status=TaskStatus.OPEN,
            done_by=None,
            done_at=None,
            note=None,
            reminded_on=None,
            sort_order=position,
        )
        for position, task in enumerate(plan.tasks)
    ]
    session.add_all(tasks)
    await session.flush()
    await audit.record(
        session,
        action="checklist.created",
        entity_type="checklist",
        entity_id=checklist.id,
        after={
            "kind": kind,
            "employee_id": employee.id,
            "anchor_date": anchor,
            "tasks": len(tasks),
            "templates": plan.templates,
        },
    )
    await _announce(
        session, checklist, employee, tasks, None if actor is None else actor.employee_id
    )
    return checklist


async def _announce(
    session: AsyncSession,
    checklist: ChecklistRow,
    employee: EmployeeRow,
    tasks: Sequence[ChecklistTaskRow],
    actor_id: uuid.UUID | None,
) -> None:
    """Tell each owner of the new checklist's tasks how many are theirs.

    One event goes to each audience (a named person, the HR group, the admins for IT), so each
    reads their own count. A joiner hears nothing yet: their sign-in has no password.
    """
    counts: Counter[tuple[str, uuid.UUID | None]] = Counter()
    first_due: dict[tuple[str, uuid.UUID | None], date] = {}
    for task in tasks:
        if task.assignee_id is not None:
            audience: tuple[str, uuid.UUID | None] = ("person", task.assignee_id)
        elif task.owner_role is OwnerRole.IT:
            audience = ("it", None)
        else:
            audience = ("hr", None)
        counts[audience] += 1
        first_due[audience] = min(first_due.get(audience, task.due_on), task.due_on)
    joiner = checklist.kind is ChecklistKind.ONBOARDING
    for audience, count in sorted(counts.items(), key=lambda item: (item[0][0], str(item[0][1]))):
        group, assignee_id = audience
        if joiner and assignee_id == employee.id:
            continue
        payload: dict[str, Any] = {
            "checklist_id": checklist.id,
            "kind": checklist.kind,
            "employee_id": employee.id,
            "employee_name": full_name(employee.first_name, employee.last_name),
            "anchor_date": checklist.anchor_date,
            "audience": group,
            "assignee_id": assignee_id,
            "tasks": count,
            "first_due": first_due[audience],
            "actor_id": actor_id,
        }
        await record_event(
            session, Topic.CHECKLIST_CREATED, Aggregate("checklist", checklist.id), payload
        )
