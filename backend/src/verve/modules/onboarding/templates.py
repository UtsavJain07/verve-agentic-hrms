"""Checklist templates and their tasks, which HR and admins edit.

A new checklist copies the tasks of every active template of its kind that matches the person, so
changing a template never changes a checklist already made. Templates are turned off rather than
deleted; their tasks may be removed.
"""

import uuid
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

from sqlalchemy import case, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from verve.core.errors import NotFound, ProblemFieldError, ValidationFailed
from verve.core.etag import check_version
from verve.modules.audit import service as audit
from verve.modules.onboarding.checklists import specificity
from verve.modules.onboarding.errors import TemplateExists, TemplateInvalid
from verve.modules.onboarding.models import (
    ChecklistKind,
    ChecklistTemplateRow,
    OwnerRole,
    TaskAction,
    TemplateTaskRow,
)
from verve.modules.onboarding.schemas import (
    ChecklistTemplate,
    ChecklistTemplateCreate,
    ChecklistTemplateUpdate,
    TemplateTask,
    TemplateTaskCreate,
    TemplateTaskUpdate,
)
from verve.modules.org.models import Department
from verve.modules.org.schemas import DepartmentRef

MIN_OFFSET: Final = -90
MAX_OFFSET: Final = 180


@dataclass(frozen=True, slots=True)
class TaskShape:
    """What a template's task would be after a change, as its template's rules see it.

    Attributes:
        owner_role: Who does it.
        due_offset_days: Days from the anchor date to the due date.
        action: What the system does itself, if anything.
        task_id: The task, when it exists already.
    """

    owner_role: OwnerRole
    due_offset_days: int
    action: TaskAction | None
    task_id: uuid.UUID | None = None


async def list_templates(session: AsyncSession) -> list[ChecklistTemplate]:
    """Return every template with its tasks: onboarding first, company-wide ones before the rest.

    Args:
        session: An HR or admin session.

    Returns:
        The templates, active or not.
    """
    template = ChecklistTemplateRow
    rows = (
        await session.scalars(
            select(template).order_by(
                case((template.kind == ChecklistKind.ONBOARDING, 0), else_=1),
                specificity(),
                template.name,
                template.id,
            )
        )
    ).all()
    return await _templates(session, rows)


async def create_template(
    session: AsyncSession, body: ChecklistTemplateCreate
) -> ChecklistTemplate:
    """Add a template, with no tasks yet.

    Args:
        session: An HR or admin session.
        body: Its kind, name, and the department and employment type it is for.

    Returns:
        The template.

    Raises:
        ValidationFailed: If the department does not exist.
        TemplateExists: If a template already covers its kind, department and employment type.
    """
    if body.department_id is not None and await session.get(Department, body.department_id) is None:
        raise ValidationFailed(
            "There is no such department.",
            errors=[ProblemFieldError(pointer="/body/department_id", detail="Unknown department.")],
        )
    taken = await session.scalar(
        select(ChecklistTemplateRow.name).where(
            ChecklistTemplateRow.kind == body.kind,
            ChecklistTemplateRow.department_id.is_not_distinct_from(body.department_id),
            ChecklistTemplateRow.employment_type.is_not_distinct_from(body.employment_type),
        )
    )
    if taken is not None:
        raise TemplateExists(f"{taken} already covers this kind, department and employment type.")
    template = ChecklistTemplateRow(
        kind=body.kind,
        name=body.name,
        department_id=body.department_id,
        employment_type=body.employment_type,
        active=True,
    )
    session.add(template)
    await session.flush()
    await audit.record(
        session,
        action="checklist_template.created",
        entity_type="checklist_template",
        entity_id=template.id,
        after={
            "kind": template.kind,
            "name": template.name,
            "department_id": template.department_id,
            "employment_type": template.employment_type,
        },
    )
    return (await _templates(session, [template]))[0]


