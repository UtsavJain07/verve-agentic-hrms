"""Tables of the onboarding module (migration 0018)."""

import uuid
from datetime import date, datetime
from enum import StrEnum

from sqlalchemy import ForeignKey, SmallInteger
from sqlalchemy.orm import Mapped, mapped_column

from verve.core.models import Base, Entity, TextEnum
from verve.modules.org.models import EmploymentType


class ChecklistKind(StrEnum):
    """Whether a checklist is for someone who joins or for someone who leaves."""

    ONBOARDING = "onboarding"
    OFFBOARDING = "offboarding"


class ChecklistStatus(StrEnum):
    """Where a checklist stands: tasks still open, every task closed, or called off."""

    ACTIVE = "active"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


class TaskStatus(StrEnum):
    """Whether a task is still to do, done, or skipped with a note saying why."""

    OPEN = "open"
    DONE = "done"
    SKIPPED = "skipped"


class OwnerRole(StrEnum):
    """Who does a task: HR, IT (the admins), the person's manager, or the person."""

    HR = "hr"
    IT = "it"
    MANAGER = "manager"
    EMPLOYEE = "employee"


class TaskAction(StrEnum):
    """What the system does itself to complete a task: turn a leaver's sign-in off."""

    REVOKE_ACCESS = "revoke_access"


class ChecklistTemplateRow(Entity, Base):
    """The tasks every joiner or leaver of a department and employment type gets.

    Attributes:
        kind: Onboarding or offboarding.
        name: Its name, such as `Engineering onboarding`.
        department_id: The department it is for; `None` means every department.
        employment_type: The employment type it is for; `None` means every type.
        active: Whether new checklists still take its tasks; templates are deactivated, never
            deleted.
    """

    __tablename__ = "checklist_templates"
    __table_args__ = {"schema": "app"}  # noqa: RUF012

    kind: Mapped[ChecklistKind] = mapped_column(TextEnum(ChecklistKind))
    name: Mapped[str]
    department_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("app.departments.id"))
    employment_type: Mapped[EmploymentType | None] = mapped_column(TextEnum(EmploymentType))
    active: Mapped[bool]


class TemplateTaskRow(Entity, Base):
    """One task of a template; a checklist copies it, so changing it changes no checklist.

    Attributes:
        template_id: The template.
        title: What is to be done.
        description: More about it.
        owner_role: Who does it.
        due_offset_days: When it is due, in days after the anchor date (negative: before it).
        action: What the system does itself to complete it, if anything; IT owns such a task.
        sort_order: Its place among the template's tasks.
    """

    __tablename__ = "checklist_template_tasks"
    __table_args__ = {"schema": "app"}  # noqa: RUF012

    template_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("app.checklist_templates.id"))
    title: Mapped[str]
    description: Mapped[str | None]
    owner_role: Mapped[OwnerRole] = mapped_column(TextEnum(OwnerRole))
    due_offset_days: Mapped[int] = mapped_column(SmallInteger)
    action: Mapped[TaskAction | None] = mapped_column(TextEnum(TaskAction))
    sort_order: Mapped[int] = mapped_column(SmallInteger)


class ChecklistRow(Entity, Base):
    """The checklist of someone who joins or leaves.

    Attributes:
        kind: Onboarding or offboarding.
        employee_id: The person who joins or leaves.
        anchor_date: The day tasks are due from: the join date, or the last working day.
        status: Active while a task is open, then completed; cancelled when it no longer applies,
            such as the onboarding of someone who leaves before finishing it.
        application_id: The application the person was hired from, for an onboarding checklist
            made by a hire.
        created_by: The user whose change made it; `None` when the system made it.
        completed_at: When its last open task was closed.
    """

    __tablename__ = "checklists"
    __table_args__ = {"schema": "app"}  # noqa: RUF012

    kind: Mapped[ChecklistKind] = mapped_column(TextEnum(ChecklistKind))
    employee_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("app.employees.id"))
    anchor_date: Mapped[date]
    status: Mapped[ChecklistStatus] = mapped_column(TextEnum(ChecklistStatus))
    # The database holds the foreign key to app.applications (migration 0018). It is left out
    # here, so code that reads or writes checklists does not need the recruiting tables loaded.
    application_id: Mapped[uuid.UUID | None]
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("app.users.id"))
    completed_at: Mapped[datetime | None]


class ChecklistTaskRow(Entity, Base):
    """One task of a checklist, made from a template task when the checklist was created.

    Attributes:
        checklist_id: The checklist.
        template_task_id: The template task it was made from; `None` once that is removed.
        title: What is to be done.
        description: More about it.
        owner_role: Who does it.
        assignee_id: The person who does it; `None` means the owner role's group (HR, or the
            admins for IT).
        due_on: When it is due.
        action: What the system does itself to complete it, if anything.
        status: Open, done or skipped.
        done_by: The user who closed it; `None` with `done_at` set means the system did.
        done_at: When it was closed.
        note: A note from whoever closed it; a skip always has one.
        reminded_on: The day its owners were last reminded that it is overdue.
        sort_order: Its place in the checklist.
    """

    __tablename__ = "checklist_tasks"
    __table_args__ = {"schema": "app"}  # noqa: RUF012

    checklist_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("app.checklists.id"))
    template_task_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("app.checklist_template_tasks.id", ondelete="SET NULL")
    )
    title: Mapped[str]
    description: Mapped[str | None]
    owner_role: Mapped[OwnerRole] = mapped_column(TextEnum(OwnerRole))
    assignee_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("app.employees.id"))
    due_on: Mapped[date]
    action: Mapped[TaskAction | None] = mapped_column(TextEnum(TaskAction))
    status: Mapped[TaskStatus] = mapped_column(TextEnum(TaskStatus))
    done_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("app.users.id"))
    done_at: Mapped[datetime | None]
    note: Mapped[str | None]
    reminded_on: Mapped[date | None]
    sort_order: Mapped[int] = mapped_column(SmallInteger)
