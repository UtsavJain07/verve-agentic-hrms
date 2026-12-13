"""The onboarding part of the demo data: checklist templates, and checklists in progress.

Templates: everyone joining, Engineering joiners, interns, and everyone leaving (the leaver's own
tasks by the last working day, IT turning the sign-in off the day after, HR's final settlement a
month later). Checklists: onboarding in progress for the people who joined in the last month (some
tasks overdue at the anchor; a joiner hired through recruiting is linked to their application),
offboarding in progress for everyone on notice, and completed offboarding for recent leavers.
Rows only: the part records no events and no audit rows.
"""

import random
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from typing import Any, Final

from sqlalchemy import insert, select
from sqlalchemy.ext.asyncio import AsyncSession

from verve.core.clock import COMPANY_TZ, FROZEN_START_TIME
from verve.core.db import session_clock
from verve.core.ids import IdFactory
from verve.core.security import Role
from verve.modules.identity.models import User
from verve.modules.onboarding.checklists import REVOKED_NOTE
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
from verve.modules.org.models import Department, EmployeeStatus, EmploymentType
from verve.modules.org.models import Employee as EmployeeRow
from verve.modules.recruiting.models import ApplicationRow

# Joiners of this many days before the anchor still have their onboarding in progress.
JOINER_DAYS: Final = 30
# Leavers of this many days before the anchor have a completed offboarding checklist.
LEAVER_DAYS: Final = 60
# How likely a task due before the anchor is still open (overdue) rather than done.
OVERDUE_ODDS: Final = 0.25
# When the nightly exits job turns a leaver's sign-in off, in company time.
EXITS_RUN: Final = time(0, 20)


@dataclass(frozen=True, slots=True)
class TaskSpec:
    """One task of a seeded template."""

    title: str
    owner_role: OwnerRole
    due_offset_days: int
    action: TaskAction | None = None


@dataclass(frozen=True, slots=True)
class TemplateSpec:
    """A seeded template: its kind, the department code or employment type it is for, its tasks."""

    kind: ChecklistKind
    name: str
    department: str | None
    employment_type: EmploymentType | None
    tasks: tuple[TaskSpec, ...]


TEMPLATES: Final = (
    TemplateSpec(
        ChecklistKind.ONBOARDING,
        "Everyone joining",
        None,
        None,
        (
            TaskSpec("Send the welcome email and the first-day plan", OwnerRole.HR, -3),
            TaskSpec("Prepare the laptop and accounts", OwnerRole.IT, -2),
            TaskSpec("Collect identity and bank documents", OwnerRole.HR, 0),
            TaskSpec("Welcome on day one and introduce the team", OwnerRole.MANAGER, 0),
            TaskSpec("Complete the profile and emergency contacts", OwnerRole.EMPLOYEE, 1),
            TaskSpec("Read the handbook and policies", OwnerRole.EMPLOYEE, 3),
            TaskSpec("Agree on goals for the first month", OwnerRole.MANAGER, 7),
            TaskSpec("Enrol in the health insurance plan", OwnerRole.HR, 14),
            TaskSpec("First-month check-in", OwnerRole.MANAGER, 30),
        ),
    ),
    TemplateSpec(
        ChecklistKind.ONBOARDING,
        "Engineering joiners",
        "ENG",
        None,
        (
            TaskSpec("Grant repository and cloud access", OwnerRole.IT, 0),
            TaskSpec("Pair on a first small change", OwnerRole.MANAGER, 2),
            TaskSpec("Ship a first change to production", OwnerRole.EMPLOYEE, 10),
        ),
    ),
    TemplateSpec(
        ChecklistKind.ONBOARDING,
        "Interns",
        None,
        EmploymentType.INTERN,
        (
            TaskSpec("Share the internship letter and stipend details", OwnerRole.HR, 0),
            TaskSpec("Assign a mentor", OwnerRole.MANAGER, 1),
            TaskSpec("Present the internship project", OwnerRole.EMPLOYEE, 30),
        ),
    ),
    TemplateSpec(
        ChecklistKind.OFFBOARDING,
        "Everyone leaving",
        None,
        None,
        (
            TaskSpec("Hand over open work", OwnerRole.EMPLOYEE, -5),
            TaskSpec("Plan the handover and tell the team", OwnerRole.MANAGER, -3),
            TaskSpec("Return the laptop and badge", OwnerRole.EMPLOYEE, 0),
            TaskSpec("Hold the exit interview", OwnerRole.HR, 0),
            TaskSpec("Turn off the sign-in", OwnerRole.IT, 1, TaskAction.REVOKE_ACCESS),
            TaskSpec("Pay the final settlement", OwnerRole.HR, 30),
        ),
    ),
)


@dataclass(slots=True)
class SeededTemplate:
    """A template as written, with the ids of its tasks."""

    spec: TemplateSpec
    department_id: uuid.UUID | None
    task_ids: list[uuid.UUID] = field(default_factory=list)