async def update_template(
    session: AsyncSession,
    template_id: uuid.UUID,
    body: ChecklistTemplateUpdate,
    expected: frozenset[int],
) -> ChecklistTemplate:
    """Rename a template, or turn it off or on again.

    Args:
        session: An HR or admin session.
        template_id: The template.
        body: The changes.
        expected: The versions named by `If-Match`.

    Returns:
        The template.

    Raises:
        NotFound: If there is no such template.
        PreconditionFailed: If it changed since it was read.
    """
    template = await _template(session, template_id)
    check_version(expected, template.version)
    changes = body.model_dump(exclude_unset=True)
    before = {field: getattr(template, field) for field in changes}
    for field, value in changes.items():
        setattr(template, field, value)
    await session.flush()
    if changes:
        await audit.record(
            session,
            action="checklist_template.updated",
            entity_type="checklist_template",
            entity_id=template.id,
            before=before,
            after=changes,
        )
    return (await _templates(session, [template]))[0]


async def add_task(
    session: AsyncSession, template_id: uuid.UUID, body: TemplateTaskCreate
) -> TemplateTask:
    """Add a task to a template.

    Args:
        session: An HR or admin session.
        template_id: The template.
        body: The task.

    Returns:
        The task.

    Raises:
        NotFound: If there is no such template.
        TemplateInvalid: If the offset is outside -90 to 180 days, or the task revokes access in
            an onboarding template, in a template that already has such a task, or with an owner
            other than `it`.
    """
    template = await _template(session, template_id)
    await _check_task(
        session, template, TaskShape(body.owner_role, body.due_offset_days, body.action)
    )
    sort_order = body.sort_order
    if sort_order is None:
        last = await session.scalar(
            select(func.max(TemplateTaskRow.sort_order)).where(
                TemplateTaskRow.template_id == template.id
            )
        )
        sort_order = 0 if last is None else last + 1
    task = TemplateTaskRow(
        template_id=template.id,
        title=body.title,
        description=body.description,
        owner_role=body.owner_role,
        due_offset_days=body.due_offset_days,
        action=body.action,
        sort_order=sort_order,
    )
    session.add(task)
    await session.flush()
    await audit.record(
        session,
        action="checklist_template.updated",
        entity_type="checklist_template",
        entity_id=template.id,
        after={"task_added": task.title, "task_id": task.id},
    )
    return to_template_task(task)


async def update_task(
    session: AsyncSession,
    template_task_id: uuid.UUID,
    body: TemplateTaskUpdate,
    expected: frozenset[int],
) -> TemplateTask:
    """Change a template's task; checklists already made keep their copies.

    Args:
        session: An HR or admin session.
        template_task_id: The template's task.
        body: The changes.
        expected: The versions named by `If-Match`.

    Returns:
        The task.

    Raises:
        NotFound: If there is no such task.
        TemplateInvalid: As for `add_task`.
        PreconditionFailed: If it changed since it was read.
    """
    task = await _template_task(session, template_task_id)
    check_version(expected, task.version)
    changes = body.model_dump(exclude_unset=True)
    template = await _template(session, task.template_id)
    await _check_task(
        session,
        template,
        TaskShape(
            owner_role=changes.get("owner_role", task.owner_role),
            due_offset_days=changes.get("due_offset_days", task.due_offset_days),
            action=changes.get("action", task.action),
            task_id=task.id,
        ),
    )
    before = {field: getattr(task, field) for field in changes}
    for field, value in changes.items():
        setattr(task, field, value)
    await session.flush()
    if changes:
        await audit.record(
            session,
            action="checklist_template.updated",
            entity_type="checklist_template",
            entity_id=template.id,
            before={"task_id": task.id, **before},
            after={"task_id": task.id, **changes},
        )
    return to_template_task(task)


async def remove_task(session: AsyncSession, template_task_id: uuid.UUID) -> None:
    """Remove a task from its template; checklists already made keep their copies.

    Args:
        session: An HR or admin session.
        template_task_id: The template's task.

    Raises:
        NotFound: If there is no such task.
    """
    task = await _template_task(session, template_task_id)
    await session.delete(task)
    await session.flush()
    await audit.record(
        session,
        action="checklist_template.updated",
        entity_type="checklist_template",
        entity_id=task.template_id,
        before={"task_removed": task.title, "task_id": task.id},
    )


