"""The assistant's part of the demo data: a short week for one on-call rotation.

The seeded on-call policy says that a rotation needs at least five people. Arjun's team keeps one
rotation, so in the week after the anchor two engineers of that team are on approved leave on the
same two days: "who is out next week, and does that break our on-call policy?" then has an answer
worth giving.

The two are drawn, with a generator of this part's own, from Arjun's direct reports who could hold
the pager (grade L3 or above, past their first three months, here all week) and who have no other
leave that week; the personas are never picked. Their requests are written the way the services
would have written them: approved by Arjun, with the ledger debit, the availability row and the
`on_leave` days. The part reads the people already stored, so `verve seed --if-empty` adds it to a
company seeded before it existed; a company without such a team gets nothing.
"""

import random
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from typing import Final

from sqlalchemy import Integer, cast, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from verve.core.clock import COMPANY_TZ
from verve.core.db import session_clock
from verve.core.ids import IdFactory
from verve.core.workdays import Half, WorkingDays, is_weekend, working_days
from verve.modules.approvals.engine import APPROVAL_SLA, APPROVER_ROLES
from verve.modules.approvals.models import (
    Approval,
    ApprovalKind,
    ApprovalStatus,
    ApproverRule,
    SubjectType,
)
from verve.modules.identity.models import User
from verve.modules.identity.personas import PERSONA_EMAILS
from verve.modules.identity.schemas import Persona
from verve.modules.leave.ledger import consume_entry
from verve.modules.leave.models import (
    Availability,
    AvailabilityStatus,
    LeaveRequest,
    LeaveType,
    LedgerEntry,
    RequestStatus,
)
from verve.modules.leave.service import balance_of, pending_days
from verve.modules.org.models import Employee, EmployeeStatus
from verve.modules.time.models import Attendance, AttendanceSource, AttendanceStatus, Holiday
from verve.modules.time.service import ON_LEAVE_NOTE
from verve.seed.timeoff import LEDGER_REF, REASONS, REQUEST_CODE_FORMAT

ABSENT_PEOPLE: Final = 2
DAYS_OUT: Final = 2
# The rotation, as the on-call policy sets it out: grade L3 and up, after the first three months.
ROTATION_MIN_GRADE: Final = 3
ROTATION_MIN_TENURE: Final = timedelta(days=90)
WORKING_WEEK: Final = 5
# With a full working week, the two are out on Thursday and Friday.
FIRST_DAY_OUT: Final = 3
# Casual leave first; earned leave when the casual balance is short.
LEAVE_CODES: Final = ("CL", "EL")
OPEN_STATUSES: Final = (RequestStatus.PENDING, RequestStatus.APPROVED)
# Asked on the Wednesday before the anchor's week, decided the same afternoon.
ASKED_DAYS_BEFORE: Final = 5
ASKED_AT: Final = time(9, 40)
DECIDED_AFTER: Final = timedelta(hours=5)


@dataclass(frozen=True, slots=True)
class _Absence:
    """One planned absence: who, which leave, and the days it takes."""

    person: Employee
    leave_type: LeaveType
    working: WorkingDays
    start: date
    end: date


def next_week(anchor: date) -> list[date]:
    """Return Monday to Friday of the week after the anchor's."""
    monday = anchor + timedelta(days=7 - anchor.weekday())
    return [monday + timedelta(days=offset) for offset in range(WORKING_WEEK)]


def grade_number(grade: str) -> int:
    """Return the number of a grade such as `L4`; 0 for a grade without one."""
    digits = grade.removeprefix("L")
    return int(digits) if digits.isdigit() else 0


