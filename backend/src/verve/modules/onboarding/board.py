"""Reads of checklists: the onboarding board, one checklist with its tasks, and your own tasks.

Row-level security decides which checklists a caller sees: their own, those of the people below
them in the reporting line, and every one for HR and admins. A task is visible with its checklist.
"""

import uuid
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Final

from sqlalchemy import ColumnElement, and_, or_, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from verve.core.db import session_clock
from verve.core.errors import NotFound
from verve.core.pagination import decode_cursor, key_date, key_uuid, page_of
from verve.core.schemas import UserRef
from verve.core.security import Principal, Role
from verve.modules.onboarding.models import (
    ChecklistKind,
    ChecklistRow,
    ChecklistStatus,
    ChecklistTaskRow,
    OwnerRole,
    TaskStatus,
)
from verve.modules.onboarding.schemas import Checklist, ChecklistCard, ChecklistTask
from verve.modules.org.cards import load_cards
from verve.modules.org.models import Employee as EmployeeRow
from verve.modules.org.schemas import EmployeeCard
from verve.modules.payroll.users import ref_of, user_refs

# HR and admins act on every task; the groups that own tasks are made of them.
PEOPLE_ADMINS: Final = frozenset({Role.HR, Role.ADMIN})
LISTING: Final = "checklists"


@dataclass(frozen=True, slots=True)
class ChecklistFilters:
    """Filters of the onboarding board; `None` means "any".

    Attributes:
        kind: Only onboarding, or only offboarding, checklists.
        status: Only this status. Without it, only active checklists.
        department_id: Only the checklists of people in this department.
    """

    kind: ChecklistKind | None = None
    status: ChecklistStatus | None = None
    department_id: uuid.UUID | None = None

    def conditions(self) -> list[ColumnElement[bool]]:
        """Return the SQL conditions of the filters; the query joins the person's row."""
        conditions = [ChecklistRow.status == (self.status or ChecklistStatus.ACTIVE)]
        if self.kind is not None:
            conditions.append(ChecklistRow.kind == self.kind)
        if self.department_id is not None:
            conditions.append(EmployeeRow.department_id == self.department_id)
        return conditions


@dataclass(frozen=True, slots=True)
class Details:
    """What turns checklist rows into cards: their tasks, the people and users they name."""

    tasks: Mapping[uuid.UUID, list[ChecklistTaskRow]]
    cards: Mapping[uuid.UUID, EmployeeCard]
    refs: Mapping[uuid.UUID, UserRef]
    today: date


def may_act(principal: Principal, task: ChecklistTaskRow) -> bool:
    """Return whether `principal` may complete or reopen `task`, whatever its state.

    The assignee may; a group task belongs to HR (or the admins for IT), and HR and admins may
    act on every task, so no other check is needed for a group.
    """
    if principal.role in PEOPLE_ADMINS:
        return True
    return principal.employee_id is not None and task.assignee_id == principal.employee_id


def can_complete(principal: Principal, task: ChecklistTaskRow, checklist: ChecklistRow) -> bool:
    """Return whether `principal` may complete the open `task`, or reopen it once closed."""
    if task.action is not None or checklist.status is ChecklistStatus.CANCELLED:
        return False
    return may_act(principal, task)


def can_skip(principal: Principal, task: ChecklistTaskRow, checklist: ChecklistRow) -> bool:
    """Return whether `principal` may skip `task`: HR and admins skip open tasks done by hand."""
    return (
        principal.role in PEOPLE_ADMINS
        and task.status is TaskStatus.OPEN
        and task.action is None
        and checklist.status is ChecklistStatus.ACTIVE
    )


def is_overdue(task: ChecklistTaskRow, today: date) -> bool:
    """Return whether `task` is open past its due date."""
    return task.status is TaskStatus.OPEN and task.due_on < today