def to_template_task(task: TemplateTaskRow) -> TemplateTask:
    """Build the response of a template's task."""
    return TemplateTask(
        id=task.id,
        template_id=task.template_id,
        title=task.title,
        description=task.description,
        owner_role=task.owner_role,
        due_offset_days=task.due_offset_days,
        action=task.action,
        sort_order=task.sort_order,
        version=task.version,
    )


async def _templates(
    session: AsyncSession, templates: Sequence[ChecklistTemplateRow]
) -> list[ChecklistTemplate]:
    """Build the responses of `templates`, with their tasks and departments."""
    ids = [template.id for template in templates]
    tasks: defaultdict[uuid.UUID, list[TemplateTask]] = defaultdict(list)
    if ids:
        for task in await session.scalars(
            select(TemplateTaskRow)
            .where(TemplateTaskRow.template_id.in_(ids))
            .order_by(TemplateTaskRow.sort_order, TemplateTaskRow.id)
        ):
            tasks[task.template_id].append(to_template_task(task))
    wanted = {template.department_id for template in templates} - {None}
    departments = {
        department.id: DepartmentRef(id=department.id, name=department.name, hue=department.hue)
        for department in (
            await session.scalars(select(Department).where(Department.id.in_(wanted)))
            if wanted
            else []
        )
    }
    return [
        ChecklistTemplate(
            id=template.id,
            kind=template.kind,
            name=template.name,
            department=(
                None if template.department_id is None else departments[template.department_id]
            ),
            employment_type=template.employment_type,
            active=template.active,
            tasks=tasks.get(template.id, []),
            version=template.version,
        )
        for template in templates
    ]


async def _template(session: AsyncSession, template_id: uuid.UUID) -> ChecklistTemplateRow:
    template = await session.scalar(
        select(ChecklistTemplateRow).where(ChecklistTemplateRow.id == template_id).with_for_update()
    )
    if template is None:
        raise NotFound("There is no such template.")
    return template


async def _template_task(session: AsyncSession, template_task_id: uuid.UUID) -> TemplateTaskRow:
    task = await session.scalar(
        select(TemplateTaskRow).where(TemplateTaskRow.id == template_task_id).with_for_update()
    )
    if task is None:
        raise NotFound("There is no such template task.")
    return task


async def _check_task(
    session: AsyncSession, template: ChecklistTemplateRow, task: TaskShape
) -> None:
    """Raise `TemplateInvalid` unless the task, as it would be, keeps the template's rules."""
    problems: list[ProblemFieldError] = []
    if not MIN_OFFSET <= task.due_offset_days <= MAX_OFFSET:
        problems.append(
            ProblemFieldError(
                pointer="/body/due_offset_days",
                detail=f"A task is due {MIN_OFFSET} to {MAX_OFFSET} days from the anchor date.",
            )
        )
    if task.action is TaskAction.REVOKE_ACCESS:
        if template.kind is not ChecklistKind.OFFBOARDING:
            problems.append(
                ProblemFieldError(
                    pointer="/body/action",
                    detail="Only an offboarding template turns a sign-in off.",
                )
            )
        if task.owner_role is not OwnerRole.IT:
            problems.append(
                ProblemFieldError(
                    pointer="/body/owner_role", detail="IT owns the task that turns a sign-in off."
                )
            )
        other = await session.scalar(
            select(TemplateTaskRow.id).where(
                TemplateTaskRow.template_id == template.id,
                TemplateTaskRow.action == TaskAction.REVOKE_ACCESS,
                TemplateTaskRow.id.is_distinct_from(task.task_id),
            )
        )
        if other is not None:
            problems.append(
                ProblemFieldError(
                    pointer="/body/action",
                    detail="The template already has a task that turns the sign-in off.",
                )
            )
    if problems:
        raise TemplateInvalid("The task breaks a rule of its template.", errors=problems)
