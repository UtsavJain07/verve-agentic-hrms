"""Request and response bodies of onboarding: checklists and their tasks, templates, the hire.

The web client is generated from these schemas, so their class names are part of the API.
Partial updates (`...Update`) change only the fields the request sends; sending `null` clears an
optional field and is refused for a required one.
"""

import uuid
from datetime import date
from decimal import Decimal
from typing import Annotated, Final, Literal, Self

from pydantic import BaseModel, Field, StringConstraints, model_validator

from verve.core.schemas import Email, Instant, UserRef
from verve.modules.onboarding.models import (
    ChecklistKind,
    ChecklistStatus,
    OwnerRole,
    TaskAction,
    TaskStatus,
)
from verve.modules.org.models import EmploymentType
from verve.modules.org.schemas import DepartmentRef, EmployeeCard, LocationRef, ManagerRef
from verve.modules.recruiting.schemas import Application

TemplateName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=80)]
TaskTitle = Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=120)]
TaskDescription = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)
]
Note = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
# Any whole number: an offset outside -90 to 180 is refused as `template-invalid`, with the rest
# of a template's rules, rather than as a malformed request.
DueOffset = Annotated[
    int,
    Field(description="Days from the anchor date to the due date, -90 to 180; negative: before."),
]
SortOrder = Annotated[int, Field(ge=0, le=32767, description="Its place in the list, from 0.")]

TaskAssignee = Literal["me"]
"""Whose tasks: yours, including those of a group you belong to (HR, or the admins for IT)."""

# Fields of partial updates that `null` may clear.
CLEARABLE_TEMPLATE_FIELDS: Final = frozenset[str]()
CLEARABLE_TEMPLATE_TASK_FIELDS: Final = frozenset({"description", "action"})


def _refuse_nulls(update: BaseModel, clearable: frozenset[str]) -> None:
    """Raise if a partial update sends `null` for a field that cannot be empty."""
    for field in sorted(update.model_fields_set - clearable):
        if getattr(update, field) is None:
            raise ValueError(f"{field} cannot be null; leave it out to keep the current value")


class ChecklistTask(BaseModel):
    """One task of a checklist, with the person the checklist is for.

    Attributes:
        id: The task's id.
        checklist_id: Its checklist.
        kind: Whether the checklist is for joining or leaving.
        employee: The person who joins or leaves.
        title: What is to be done.
        description: More about it.
        owner_role: Who does it: `hr`, `it` (the admins), `manager` or `employee` (the person).
        assignee: The person who does it; `null` means the owner role's group (HR, or the admins
            for IT), or HR when the person has no manager.
        due_on: When it is due.
        overdue: Whether it is open and its due date has passed.
        action: What the system does itself to complete it, if anything; nobody ticks such a
            task by hand.
        status: `open`, `done` or `skipped`.
        done_by: Who closed it; `null` while it is open, or when the system closed it.
        done_at: When it was closed.
        note: The note left when it was closed; a skip always has one.
        sort_order: Its place in the checklist.
        can_complete: Whether you may complete it or reopen it: you are its assignee or in its
            group, or you are in HR or an admin.
        can_skip: Whether you may skip it: HR and admins skip open tasks that the system does not
            complete itself.
        version: For `If-Match`.
    """

    id: uuid.UUID
    checklist_id: uuid.UUID
    kind: ChecklistKind
    employee: EmployeeCard
    title: str
    description: str | None
    owner_role: OwnerRole
    assignee: EmployeeCard | None
    due_on: date
    overdue: bool
    action: TaskAction | None
    status: TaskStatus
    done_by: UserRef | None
    done_at: Instant | None
    note: str | None
    sort_order: int
    can_complete: bool
    can_skip: bool
    version: int


class ChecklistCard(BaseModel):
    """A checklist as the onboarding board shows it.

    Attributes:
        id: The checklist's id.
        kind: `onboarding` or `offboarding`.
        status: `active`, `completed` or `cancelled`.
        employee: The person who joins or leaves.
        anchor_date: The day its due dates count from: the join date, or the last working day.
        done: How many of its tasks are closed (done or skipped).
        total: How many tasks it has.
        overdue: How many open tasks are past their due date.
        next_task: The open task due first; `null` when none is open.
    """

    id: uuid.UUID
    kind: ChecklistKind
    status: ChecklistStatus
    employee: EmployeeCard
    anchor_date: date
    done: int
    total: int
    overdue: int
    next_task: ChecklistTask | None


class Checklist(ChecklistCard):
    """A checklist with all of its tasks.

    Attributes:
        application_id: The application the person was hired from, for a hire's onboarding.
        created_by: Whose change started it; `null` when the system did.
        created_at: When it started.
        completed_at: When its last open task was closed.
        tasks: Its tasks, in order.
        version: Its version; the `ETag` carries it too.
    """

    application_id: uuid.UUID | None
    created_by: UserRef | None
    created_at: Instant
    completed_at: Instant | None
    tasks: list[ChecklistTask]
    version: int


class TaskComplete(BaseModel):
    """Completing a task.

    Attributes:
        note: Anything worth knowing about how it was done.
    """

    note: Note | None = None


class TaskSkip(BaseModel):
    """Skipping a task that does not apply (HR and admins).

    Attributes:
        note: Why it is skipped.
    """

    note: Note


