"""People: the directory, profiles, hires, corrections, transfers and exits.

Reads run as the signed-in user, and row-level security lets every signed-in user read every
public record (the directory). Writes need `employee.write` (HR and admins), and each write is
audited in its own transaction.

Job changes are effective-dated: a hire, transfer, promotion, demotion or exit also adds a row to
the person's job history. While the grade ladder has rows, a grade must be on it, and a move
between two ranked grades is a promotion or a demotion; any other job change is a transfer. A
manager change is checked here for reporting cycles, and the database checks it again under a lock
(two moves that are each fine could form a cycle together).

A person's user follows their record: an exit that takes effect deactivates it, and a new work
email becomes the sign-in email.
"""

import uuid
from dataclasses import dataclass
from datetime import date
from typing import Any, Final

import structlog
from sqlalchemy import (
    ColumnElement,
    Integer,
    Text,
    cast,
    func,
    insert,
    literal_column,
    or_,
    select,
    tuple_,
)
from sqlalchemy.dialects.postgresql import REGCONFIG
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from verve.core.db import session_clock
from verve.core.errors import Conflict, Forbidden, NotFound, ProblemFieldError, ValidationFailed
from verve.core.etag import check_version
from verve.core.pagination import decode_cursor, key_date, key_text, key_uuid, page_of
from verve.core.search import LIKE_ESCAPE, contains_pattern, prefix_query
from verve.core.security import Principal, Role
from verve.modules.audit import service as audit
from verve.modules.events.models import Topic
from verve.modules.events.service import Aggregate, record_event
from verve.modules.identity.users import (
    LastAdmin,
    change_sign_in_email,
    create_user,
    deactivate_leaver,
)
from verve.modules.leave.models import LeaveLock
from verve.modules.onboarding.checklists import (
    access_revoked,
    start_offboarding,
    start_onboarding,
)
from verve.modules.org.cards import (
    CURRENT_STATUSES,
    card_from_row,
    card_query,
    full_name,
    search_name,
    sort_name,
)
from verve.modules.org.grades import check_grade, job_change_reason
from verve.modules.org.models import (
    Department,
    EmployeePrivate,
    EmployeeStatus,
    JobChange,
    JobHistory,
    Location,
    ReportingClosure,
)
from verve.modules.org.models import Employee as EmployeeRow
from verve.modules.org.schemas import (
    Employee,
    EmployeeCard,
    EmployeeCreate,
    EmployeeUpdate,
    ExitRequest,
    PeopleSort,
    Transfer,
)
from verve.modules.org.tiles import tile_color
from verve.modules.recruiting.requisitions import unfinished_requisitions

NO_SUCH_EMPLOYEE: Final = "There is no such employee."
# Text search with the "simple" configuration: no stemming or stop words, names stay whole.
SEARCH_CONFIG: Final = literal_column("'simple'::regconfig", REGCONFIG)
FIRST_EMPLOYEE_NUMBER: Final = 1001
CODE_PREFIX: Final = "EMP-"
# The fields an audit entry shows for a person's job.
JOB_FIELDS: Final = ("department_id", "location_id", "manager_id", "title", "grade")
# The audit action of each kind of job change a transfer makes.
JOB_CHANGE_ACTIONS: Final = {
    JobChange.PROMOTION: "employee.promoted",
    JobChange.DEMOTION: "employee.demoted",
    JobChange.TRANSFER: "employee.transferred",
}

log = structlog.get_logger(__name__)


class ReportingCycle(ValidationFailed):
    """The new manager reports, directly or not, to the person being moved (422)."""

    slug = "reporting-cycle"
    title = "Reporting cycle"


class HasDirectReports(Conflict):
    """The person still has direct reports, who must move to another manager first (409)."""

    slug = "has-direct-reports"
    title = "Has direct reports"


class HeadsDepartment(Conflict):
    """The person heads a department, which needs a new head first (409)."""

    slug = "heads-department"
    title = "Heads a department"