async def store_agent(session: AsyncSession, *, seed: int, anchor: date) -> None:
    """Write the assistant's part of the demo data.

    Args:
        session: A session of the schema owner, in a `system` context.
        seed: The company's seed; this part draws from generators of its own.
        anchor: "Today" for the seeded data.
    """
    arjun = await _employee_by_email(session, PERSONA_EMAILS[Persona.ARJUN])
    arjun_user = await _approving_user(session, arjun)
    if arjun is None or arjun_user is None:
        return
    week = next_week(anchor)
    rng = random.Random(f"{seed}:agent")  # noqa: S311 - reproducible on purpose
    candidates = await _rotation_members(session, arjun, week)
    rng.shuffle(candidates)
    absences = await _plan_absences(session, candidates, week)
    if len(absences) < ABSENT_PEOPLE:
        return
    clock = session_clock(session)
    ids = IdFactory(clock, random.Random(f"{seed}:agent:ids"), "seed")  # noqa: S311
    asked_at = datetime.combine(
        anchor - timedelta(days=ASKED_DAYS_BEFORE), ASKED_AT, tzinfo=COMPANY_TZ
    ).astimezone(UTC)
    number = await _highest_code_number(session)
    for absence in sorted(absences, key=lambda planned: planned.person.code):
        number += 1
        await _store_absence(
            session,
            absence,
            code=REQUEST_CODE_FORMAT.format(number),
            reason=rng.choice(REASONS[absence.leave_type.code]),
            approver=(arjun, arjun_user),
            asked_at=asked_at,
            ids=ids,
        )


async def _employee_by_email(session: AsyncSession, email: str) -> Employee | None:
    return await session.scalar(select(Employee).where(Employee.work_email == email))


async def _approving_user(session: AsyncSession, employee: Employee | None) -> User | None:
    """Return the employee's user when it can approve leave; `None` otherwise."""
    if employee is None or employee.status is EmployeeStatus.EXITED:
        return None
    return await session.scalar(
        select(User).where(
            User.employee_id == employee.id, User.is_active, User.role.in_(APPROVER_ROLES)
        )
    )


async def _rotation_members(
    session: AsyncSession, manager: Employee, week: list[date]
) -> list[Employee]:
    """Return the manager's direct reports who hold the pager and have no leave in the week.

    Ordered by code, so the part's own generator alone decides who is picked.
    """
    personas = set(PERSONA_EMAILS.values())
    reports = await session.scalars(
        select(Employee)
        .where(Employee.manager_id == manager.id, Employee.status != EmployeeStatus.EXITED)
        .order_by(Employee.code)
    )
    members = []
    for person in reports:
        on_rotation = (
            grade_number(person.grade) >= ROTATION_MIN_GRADE
            and person.join_date <= week[0] - ROTATION_MIN_TENURE
            and (person.exit_date is None or person.exit_date > week[-1])
        )
        if (
            on_rotation
            and person.work_email not in personas
            and not await _has_leave(session, person, week[0], week[-1])
        ):
            members.append(person)
    return members


async def _has_leave(session: AsyncSession, person: Employee, start: date, end: date) -> bool:
    """Whether a pending or approved request of the person touches the dates."""
    found = await session.scalar(
        select(LeaveRequest.id)
        .where(
            LeaveRequest.employee_id == person.id,
            LeaveRequest.status.in_(OPEN_STATUSES),
            LeaveRequest.start_date <= end,
            LeaveRequest.end_date >= start,
        )
        .limit(1)
    )
    return found is not None


async def _plan_absences(
    session: AsyncSession, candidates: list[Employee], week: list[date]
) -> list[_Absence]:
    """Plan the first two candidates who can take the same two working days off."""
    if len(candidates) < ABSENT_PEOPLE:
        return []
    chosen = candidates[:ABSENT_PEOPLE]
    days_off = {person.id: await _days_off(session, person, week) for person in chosen}
    common = [
        day
        for day in week
        if not is_weekend(day) and all(day not in off for off in days_off.values())
    ]
    if len(common) < DAYS_OUT:
        return []
    first = FIRST_DAY_OUT if len(common) >= FIRST_DAY_OUT + DAYS_OUT else 0
    start, end = common[first], common[first + DAYS_OUT - 1]
    absences = []
    for person in chosen:
        working = working_days(start, Half.FIRST, end, Half.SECOND, days_off[person.id])
        leave_type = await _leave_type_with_balance(session, person, working.days)
        if leave_type is None:
            return []
        absences.append(_Absence(person, leave_type, working, start, end))
    return absences


async def _days_off(session: AsyncSession, person: Employee, week: list[date]) -> frozenset[date]:
    """Return the holidays of the person's office in the week (optional ones are worked)."""
    holidays = await session.scalars(
        select(Holiday.date).where(
            Holiday.location_id == person.location_id,
            Holiday.date.between(week[0], week[-1]),
            Holiday.optional.is_(False),
        )
    )
    return frozenset(holidays)