class OnboardingSeed:
    """Writes the onboarding part of the demo data, from its own random and id streams.

    Args:
        session: A session of the schema owner, in a `system` context.
        seed: The random seed.
        anchor: "Today" for the seeded data.
    """

    def __init__(self, session: AsyncSession, *, seed: int, anchor: date) -> None:
        self._session = session
        self._anchor = anchor
        self._now = datetime.combine(anchor, FROZEN_START_TIME, tzinfo=COMPANY_TZ)
        # Generators of its own, so this part's rows do not depend on what was seeded before.
        self._rng = random.Random(f"{seed}:onboarding")  # noqa: S311 - reproducible on purpose
        self._ids = IdFactory(
            session_clock(session),
            random.Random(f"{seed}:onboarding:ids"),  # noqa: S311 - reproducible on purpose
            "seed",
        )
        self._users: dict[uuid.UUID, uuid.UUID] = {}
        self._hr_user: uuid.UUID | None = None
        self._admin_user: uuid.UUID | None = None
        self._hired: dict[uuid.UUID | None, uuid.UUID] = {}
        self._closed: set[uuid.UUID] = set()
        self._checklists: list[dict[str, Any]] = []
        self._tasks: list[dict[str, Any]] = []
        self._written = 0

    async def store(self) -> int:
        """Write the part; return how many rows it wrote."""
        templates = await self._store_templates()
        await self._load_users()
        hires = await self._session.execute(
            select(ApplicationRow.employee_id, ApplicationRow.id).where(
                ApplicationRow.employee_id.is_not(None)
            )
        )
        self._hired = dict(hires.all())
        people = (await self._session.scalars(select(EmployeeRow).order_by(EmployeeRow.code))).all()
        for person in people:
            if person.status is EmployeeStatus.ACTIVE and self._joined_lately(person):
                self._add(templates, person, ChecklistKind.ONBOARDING, person.join_date)
            elif person.exit_date is not None and self._leaving(person):
                self._add(templates, person, ChecklistKind.OFFBOARDING, person.exit_date)
        self._leave_one_overdue()
        self._finish_checklists()
        await self._insert(ChecklistRow, self._checklists)
        await self._insert(ChecklistTaskRow, self._tasks)
        return self._written

    def _joined_lately(self, person: EmployeeRow) -> bool:
        """Whether `person` joined in the last month, so their onboarding is still in progress."""
        return self._anchor - timedelta(days=JOINER_DAYS) <= person.join_date <= self._anchor

    def _leaving(self, person: EmployeeRow) -> bool:
        """Whether `person` is on notice, or left recently enough to keep a completed checklist."""
        if person.status is EmployeeStatus.NOTICE:
            return True
        recently = self._anchor - timedelta(days=LEAVER_DAYS)
        return (
            person.status is EmployeeStatus.EXITED
            and person.exit_date is not None
            and (person.exit_date >= recently)
        )

    async def _store_templates(self) -> list[SeededTemplate]:
        departments = await self._session.execute(select(Department.code, Department.id))
        codes = dict(departments.all())
        set_up = self._now - timedelta(days=400)
        templates, template_rows, task_rows = [], [], []
        for spec in TEMPLATES:
            template_id = self._ids.new()
            department_id = None if spec.department is None else codes.get(spec.department)
            if spec.department is not None and department_id is None:
                continue
            seeded = SeededTemplate(spec, department_id)
            template_rows.append(
                {
                    "id": template_id,
                    "kind": spec.kind,
                    "name": spec.name,
                    "department_id": department_id,
                    "employment_type": spec.employment_type,
                    "active": True,
                    **self._bookkeeping(set_up),
                }
            )
            for position, task in enumerate(spec.tasks):
                task_id = self._ids.new()
                seeded.task_ids.append(task_id)
                task_rows.append(
                    {
                        "id": task_id,
                        "template_id": template_id,
                        "title": task.title,
                        "description": None,
                        "owner_role": task.owner_role,
                        "due_offset_days": task.due_offset_days,
                        "action": task.action,
                        "sort_order": position,
                        **self._bookkeeping(set_up),
                    }
                )
            templates.append(seeded)
        await self._insert(ChecklistTemplateRow, template_rows)
        await self._insert(TemplateTaskRow, task_rows)
        return templates

    async def _load_users(self) -> None:
        rows = await self._session.execute(
            select(User.employee_id, User.id, User.role).order_by(User.email)
        )
        for employee_id, user_id, role in rows:
            if employee_id is not None:
                self._users[employee_id] = user_id
            if role == Role.HR and self._hr_user is None:
                self._hr_user = user_id
            if role == Role.ADMIN and self._admin_user is None:
                self._admin_user = user_id

    def _add(
        self,
        templates: list[SeededTemplate],
        person: EmployeeRow,
        kind: ChecklistKind,
        anchor: date,
    ) -> None:
        """Add the checklist of `kind` that the matching templates give `person`, if any."""
        matching = sorted(
            (
                template
                for template in templates
                if template.spec.kind is kind
                and template.department_id in {None, person.department_id}
                and template.spec.employment_type in {None, person.employment_type}
            ),
            # Company-wide first, then the department's, then the type's, then both, as the service.
            key=lambda template: (
                (template.department_id is not None)
                + 2 * (template.spec.employment_type is not None)
            ),
        )
        if not matching:
            return
        checklist_id = self._ids.new()
        created = min(
            datetime.combine(anchor - timedelta(days=7), time(10, 0), tzinfo=COMPANY_TZ),
            self._now - timedelta(days=1),
        )
        leaver = person.status is EmployeeStatus.EXITED
        if leaver:
            self._closed.add(checklist_id)
        position = 0
        for template in matching:
            for spec, template_task_id in zip(template.spec.tasks, template.task_ids, strict=True):
                assignee = {
                    OwnerRole.EMPLOYEE: person.id,
                    OwnerRole.MANAGER: person.manager_id,
                }.get(spec.owner_role)
                due_on = anchor + timedelta(days=spec.due_offset_days)
                if spec.action is TaskAction.REVOKE_ACCESS:
                    done = leaver
                    done_by = None
                    done_at = datetime.combine(due_on, EXITS_RUN, tzinfo=COMPANY_TZ)
                    note = REVOKED_NOTE if done else None
                else:
                    done = leaver or (due_on < self._anchor and self._rng.random() >= OVERDUE_ODDS)
                    done_by = self._doer(spec.owner_role, assignee)
                    done_at = max(created, self._done_at(due_on))
                    note = None
                self._tasks.append(
                    {
                        "id": self._ids.new(),
                        "checklist_id": checklist_id,
                        "template_task_id": template_task_id,
                        "title": spec.title,
                        "description": None,
                        "owner_role": spec.owner_role,
                        "assignee_id": assignee,
                        "due_on": due_on,
                        "action": spec.action,
                        "status": TaskStatus.DONE if done else TaskStatus.OPEN,
                        "done_by": done_by if done else None,
                        "done_at": done_at if done else None,
                        "note": note,
                        "reminded_on": None,
                        "sort_order": position,
                        **self._bookkeeping(created),
                    }
                )
                position += 1
        self._checklists.append(
            {
                "id": checklist_id,
                "kind": kind,
                "employee_id": person.id,
                "anchor_date": anchor,
                "status": ChecklistStatus.ACTIVE,
                "application_id": (
                    self._hired.get(person.id) if kind is ChecklistKind.ONBOARDING else None
                ),
                "created_by": None,
                "completed_at": None,
                **self._bookkeeping(created),
            }
        )

    def _doer(self, owner_role: OwnerRole, assignee: uuid.UUID | None) -> uuid.UUID | None:
        """The user who did a task: the assignee's, or the group's (an HR user, an admin for IT)."""
        if assignee is not None and assignee in self._users:
            return self._users[assignee]
        return self._admin_user if owner_role is OwnerRole.IT else self._hr_user

    def _done_at(self, due_on: date) -> datetime:
        """A working hour on the day a task was due, never after the seed's "now"."""
        moment = datetime.combine(
            min(due_on, self._anchor - timedelta(days=1)),
            time(self._rng.randint(9, 17), self._rng.randint(0, 59)),
            tzinfo=COMPANY_TZ,
        )
        return min(moment, self._now - timedelta(hours=1))

    def _leave_one_overdue(self) -> None:
        """Keep at least one overdue task in progress, so the board and the reminder have one."""
        in_progress = [task for task in self._tasks if task["checklist_id"] not in self._closed]
        past_due = [task for task in in_progress if task["due_on"] < self._anchor]
        if any(task["status"] is TaskStatus.OPEN for task in past_due):
            return
        for task in past_due:
            if task["action"] is None:
                task.update(status=TaskStatus.OPEN, done_by=None, done_at=None)
                return

    def _finish_checklists(self) -> None:
        """Complete the checklists whose tasks are all closed, as the service would."""
        for checklist in self._checklists:
            tasks = [task for task in self._tasks if task["checklist_id"] == checklist["id"]]
            if all(task["status"] is not TaskStatus.OPEN for task in tasks):
                checklist["status"] = ChecklistStatus.COMPLETED
                checklist["completed_at"] = max(task["done_at"] for task in tasks)
                checklist["updated_at"] = checklist["completed_at"]

    def _bookkeeping(self, at: datetime) -> dict[str, Any]:
        return {"created_at": at, "updated_at": at, "version": 1}

    async def _insert(self, model: type[Any], rows: list[dict[str, Any]]) -> None:
        if rows:
            await self._session.execute(insert(model), rows)
            self._written += len(rows)


async def store_onboarding(session: AsyncSession, *, seed: int, anchor: date) -> int:
    """Write the onboarding part for the people already in the database.

    Args:
        session: A session of the schema owner, in a `system` context.
        seed: The random seed.
        anchor: "Today" for the seeded data.

    Returns:
        How many rows it wrote.
    """
    return await OnboardingSeed(session, seed=seed, anchor=anchor).store()