class HasOpenRequisitions(Conflict):
    """The person is hiring manager of a job opening not yet closed; HR reassigns it first (409)."""

    slug = "has-open-requisitions"
    title = "Has open requisitions"


@dataclass(frozen=True, slots=True)
class PeopleFilters:
    """Filters of the people list; `None` means "any".

    Attributes:
        q: Text to find in the name, code, email, title or skills.
        department_id: Only this department.
        location_id: Only this office.
        status: Only this status. Without it, people who have left are hidden.
        manager_id: Only the direct reports of this person.
    """

    q: str | None = None
    department_id: uuid.UUID | None = None
    location_id: uuid.UUID | None = None
    status: EmployeeStatus | None = None
    manager_id: uuid.UUID | None = None

    def conditions(self) -> list[ColumnElement[bool]]:
        """Return the SQL conditions of the filters that are set."""
        conditions: list[ColumnElement[bool]] = []
        if self.status is None:
            conditions.append(EmployeeRow.status.in_(CURRENT_STATUSES))
        else:
            conditions.append(EmployeeRow.status == self.status)
        if self.department_id is not None:
            conditions.append(EmployeeRow.department_id == self.department_id)
        if self.location_id is not None:
            conditions.append(EmployeeRow.location_id == self.location_id)
        if self.manager_id is not None:
            conditions.append(EmployeeRow.manager_id == self.manager_id)
        if self.q and self.q.strip():
            conditions.append(_matches(self.q.strip()))
        return conditions


def _matches(text: str) -> ColumnElement[bool]:
    """Return "the person matches `text`": substring of name, code or email, or word prefixes."""
    pattern = contains_pattern(text)
    email = func.lower(cast(EmployeeRow.work_email, Text))
    alternatives: list[ColumnElement[bool]] = [
        search_name().like(pattern, escape=LIKE_ESCAPE),
        EmployeeRow.code.ilike(pattern, escape=LIKE_ESCAPE),
        email.like(pattern, escape=LIKE_ESCAPE),
    ]
    words = prefix_query(text)
    if words is not None:
        query = func.to_tsquery(SEARCH_CONFIG, words)
        alternatives.append(EmployeeRow.search.op("@@")(query))
    return or_(*alternatives)


def _sort_key(sort: PeopleSort) -> ColumnElement[Any]:
    match sort:
        case PeopleSort.NAME:
            return sort_name()
        case PeopleSort.CODE:
            return EmployeeRow.code.expression
        case PeopleSort.JOIN_DATE:
            return EmployeeRow.join_date.expression


_KEY_PARSERS: Final = {
    PeopleSort.NAME: key_text,
    PeopleSort.CODE: key_text,
    PeopleSort.JOIN_DATE: key_date,
}


async def list_people(
    session: AsyncSession,
    filters: PeopleFilters,
    *,
    sort: PeopleSort,
    cursor: str | None,
    limit: int,
) -> tuple[list[EmployeeCard], str | None]:
    """Return one page of the directory.

    Args:
        session: The signed-in user's session.
        filters: Which people to list.
        sort: The order: by name, code or join date, then by id.
        cursor: The `next_cursor` of the previous page, if any.
        limit: The page size.

    Returns:
        The cards and the next page's cursor.
    """
    listing = f"people:{sort.value}"
    key = _sort_key(sort).label("sort_key")
    query = card_query().add_columns(key).where(*filters.conditions())
    if cursor is not None:
        after_key, after_id = decode_cursor(cursor, listing, [_KEY_PARSERS[sort], key_uuid])
        query = query.where(tuple_(_sort_key(sort), EmployeeRow.id) > tuple_(after_key, after_id))
    query = query.order_by(_sort_key(sort), EmployeeRow.id).limit(limit + 1)
    rows = (await session.execute(query)).all()
    page, next_cursor = page_of(rows, limit, listing, lambda row: [row.sort_key, row.Employee.id])
    return [card_from_row(row) for row in page], next_cursor