async def _leave_type_with_balance(
    session: AsyncSession, person: Employee, days: Decimal
) -> LeaveType | None:
    """Return the first leave type of `LEAVE_CODES` whose available balance covers the days."""
    for code in LEAVE_CODES:
        leave_type = await session.scalar(select(LeaveType).where(LeaveType.code == code))
        if leave_type is None:
            continue
        balance = await balance_of(session, person.id, leave_type.id)
        waiting = await pending_days(session, person.id, leave_type.id)
        if balance - waiting >= days:
            return leave_type
    return None


async def _highest_code_number(session: AsyncSession) -> int:
    """Return the number of the highest request code, such as 42 for `LV-0042`; 0 for none."""
    prefix = REQUEST_CODE_FORMAT.split("{", 1)[0]
    highest = await session.scalar(
        select(func.max(cast(func.substr(LeaveRequest.code, len(prefix) + 1), Integer)))
    )
    return int(highest or 0)


async def _store_absence(  # noqa: PLR0913 - one keyword per value the request is written with
    session: AsyncSession,
    absence: _Absence,
    *,
    code: str,
    reason: str,
    approver: tuple[Employee, User],
    asked_at: datetime,
    ids: IdFactory,
) -> None:
    """Write an approved request with its approval, availability, debit and days on leave."""
    manager, manager_user = approver
    decided_at = asked_at + DECIDED_AFTER
    request_id = ids.new()
    session.add(
        LeaveRequest(
            id=request_id,
            code=code,
            employee_id=absence.person.id,
            leave_type_id=absence.leave_type.id,
            start_date=absence.start,
            end_date=absence.end,
            start_half=Half.FIRST,
            end_half=Half.SECOND,
            days=absence.working.days,
            reason=reason,
            status=RequestStatus.APPROVED,
            decided_at=decided_at,
            created_at=asked_at,
            updated_at=decided_at,
        )
    )
    session.add(
        Approval(
            id=ids.new(),
            subject_type=SubjectType.LEAVE_REQUEST,
            subject_id=request_id,
            kind=ApprovalKind.BUSINESS,
            requested_by=absence.person.id,
            approver_rule=ApproverRule.MANAGER,
            approver_id=manager.id,
            status=ApprovalStatus.APPROVED,
            decision_note=None,
            decided_by=manager_user.id,
            decided_at=decided_at,
            due_at=asked_at + APPROVAL_SLA,
            reminded_on=None,
            created_at=asked_at,
            updated_at=decided_at,
        )
    )
    await session.flush()
    session.add(
        Availability(
            request_id=request_id,
            employee_id=absence.person.id,
            starts_on=absence.start,
            ends_on=absence.end,
            half_day_start=False,
            half_day_end=False,
            status=AvailabilityStatus.APPROVED,
        )
    )
    debit = consume_entry(absence.working.days, absence.start)
    stamped = session_clock(session).now()
    session.add(
        LedgerEntry(
            id=ids.new(),
            employee_id=absence.person.id,
            leave_type_id=absence.leave_type.id,
            entry_type=debit.entry_type,
            days=debit.days,
            period=debit.period,
            ref_type=LEDGER_REF,
            ref_id=request_id,
            note=None,
            created_at=stamped,
        )
    )
    await session.flush()
    await _store_days_on_leave(session, absence, stamped=stamped, ids=ids)


async def _store_days_on_leave(
    session: AsyncSession, absence: _Absence, *, stamped: datetime, ids: IdFactory
) -> None:
    """Mark the leave's working days `on_leave`, keeping any day someone already recorded."""
    rows = [
        {
            "id": ids.new(),
            "employee_id": absence.person.id,
            "work_date": day,
            "status": AttendanceStatus.ON_LEAVE,
            "check_in": None,
            "check_out": None,
            "minutes": None,
            "mode": None,
            "source": AttendanceSource.SYSTEM,
            "note": ON_LEAVE_NOTE,
            "created_at": stamped,
            "updated_at": stamped,
            "version": 1,
        }
        for day in absence.working.working_dates
    ]
    await session.execute(pg_insert(Attendance).on_conflict_do_nothing(), rows)