class TemplateTask(BaseModel):
    """One task of a checklist template.

    Attributes:
        id: The task's id.
        template_id: Its template.
        title: What is to be done.
        description: More about it.
        owner_role: Who does it.
        due_offset_days: Days from the anchor date to the due date; negative: before it.
        action: What the system does itself to complete it, if anything.
        sort_order: Its place among the template's tasks.
        version: For `If-Match`.
    """

    id: uuid.UUID
    template_id: uuid.UUID
    title: str
    description: str | None
    owner_role: OwnerRole
    due_offset_days: int
    action: TaskAction | None
    sort_order: int
    version: int


class ChecklistTemplate(BaseModel):
    """A checklist template: the tasks of everyone who joins or leaves, or of a group of them.

    Attributes:
        id: The template's id.
        kind: `onboarding` or `offboarding`.
        name: Its name.
        department: The department it is for; `null` means every department.
        employment_type: The employment type it is for; `null` means every type.
        active: Whether new checklists take its tasks.
        tasks: Its tasks, in order.
        version: For `If-Match`.
    """

    id: uuid.UUID
    kind: ChecklistKind
    name: str
    department: DepartmentRef | None
    employment_type: EmploymentType | None
    active: bool
    tasks: list[TemplateTask]
    version: int


class ChecklistTemplateCreate(BaseModel):
    """A new checklist template; its tasks are added to it afterwards, one by one.

    Attributes:
        kind: `onboarding` or `offboarding`.
        name: Its name, 3-80 characters.
        department_id: The department it is for; left out, every department.
        employment_type: The employment type it is for; left out, every type.
    """

    kind: ChecklistKind
    name: TemplateName
    department_id: uuid.UUID | None = None
    employment_type: EmploymentType | None = None


class ChecklistTemplateUpdate(BaseModel):
    """Renaming a template, or turning it off or on again.

    Attributes:
        name: Its name, 3-80 characters.
        active: Whether new checklists take its tasks; checklists already made keep theirs.
    """

    name: TemplateName | None = None
    active: bool | None = None

    @model_validator(mode="after")
    def _refuse_null_for_required_fields(self) -> Self:
        _refuse_nulls(self, CLEARABLE_TEMPLATE_FIELDS)
        return self


class TemplateTaskCreate(BaseModel):
    """A new task of a template.

    Attributes:
        title: What is to be done, 3-120 characters.
        description: More about it, up to 1,000 characters.
        owner_role: Who does it.
        due_offset_days: Days from the anchor date to the due date, -90 to 180.
        action: `revoke_access` for the task the system completes when it turns a leaver's
            sign-in off: offboarding templates only, at most one per template, owned by `it`.
        sort_order: Its place among the template's tasks; left out, after the last one.
    """

    title: TaskTitle
    description: TaskDescription | None = None
    owner_role: OwnerRole
    due_offset_days: DueOffset
    action: TaskAction | None = None
    sort_order: SortOrder | None = None


class TemplateTaskUpdate(BaseModel):
    """Changes to a template's task; checklists already made keep their copies.

    Attributes:
        title: What is to be done.
        description: More about it; `null` clears it.
        owner_role: Who does it.
        due_offset_days: Days from the anchor date to the due date, -90 to 180.
        action: What the system does itself; `null` clears it.
        sort_order: Its place among the template's tasks.
    """

    title: TaskTitle | None = None
    description: TaskDescription | None = None
    owner_role: OwnerRole | None = None
    due_offset_days: DueOffset | None = None
    action: TaskAction | None = None
    sort_order: SortOrder | None = None

    @model_validator(mode="after")
    def _refuse_null_for_required_fields(self) -> Self:
        _refuse_nulls(self, CLEARABLE_TEMPLATE_TASK_FIELDS)
        return self


class HirePreview(BaseModel):
    """What hiring an application's accepted offer would create.

    Attributes:
        first_name: The new person's first name, from the candidate.
        last_name: Their last name.
        work_email: The proposed work email: `first.last` at the hiring manager's email domain,
            with a number added while someone already has it.
        title: Their job title, from the offer.
        grade: Their grade.
        department: Their department.
        location: Their office.
        manager: Their manager, if the offer names one.
        employment_type: How they are employed.
        start_date: Their first working day.
        annual_ctc: Their first pay revision's annual cost to company, as a decimal string.
        onboarding_templates: The names of the templates their onboarding checklist would take
            its tasks from; empty when none matches.
        onboarding_tasks: How many tasks that checklist would have.
    """

    first_name: str
    last_name: str
    work_email: str
    title: str
    grade: str
    department: DepartmentRef
    location: LocationRef
    manager: ManagerRef | None
    employment_type: EmploymentType
    start_date: date
    annual_ctc: Decimal
    onboarding_templates: list[str]
    onboarding_tasks: int


class HireRequest(BaseModel):
    """Hiring the candidate of an accepted offer.

    Attributes:
        work_email: Their work email, also their sign-in; the preview proposes one.
    """

    work_email: Email


class HireResult(BaseModel):
    """What a hire created.

    Attributes:
        employee_id: The new person's id.
        employee_code: Their employee code, such as `EMP-1151`.
        checklist_id: Their onboarding checklist; `null` when no template matched.
        application: The application, now at `hired`.
    """

    employee_id: uuid.UUID
    employee_code: str
    checklist_id: uuid.UUID | None
    application: Application