async def get_employee(session: AsyncSession, employee_id: uuid.UUID) -> Employee:
    """Return a person's public record.

    Raises:
        NotFound: If there is no such person.
    """
    row = (await session.execute(card_query().where(EmployeeRow.id == employee_id))).first()
    if row is None:
        raise NotFound(NO_SUCH_EMPLOYEE)
    employee: EmployeeRow = row.Employee
    return Employee(
        **card_from_row(row).model_dump(),
        direct_reports_count=await direct_reports_count(session, employee_id),
        employment_type=employee.employment_type,
        exit_date=employee.exit_date,
        version=employee.version,
    )


async def direct_reports_count(session: AsyncSession, employee_id: uuid.UUID) -> int:
    """Return how many people who still work here report directly to `employee_id`."""
    count = await session.scalar(
        select(func.count())
        .select_from(EmployeeRow)
        .where(EmployeeRow.manager_id == employee_id, EmployeeRow.status.in_(CURRENT_STATUSES))
    )
    return count or 0


async def employee_row(
    session: AsyncSession, employee_id: uuid.UUID, *, for_update: bool = False
) -> EmployeeRow:
    """Load a person's row, locked for update if asked.

    Raises:
        NotFound: If there is no such person.
    """
    employee = await session.get(EmployeeRow, employee_id, with_for_update=for_update)
    if employee is None:
        raise NotFound(NO_SUCH_EMPLOYEE)
    return employee


async def create_employee(
    session: AsyncSession,
    principal: Principal,
    hire: EmployeeCreate,
    *,
    application_id: uuid.UUID | None = None,
) -> Employee:
    """Hire someone: their record, an empty private record, a job history row and a user.

    Their onboarding checklist starts from the matching templates, if any match.

    Args:
        session: An HR or admin session.
        principal: Who is hiring.
        hire: The new person.
        application_id: The application they were hired from, for a hire from recruiting.

    Returns:
        The new person's record, with the next free code such as `EMP-1151`.

    Raises:
        Forbidden: If a non-admin tries to create an admin.
        ValidationFailed: If the department, office or manager does not exist, or the manager
            is leaving.
        UnknownGrade: If the grade ladder has rows and the grade is not one of them.
        Conflict: If the work email or sign-in email is already taken.
    """
    if hire.create_user and hire.role is Role.ADMIN and principal.role is not Role.ADMIN:
        raise Forbidden("Only admins may create admin users.")
    await check_grade(session, hire.grade, "/body/grade")
    department = await _department(session, hire.department_id, "/body/department_id")
    await _location(session, hire.location_id, "/body/location_id")
    if hire.manager_id is not None:
        # Locked, so the manager cannot leave while their new report joins.
        await _lock_people(session, hire.manager_id)
        await _manager(session, hire.manager_id, "/body/manager_id")
    code = await _next_code(session)
    employee = EmployeeRow(
        code=code,
        first_name=hire.first_name,
        last_name=hire.last_name,
        preferred_name=hire.preferred_name,
        work_email=hire.work_email,
        title=hire.title,
        grade=hire.grade,
        department_id=hire.department_id,
        location_id=hire.location_id,
        manager_id=hire.manager_id,
        employment_type=hire.employment_type,
        status=EmployeeStatus.ACTIVE,
        join_date=hire.join_date,
        exit_date=None,
        exit_reason=None,
        skills=list(hire.skills),
        tile_color=tile_color(department.hue, code),
    )
    session.add(employee)
    await session.flush()
    session.add(_empty_private_record(employee.id))
    session.add(_job_history(employee, hire.join_date, JobChange.JOIN))
    await session.flush()
    # Every change of a person's leave balance locks this row first.
    await session.execute(insert(LeaveLock).values(employee_id=employee.id))
    if hire.create_user:
        await create_user(session, email=hire.work_email, role=hire.role, employee_id=employee.id)
    await audit.record(
        session,
        action="employee.created",
        entity_type="employee",
        entity_id=employee.id,
        after=_snapshot(employee, ("code", "first_name", "last_name", "work_email", *JOB_FIELDS)),
    )
    await start_onboarding(session, employee, application_id=application_id)
    return await get_employee(session, employee.id)


