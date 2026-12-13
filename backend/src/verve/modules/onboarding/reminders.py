"""Reminders of overdue onboarding and offboarding tasks, at most one per checklist a day."""

from datetime import datetime

from sqlalchemy import exists, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from verve.core.clock import COMPANY_TZ
from verve.modules.events.models import Topic
from verve.modules.events.service import Aggregate, record_event
from verve.modules.onboarding.models import (
    ChecklistRow,
    ChecklistStatus,
    ChecklistTaskRow,
    TaskStatus,
)
from verve.modules.org.cards import full_name
from verve.modules.org.models import Employee as EmployeeRow


async def remind_overdue(session: AsyncSession, when: datetime) -> int:
    """Remind the owners of tasks overdue on the day of `when`; return how many reminders.

    Each active checklist with open tasks due before that day gets one reminder listing them, and
    those tasks are marked as reminded that day, so running again the same day sends nothing.
    The mark is not a change anyone makes to the task, so its version stays as it was.

    Args:
        session: A session in a `system` context, from the daily job.
        when: The time the job was scheduled for; its company date is the day.

    Returns:
        How many checklists were reminded.
    """
    # The company date of the scheduled time, so a late or repeated run counts the same day.
    today = when.astimezone(COMPANY_TZ).date()
    task = ChecklistTaskRow
    overdue = (task.status == TaskStatus.OPEN) & (task.due_on < today)
    due = (
        await session.execute(
            select(ChecklistRow, EmployeeRow.first_name, EmployeeRow.last_name)
            .join(EmployeeRow, EmployeeRow.id == ChecklistRow.employee_id)
            .where(
                ChecklistRow.status == ChecklistStatus.ACTIVE,
                exists().where(task.checklist_id == ChecklistRow.id, overdue),
                ~exists().where(task.checklist_id == ChecklistRow.id, task.reminded_on == today),
            )
            .order_by(ChecklistRow.id)
        )
    ).all()
    for checklist, first_name, last_name in due:
        tasks = (
            await session.scalars(
                select(task)
                .where(task.checklist_id == checklist.id, overdue)
                .order_by(task.due_on, task.sort_order)
            )
        ).all()
        await record_event(
            session,
            Topic.CHECKLIST_TASK_OVERDUE,
            Aggregate("checklist", checklist.id),
            {
                "checklist_id": checklist.id,
                "kind": checklist.kind,
                "employee_id": checklist.employee_id,
                "employee_name": full_name(first_name, last_name),
                "tasks": [
                    {
                        "title": overdue_task.title,
                        "owner_role": overdue_task.owner_role,
                        "assignee_id": overdue_task.assignee_id,
                        "due_on": overdue_task.due_on,
                    }
                    for overdue_task in tasks
                ],
            },
        )
        await session.execute(
            update(task)
            .where(task.id.in_([overdue_task.id for overdue_task in tasks]))
            .values(reminded_on=today)
            .execution_options(synchronize_session=False)
        )
    return len(due)