async def list_checklists(
    session: AsyncSession,
    principal: Principal,
    filters: ChecklistFilters,
    *,
    cursor: str | None,
    limit: int,
) -> tuple[list[ChecklistCard], str | None]:
    """Return one page of the board, earliest anchor date first.

    Args:
        session: The signed-in user's session.
        principal: The caller, who decides each next task's `can_complete`.
        filters: Which checklists to list.
        cursor: The `next_cursor` of the previous page, if any.
        limit: The page size.

    Returns:
        The cards and the next page's cursor.
    """
    query = (
        select(ChecklistRow)
        .join(EmployeeRow, EmployeeRow.id == ChecklistRow.employee_id)
        .where(*filters.conditions())
    )
    if cursor is not None:
        after_date, after_id = decode_cursor(cursor, LISTING, [key_date, key_uuid])
        query = query.where(
            tuple_(ChecklistRow.anchor_date, ChecklistRow.id) > tuple_(after_date, after_id)
        )
    rows = (
        await session.scalars(
            query.order_by(ChecklistRow.anchor_date, ChecklistRow.id).limit(limit + 1)
        )
    ).all()
    page, next_cursor = page_of(rows, limit, LISTING, lambda row: [row.anchor_date, row.id])
    details = await load_details(session, page)
    return [to_card(principal, checklist, details) for checklist in page], next_cursor


async def get_checklist(
    session: AsyncSession, principal: Principal, checklist_id: uuid.UUID
) -> Checklist:
    """Return a checklist with all of its tasks, in order.

    Args:
        session: The signed-in user's session.
        principal: The caller, who decides each task's `can_complete` and `can_skip`.
        checklist_id: The checklist.

    Returns:
        The checklist.

    Raises:
        NotFound: If there is no such checklist, or the caller may not see it.
    """
    checklist = await session.scalar(select(ChecklistRow).where(ChecklistRow.id == checklist_id))
    if checklist is None:
        raise NotFound("There is no such checklist.")
    details = await load_details(session, [checklist])
    card = to_card(principal, checklist, details)
    return Checklist(
        **card.model_dump(),
        application_id=checklist.application_id,
        created_by=ref_of(details.refs, checklist.created_by),
        created_at=checklist.created_at,
        completed_at=checklist.completed_at,
        tasks=[
            to_task(principal, task, checklist, details)
            for task in details.tasks.get(checklist.id, [])
        ],
        version=checklist.version,
    )


async def get_task(
    session: AsyncSession, principal: Principal, task_id: uuid.UUID
) -> ChecklistTask:
    """Return one task as the caller sees it.

    Raises:
        NotFound: If there is no such task, or the caller may not see it.
    """
    row = (
        await session.execute(
            select(ChecklistTaskRow, ChecklistRow)
            .join(ChecklistRow, ChecklistRow.id == ChecklistTaskRow.checklist_id)
            .where(ChecklistTaskRow.id == task_id)
        )
    ).first()
    if row is None:
        raise NotFound("There is no such task.")
    task, checklist = row
    details = await _details_of(session, [checklist], [task])
    return to_task(principal, task, checklist, details)


async def list_my_tasks(
    session: AsyncSession, principal: Principal, *, status: TaskStatus
) -> list[ChecklistTask]:
    """Return the caller's tasks, earliest due date first, leaving out cancelled checklists.

    A task is the caller's when they are its assignee, or when it belongs to a group they are in:
    `hr` tasks for HR, `it` tasks for admins, and `manager` tasks for HR when the person has no
    manager.

    Args:
        session: The signed-in user's session.
        principal: The caller.
        status: Only tasks in this status.

    Returns:
        The tasks.
    """
    mine: list[ColumnElement[bool]] = []
    if principal.employee_id is not None:
        mine.append(ChecklistTaskRow.assignee_id == principal.employee_id)
    group_roles = {
        Role.HR: [OwnerRole.HR, OwnerRole.MANAGER],
        Role.ADMIN: [OwnerRole.IT],
    }.get(principal.role)
    if group_roles is not None:
        mine.append(
            and_(
                ChecklistTaskRow.assignee_id.is_(None), ChecklistTaskRow.owner_role.in_(group_roles)
            )
        )
    if not mine:
        return []
    rows = (
        await session.execute(
            select(ChecklistTaskRow, ChecklistRow)
            .join(ChecklistRow, ChecklistRow.id == ChecklistTaskRow.checklist_id)
            .where(
                or_(*mine),
                ChecklistTaskRow.status == status,
                ChecklistRow.status != ChecklistStatus.CANCELLED,
            )
            .order_by(ChecklistTaskRow.due_on, ChecklistTaskRow.sort_order, ChecklistTaskRow.id)
        )
    ).all()
    checklists = {checklist.id: checklist for _, checklist in rows}
    details = await _details_of(session, checklists.values(), [task for task, _ in rows])
    return [to_task(principal, task, checklist, details) for task, checklist in rows]