async def update_employee(
    session: AsyncSession,
    employee_id: uuid.UUID,
    change: EmployeeUpdate,
    expected_versions: frozenset[int],
) -> Employee:
    """Correct a person's public record; only the fields sent change.

    A new work email is also the person's new sign-in email, so their user changes with it.

    Raises:
        NotFound: If there is no such person.
        PreconditionFailed: If the record changed since the caller read it.
        UnknownGrade: If the grade ladder has rows and a new grade is not one of them.
        Conflict: If the new work email is taken, by a person or as another user's sign-in.
    """
    employee = await employee_row(session, employee_id)
    check_version(expected_versions, employee.version)
    if change.grade is not None and change.grade != employee.grade:
        await check_grade(session, change.grade, "/body/grade")
    fields = sorted(change.model_fields_set)
    before = _snapshot(employee, fields)
    for field in fields:
        value = getattr(change, field)
        setattr(employee, field, list(value) if field == "skills" else value)
    old, new = audit.changed_fields(before, _snapshot(employee, fields))
    if new:
        await session.flush()
        await audit.record(
            session,
            action="employee.updated",
            entity_type="employee",
            entity_id=employee.id,
            before=old,
            after=new,
        )
        if "work_email" in new:
            await change_sign_in_email(session, employee.id, employee.work_email)
    return await get_employee(session, employee.id)


async def transfer_employee(
    session: AsyncSession, employee_id: uuid.UUID, transfer: Transfer
) -> Employee:
    """Move someone to a new department, manager, office, title or grade from a date.

    A move up between two grades of the ladder is a promotion, a move down a demotion; any other
    change is a transfer.

    Args:
        session: An HR or admin session.
        employee_id: Who moves.
        transfer: What changes, from when, and why.

    Returns:
        The person's record after the move.

    Raises:
        NotFound: If there is no such person.
        Conflict: If the person has left.
        ValidationFailed: If the person has not started yet, the date is in the future or
            before the last job change, nothing changes, or a department, office or manager
            does not exist or (a manager) is leaving.
        UnknownGrade: If the grade ladder has rows and the new grade is not one of them.
        ReportingCycle: If the new manager reports, directly or not, to the person.
    """
    await _lock_people(session, employee_id, transfer.manager_id)
    employee = await employee_row(session, employee_id)
    if employee.status is EmployeeStatus.EXITED:
        raise Conflict("People who have left cannot be transferred.")
    await _check_effective_date(session, employee, transfer.effective_from)
    changes = await _job_changes(session, employee, transfer)
    if not changes:
        raise ValidationFailed("The transfer changes nothing: send at least one new value.")
    kind = JobChange.TRANSFER
    if "grade" in changes:
        ladder_ranks = await check_grade(session, changes["grade"], "/body/grade")
        kind = job_change_reason(employee.grade, changes["grade"], ladder_ranks)
    # Load the new department before changing the row: a query in between would flush the
    # change early and write the row twice.
    department = None
    if "department_id" in changes:
        department = await _department(session, changes["department_id"], "/body/department_id")
    before = _snapshot(employee, list(changes))
    for field, value in changes.items():
        setattr(employee, field, value)
    if department is not None:
        employee.tile_color = tile_color(department.hue, employee.code)
    await _flush_hierarchy_change(session)
    session.add(_job_history(employee, transfer.effective_from, kind))
    await audit.record(
        session,
        action=JOB_CHANGE_ACTIONS[kind],
        entity_type="employee",
        entity_id=employee.id,
        before=before,
        after={
            **changes,
            "effective_from": transfer.effective_from,
            "reason": transfer.reason,
        },
    )
    return await get_employee(session, employee.id)


