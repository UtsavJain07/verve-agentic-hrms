"""Completing, reopening and skipping the tasks of a checklist.

A task's assignee acts on it; a group task (no assignee) is for its group: HR for `hr` tasks, the
admins for `it` tasks. HR and admins act on any task. Closing the last open task completes the
checklist, and reopening a task of a completed checklist makes it active again. Nobody acts by
hand on a task the system completes itself, nor on the tasks of a cancelled checklist.
"""

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from verve.core.db import session_clock
from verve.core.errors import NotFound
from verve.core.etag import check_version
from verve.core.security import Principal
from verve.modules.audit import service as audit
from verve.modules.onboarding.board import PEOPLE_ADMINS, get_task, may_act
from verve.modules.onboarding.checklists import settle
from verve.modules.onboarding.errors import NotYourTask, TaskState
from verve.modules.onboarding.models import (
    ChecklistRow,
    ChecklistStatus,
    ChecklistTaskRow,
    TaskStatus,
)
from verve.modules.onboarding.schemas import ChecklistTask, TaskComplete, TaskSkip


async def complete_task(
    session: AsyncSession,
    principal: Principal,
    task_id: uuid.UUID,
    body: TaskComplete,
    expected: frozenset[int],
) -> ChecklistTask:
    """Mark an open task done.

    Args:
        session: The signed-in user's session.
        principal: Who completes it.
        task_id: The task.
        body: An optional note.
        expected: The versions named by `If-Match`.

    Returns:
        The task, now done.

    Raises:
        NotFound: If there is no such task, or the caller may not see it.
        NotYourTask: If the caller is not its assignee, in its group, in HR or an admin.
        TaskState: If it is not open, or the system completes it itself.
        PreconditionFailed: If it changed since it was read.
    """
    task, checklist = await _visible(session, task_id)
    if not may_act(principal, task):
        raise NotYourTask("Only the task's assignee, HR and admins complete this task.")
    await _lock(session, task)
    _check_by_hand(task, checklist)
    check_version(expected, task.version)
    if task.status is not TaskStatus.OPEN or checklist.status is not ChecklistStatus.ACTIVE:
        raise TaskState("Only an open task of an active checklist can be completed.")
    task.status = TaskStatus.DONE
    task.done_by = principal.user_id
    task.done_at = session_clock(session).now()
    task.note = body.note
    await session.flush()
    await audit.record(
        session,
        action="checklist_task.completed",
        entity_type="checklist_task",
        entity_id=task.id,
        before={"status": TaskStatus.OPEN},
        after={"status": TaskStatus.DONE, "note": body.note},
    )
    await settle(session, checklist.id)
    return await get_task(session, principal, task.id)


async def reopen_task(
    session: AsyncSession, principal: Principal, task_id: uuid.UUID, expected: frozenset[int]
) -> ChecklistTask:
    """Open a done or skipped task again.

    Args:
        session: The signed-in user's session.
        principal: Who reopens it.
        task_id: The task.
        expected: The versions named by `If-Match`.

    Returns:
        The task, open again.

    Raises:
        NotFound: If there is no such task, or the caller may not see it.
        NotYourTask: If the caller is not its assignee, in its group, in HR or an admin.
        TaskState: If it is open, its checklist was cancelled, or the system completed it.
        PreconditionFailed: If it changed since it was read.
    """
    task, checklist = await _visible(session, task_id)
    if not may_act(principal, task):
        raise NotYourTask("Only the task's assignee, HR and admins reopen this task.")
    await _lock(session, task)
    _check_by_hand(task, checklist)
    check_version(expected, task.version)
    if task.status is TaskStatus.OPEN:
        raise TaskState("This task is open already.")
    before = {"status": task.status, "note": task.note}
    task.status = TaskStatus.OPEN
    task.done_by = None
    task.done_at = None
    task.note = None
    await session.flush()
    await audit.record(
        session,
        action="checklist_task.reopened",
        entity_type="checklist_task",
        entity_id=task.id,
        before=before,
        after={"status": TaskStatus.OPEN},
    )
    await settle(session, checklist.id)
    return await get_task(session, principal, task.id)


async def skip_task(
    session: AsyncSession,
    principal: Principal,
    task_id: uuid.UUID,
    body: TaskSkip,
    expected: frozenset[int],
) -> ChecklistTask:
    """Skip an open task that does not apply (HR and admins), with a note saying why.

    Args:
        session: The signed-in user's session.
        principal: Who skips it.
        task_id: The task.
        body: Why it is skipped.
        expected: The versions named by `If-Match`.

    Returns:
        The task, now skipped.

    Raises:
        NotFound: If there is no such task, or the caller may not see it.
        NotYourTask: If the caller is not in HR or an admin.
        TaskState: If it is not open, or the system completes it itself.
        PreconditionFailed: If it changed since it was read.
    """
    task, checklist = await _visible(session, task_id)
    if principal.role not in PEOPLE_ADMINS:
        raise NotYourTask("Only HR and admins skip tasks.")
    await _lock(session, task)
    _check_by_hand(task, checklist)
    check_version(expected, task.version)
    if task.status is not TaskStatus.OPEN or checklist.status is not ChecklistStatus.ACTIVE:
        raise TaskState("Only an open task of an active checklist can be skipped.")
    task.status = TaskStatus.SKIPPED
    task.done_by = principal.user_id
    task.done_at = session_clock(session).now()
    task.note = body.note
    await session.flush()
    await audit.record(
        session,
        action="checklist_task.skipped",
        entity_type="checklist_task",
        entity_id=task.id,
        before={"status": TaskStatus.OPEN},
        after={"status": TaskStatus.SKIPPED, "note": body.note},
    )
    await settle(session, checklist.id)
    return await get_task(session, principal, task.id)


async def _visible(
    session: AsyncSession, task_id: uuid.UUID
) -> tuple[ChecklistTaskRow, ChecklistRow]:
    """Return a task the caller may see, with its checklist."""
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
    return task, checklist


async def _lock(session: AsyncSession, task: ChecklistTaskRow) -> None:
    """Lock a task the caller may change, and read it again in case it just changed.

    A locking read also applies the policy on changes, so it comes after the check of who may
    act: someone who sees the task but may not act on it gets 403 rather than 404.
    """
    await session.execute(
        select(ChecklistTaskRow)
        .where(ChecklistTaskRow.id == task.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )


def _check_by_hand(task: ChecklistTaskRow, checklist: ChecklistRow) -> None:
    """Refuse a task the system completes itself, and the tasks of a cancelled checklist."""
    if task.action is not None:
        raise TaskState("The system completes this task itself when the sign-in is turned off.")
    if checklist.status is ChecklistStatus.CANCELLED:
        raise TaskState("This checklist was cancelled.")