async def load_details(session: AsyncSession, checklists: Sequence[ChecklistRow]) -> Details:
    """Load the tasks of `checklists`, in order, with the people and users they name."""
    if not checklists:
        return Details(tasks={}, cards={}, refs={}, today=session_clock(session).today())
    tasks = (
        await session.scalars(
            select(ChecklistTaskRow)
            .where(ChecklistTaskRow.checklist_id.in_([checklist.id for checklist in checklists]))
            .order_by(ChecklistTaskRow.checklist_id, ChecklistTaskRow.sort_order)
        )
    ).all()
    return await _details_of(session, checklists, tasks)


async def _details_of(
    session: AsyncSession,
    checklists: Iterable[ChecklistRow],
    tasks: Iterable[ChecklistTaskRow],
) -> Details:
    checklists, tasks = list(checklists), list(tasks)
    by_checklist: defaultdict[uuid.UUID, list[ChecklistTaskRow]] = defaultdict(list)
    for task in tasks:
        by_checklist[task.checklist_id].append(task)
    people = {checklist.employee_id for checklist in checklists}
    people |= {task.assignee_id for task in tasks if task.assignee_id is not None}
    users = {checklist.created_by for checklist in checklists}
    users |= {task.done_by for task in tasks}
    return Details(
        tasks=by_checklist,
        cards=await load_cards(session, people),
        refs=await user_refs(session, users),
        today=session_clock(session).today(),
    )


def to_card(principal: Principal, checklist: ChecklistRow, details: Details) -> ChecklistCard:
    """Build the board's card of a checklist from its loaded details."""
    tasks = details.tasks.get(checklist.id, [])
    open_tasks = sorted(
        (task for task in tasks if task.status is TaskStatus.OPEN),
        key=lambda task: (task.due_on, task.sort_order),
    )
    return ChecklistCard(
        id=checklist.id,
        kind=checklist.kind,
        status=checklist.status,
        employee=details.cards[checklist.employee_id],
        anchor_date=checklist.anchor_date,
        done=len(tasks) - len(open_tasks),
        total=len(tasks),
        overdue=sum(1 for task in open_tasks if is_overdue(task, details.today)),
        next_task=to_task(principal, open_tasks[0], checklist, details) if open_tasks else None,
    )


def to_task(
    principal: Principal, task: ChecklistTaskRow, checklist: ChecklistRow, details: Details
) -> ChecklistTask:
    """Build the response of one task, with what `principal` may do with it."""
    return ChecklistTask(
        id=task.id,
        checklist_id=checklist.id,
        kind=checklist.kind,
        employee=details.cards[checklist.employee_id],
        title=task.title,
        description=task.description,
        owner_role=task.owner_role,
        assignee=None if task.assignee_id is None else details.cards.get(task.assignee_id),
        due_on=task.due_on,
        overdue=is_overdue(task, details.today),
        action=task.action,
        status=task.status,
        done_by=ref_of(details.refs, task.done_by),
        done_at=task.done_at,
        note=task.note,
        sort_order=task.sort_order,
        can_complete=can_complete(principal, task, checklist),
        can_skip=can_skip(principal, task, checklist),
        version=task.version,
    )