async def exit_employee(
    session: AsyncSession, employee_id: uuid.UUID, request: ExitRequest
) -> Employee:
    """Record that someone leaves: on notice through their last working day, then exited.

    An exit dated before today takes effect at once, so it also deactivates the person's user
    and ends their sessions. Someone on notice keeps signing in through their last working day
    (the exit date), and the nightly exits job completes the exit after it.

    Raises:
        NotFound: If there is no such person.
        Conflict: If they already have an exit date.
        HasDirectReports: If people still report to them.
        HeadsDepartment: If they head a department.
        HasOpenRequisitions: If they are hiring manager of a job opening not yet closed.
        ValidationFailed: If the exit date is before the person's last job change.
        LastAdmin: If the exit takes effect at once and their user is the last active admin.
    """
    employee = await employee_row(session, employee_id, for_update=True)
    if employee.exit_date is not None:
        raise Conflict("This person already has an exit date.")
    await _check_exit_date(session, employee, request.exit_date)
    reports = await direct_reports_count(session, employee.id)
    if reports:
        who = "1 person still reports" if reports == 1 else f"{reports} people still report"
        raise HasDirectReports(f"{who} to this person. Transfer them to another manager first.")
    headed = await session.scalar(
        select(Department.name).where(Department.head_employee_id == employee.id).limit(1)
    )
    if headed is not None:
        raise HeadsDepartment(f"This person heads {headed}. Name a new head for it first.")
    openings = await unfinished_requisitions(session, employee.id)
    if openings:
        jobs = "a job opening" if openings == 1 else f"{openings} job openings"
        raise HasOpenRequisitions(
            f"This person is hiring manager of {jobs} not yet closed. Reassign them first."
        )
    today = session_clock(session).today()
    employee.exit_date = request.exit_date
    employee.exit_reason = request.reason
    employee.status = EmployeeStatus.EXITED if request.exit_date < today else EmployeeStatus.NOTICE
    await session.flush()
    session.add(_job_history(employee, request.exit_date, JobChange.EXIT))
    await audit.record(
        session,
        action="employee.exited",
        entity_type="employee",
        entity_id=employee.id,
        after={"exit_date": request.exit_date, "status": employee.status, "reason": request.reason},
    )
    # The offboarding checklist starts before the person's access is touched.
    await start_offboarding(session, employee, last_day=request.exit_date)
    if employee.status is EmployeeStatus.EXITED:
        await deactivate_leaver(session, employee.id)
        await access_revoked(session, employee.id)
        await _record_exit(session, employee)
    return await get_employee(session, employee.id)


async def apply_exits(session: AsyncSession, day: date) -> int:
    """Make the exits dated before `day` take effect: the person has left, their user is off.

    Runs as the system from the nightly job. A leaver works their whole last working day, so
    the run on the day after it completes the exit. People another run is handling are skipped,
    so two workers never complete the same exit. Each person is handled on their own: one who
    cannot leave yet (the last active admin) is logged and stays on notice, and the others still
    leave.

    Args:
        session: A session in a `system` context.
        day: The job's day, from its scheduled time; exits dated before it are due.

    Returns:
        How many exits took effect.
    """
    leavers = (
        await session.scalars(
            select(EmployeeRow)
            .where(EmployeeRow.status == EmployeeStatus.NOTICE, EmployeeRow.exit_date < day)
            .order_by(EmployeeRow.id)
            .with_for_update(skip_locked=True)
        )
    ).all()
    completed = 0
    for employee in leavers:
        employee_id = employee.id
        try:
            async with session.begin_nested():
                await _complete_exit(session, employee)
        except LastAdmin:
            log.warning("exit_postponed", employee_id=str(employee_id), reason="last admin")
            continue
        completed += 1
    return completed


async def _complete_exit(session: AsyncSession, employee: EmployeeRow) -> None:
    # A real change of the record, so its version moves on.
    employee.status = EmployeeStatus.EXITED
    await session.flush()
    await audit.record(
        session,
        action="employee.exit_completed",
        entity_type="employee",
        entity_id=employee.id,
        before={"status": EmployeeStatus.NOTICE},
        after={"status": employee.status},
    )
    await deactivate_leaver(session, employee.id)
    await access_revoked(session, employee.id)
    await _record_exit(session, employee)


async def _record_exit(session: AsyncSession, employee: EmployeeRow) -> None:
    """Tell the person's manager that they have left."""
    await record_event(
        session,
        Topic.EMPLOYEE_EXITED,
        Aggregate("employee", employee.id),
        {
            "employee_id": employee.id,
            "employee_name": full_name(employee.first_name, employee.last_name),
            "manager_id": employee.manager_id,
            "exit_date": employee.exit_date,
        },
    )


async def in_subtree(session: AsyncSession, ancestor_id: uuid.UUID, person_id: uuid.UUID) -> bool:
    """Return whether `person_id` reports to `ancestor_id`, directly or not."""
    found = await session.scalar(
        select(ReportingClosure.depth).where(
            ReportingClosure.ancestor_id == ancestor_id,
            ReportingClosure.descendant_id == person_id,
            ReportingClosure.depth > 0,
        )
    )
    return found is not None


async def _lock_people(session: AsyncSession, *people: uuid.UUID | None) -> None:
    """Lock people's rows until the transaction ends, always in id order.

    A transfer locks the person and their new manager, a hire its manager and an exit the
    person leaving. Changes to the same people then wait for each other and see each other's
    result (a manager who left, a move that would make a cycle), and taking the locks in one
    order means two changes never deadlock.
    """
    wanted = sorted({person for person in people if person is not None})
    if wanted:
        await session.execute(
            select(EmployeeRow.id)
            .where(EmployeeRow.id.in_(wanted))
            .order_by(EmployeeRow.id)
            .with_for_update()
        )


async def _job_changes(
    session: AsyncSession, employee: EmployeeRow, transfer: Transfer
) -> dict[str, Any]:
    """Return the job fields a transfer really changes, after checking the new values exist."""
    changes: dict[str, Any] = {}
    department_id, location_id, manager_id = (
        transfer.department_id,
        transfer.location_id,
        transfer.manager_id,
    )
    if department_id is not None and department_id != employee.department_id:
        await _department(session, department_id, "/body/department_id")
        changes["department_id"] = department_id
    if location_id is not None and location_id != employee.location_id:
        await _location(session, location_id, "/body/location_id")
        changes["location_id"] = location_id
    if manager_id is not None and manager_id != employee.manager_id:
        await _check_new_manager(session, employee, manager_id)
        changes["manager_id"] = manager_id
    for field in ("title", "grade"):
        value = getattr(transfer, field)
        if value is not None and value != getattr(employee, field):
            changes[field] = value
    return changes


async def _check_new_manager(
    session: AsyncSession, employee: EmployeeRow, manager_id: uuid.UUID
) -> None:
    if manager_id == employee.id or await in_subtree(session, employee.id, manager_id):
        raise ReportingCycle(
            "The new manager reports to this person, directly or through others.",
            errors=[ProblemFieldError(pointer="/body/manager_id", detail="Reporting cycle")],
        )
    await _manager(session, manager_id, "/body/manager_id")


async def _flush_hierarchy_change(session: AsyncSession) -> None:
    """Flush a manager change; the database's cycle check becomes a `ReportingCycle`."""
    try:
        await session.flush()
    except IntegrityError as exc:
        if "reporting cycle" in str(exc.orig):
            raise ReportingCycle(
                "Another change made this a reporting cycle. Read the org chart again."
            ) from exc
        raise


async def _check_effective_date(
    session: AsyncSession, employee: EmployeeRow, effective_from: date
) -> None:
    """Refuse a transfer date in the future or before the last job change.

    Someone who has not started yet cannot be transferred at all: no date is both on or after
    their join date and not in the future, and their hire is what needs correcting.
    """
    pointer = "/body/effective_from"
    today = session_clock(session).today()
    if employee.join_date > today:
        raise ValidationFailed.for_field(
            pointer,
            f"This person has not started yet: they join on {employee.join_date.isoformat()}. "
            "Correct their hire instead of transferring them.",
        )
    if effective_from > today:
        raise ValidationFailed.for_field(
            pointer, "Transfers take effect today or earlier, not in the future."
        )
    earliest = await _last_job_change(session, employee)
    if effective_from < earliest:
        raise ValidationFailed.for_field(
            pointer, f"The date must be on or after {earliest.isoformat()}, the last job change."
        )


async def _check_exit_date(session: AsyncSession, employee: EmployeeRow, exit_date: date) -> None:
    """Refuse an exit dated before the person's last job change, which would rewrite their past."""
    earliest = await _last_job_change(session, employee)
    if exit_date < earliest:
        raise ValidationFailed.for_field(
            "/body/exit_date",
            f"The exit date must be on or after {earliest.isoformat()}, the last job change.",
        )


async def _last_job_change(session: AsyncSession, employee: EmployeeRow) -> date:
    """Return the date of the person's latest job change that has already taken effect.

    A row dated later has not happened yet, so it does not hold back a change made today: the
    exit of someone on notice, for example, must not stop moving them to a new manager first.
    Before any change has taken effect, this is the join date.
    """
    latest = await session.scalar(
        select(func.max(JobHistory.effective_from)).where(
            JobHistory.employee_id == employee.id,
            JobHistory.effective_from <= session_clock(session).today(),
        )
    )
    return employee.join_date if latest is None else max(latest, employee.join_date)


async def _next_code(session: AsyncSession) -> str:
    """Return the next free employee code; concurrent hires take turns."""
    lock_key = func.hashtextextended("verve.employee_code", 0)
    await session.execute(select(func.pg_advisory_xact_lock(lock_key)))
    highest = await session.scalar(
        select(func.max(cast(func.substr(EmployeeRow.code, len(CODE_PREFIX) + 1), Integer)))
    )
    number = FIRST_EMPLOYEE_NUMBER if highest is None else highest + 1
    return f"{CODE_PREFIX}{number:04d}"


async def _department(session: AsyncSession, department_id: uuid.UUID, pointer: str) -> Department:
    department = await session.get(Department, department_id)
    if department is None:
        raise ValidationFailed.for_field(pointer, "There is no such department.")
    return department


async def _location(session: AsyncSession, location_id: uuid.UUID, pointer: str) -> Location:
    location = await session.get(Location, location_id)
    if location is None:
        raise ValidationFailed.for_field(pointer, "There is no such office.")
    return location


async def _manager(session: AsyncSession, manager_id: uuid.UUID, pointer: str) -> EmployeeRow:
    """Return a new manager, refusing one who has left or is leaving.

    Someone on notice may leave only because nobody reports to them; a new report would be left
    without a manager on their last day.
    """
    manager = await session.get(EmployeeRow, manager_id)
    if manager is None or manager.status is EmployeeStatus.EXITED:
        raise ValidationFailed.for_field(pointer, "The manager does not exist or has left.")
    if manager.exit_date is not None:
        raise ValidationFailed.for_field(
            pointer,
            f"The manager is leaving (last day {manager.exit_date.isoformat()}): "
            "choose a manager who is staying.",
        )
    return manager


def _snapshot(employee: EmployeeRow, fields: Any) -> dict[str, Any]:
    return {field: getattr(employee, field) for field in fields}


def _empty_private_record(employee_id: uuid.UUID) -> EmployeePrivate:
    return EmployeePrivate(
        employee_id=employee_id,
        personal_email=None,
        phone=None,
        dob=None,
        address=None,
        emergency=None,
        bank_masked=None,
        pan_masked=None,
    )


def _job_history(employee: EmployeeRow, effective_from: date, reason: JobChange) -> JobHistory:
    return JobHistory(
        employee_id=employee.id,
        effective_from=effective_from,
        department_id=employee.department_id,
        title=employee.title,
        grade=employee.grade,
        manager_id=employee.manager_id,
        location_id=employee.location_id,
        reason=reason,
    )
