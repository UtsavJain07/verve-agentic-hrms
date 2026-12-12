"""Everything a run's compute needs, loaded in bulk: one query per table, then plain data.

The compute job reads the whole month at once, as the system, in one read transaction:

- the people whose employment overlaps the month (those who left before it are not paid);
- their office's state, their masked PAN and bank account (whether pay can be sent), and their
  title and grade at the month's end, from their job history;
- their pay revisions up to the month's end, and every salary structure;
- the holidays, attendance and approved leave of the month, with each leave type's `paid`;
- their payslips of final runs from a given month on: the financial year's, last month's and
  those of the ESI contribution period, with their professional tax and TDS.

It reads the month as the demo seed does, so a computed run and a seeded one agree: unpaid
leave counts at most one day a date, and a title is the last job change's by the month's end.
What it returns holds no database objects, so the pay engine works on it without I/O and a test
can build one by hand.
"""

import uuid
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal
from typing import Final

from sqlalchemy import ColumnElement, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from verve.core.workdays import InvalidRangeError, dates_between, is_weekend, working_days
from verve.modules.leave.models import LeaveRequest, LeaveType, RequestStatus
from verve.modules.org.cards import full_name
from verve.modules.org.models import (
    Compensation,
    Department,
    Employee,
    EmployeePrivate,
    JobHistory,
    Location,
)
from verve.modules.payroll.models import (
    FINAL_STATUSES,
    PayrollRun,
    Payslip,
    PayslipLine,
    SalaryStructure,
)
from verve.modules.payroll.periods import Month
from verve.modules.time.models import Attendance, AttendanceStatus, Holiday

# The payslip lines an earlier month's tax and professional tax are read from.
PT_CODE: Final = "PT"
TDS_CODE: Final = "TDS"
ZERO: Final = Decimal(0)
ONE_DAY: Final = Decimal(1)


@dataclass(frozen=True, slots=True)
class Person:
    """Someone the run pays, as they are now.

    Attributes:
        id: Their employee id.
        code: Their employee code; the compute works in this order.
        name: Their full name.
        title: Their title at the month's end.
        grade: Their grade at the month's end.
        department_id: Their department.
        department_name: Its name.
        location_id: Their office.
        location_name: Its name.
        state: The office's state code.
        join_date: Their first working day.
        exit_date: Their last working day, if known.
        bank_masked: Their masked bank account, if any.
        pan_masked: Their masked PAN, if any.
    """

    id: uuid.UUID
    code: str
    name: str
    title: str
    grade: str
    department_id: uuid.UUID
    department_name: str
    location_id: uuid.UUID
    location_name: str
    state: str
    join_date: date
    exit_date: date | None
    bank_masked: str | None
    pan_masked: str | None


@dataclass(frozen=True, slots=True)
class Revision:
    """One pay revision.

    Attributes:
        effective_from: The first day it applies.
        annual_ctc: The annual CTC.
        structure_id: Its structure; `None` means the default one.
    """

    effective_from: date
    annual_ctc: Decimal
    structure_id: uuid.UUID | None


@dataclass(frozen=True, slots=True)
class StructureInput:
    """A salary structure as the compute reads it.

    Attributes:
        id: Its id.
        name: Its name.
        basic_pct: Basic as a share of CTC.
        hra_pct_of_basic: HRA as a share of basic.
        employer_pf_in_ctc: Whether the employer's PF comes out of the CTC.
    """

    id: uuid.UUID
    name: str
    basic_pct: Decimal
    hra_pct_of_basic: Decimal
    employer_pf_in_ctc: bool


@dataclass(frozen=True, slots=True)
class EarlierPay:
    """One earlier payslip of a final run.

    Attributes:
        period: Its month, such as `2026-09`.
        gross: Its gross pay.
        professional_tax: Its professional tax; 0 without a PT line.
        tds: Its TDS; 0 without a TDS line.
        net: Its net pay.
        esi_eligible: Whether ESI applied.
    """

    period: str
    gross: Decimal
    professional_tax: Decimal
    tds: Decimal
    net: Decimal
    esi_eligible: bool


@dataclass(frozen=True, slots=True)
class RunInputs:
    """Everything one month's compute needs.

    Attributes:
        month: The month.
        as_of: Today in the company's time zone: days after it are not yet absences.
        people: The people paid, by employee code.
        revisions: Each person's pay revisions up to the month's end, oldest first.
        structures: Every salary structure, by id.
        default_structure: The default structure, if there is one.
        working_dates: Each office's working dates of the month: no weekends, no days off.
        attendance: Each person's attendance in the month, by date.
        unpaid_leave: Each person's approved unpaid leave in the month: 1 or 0.5 a date.
        leave_dates: The working dates of the month each person has approved leave on.
        earlier: Each person's payslips of final runs before the month, oldest first.
    """

    month: Month
    as_of: date
    people: tuple[Person, ...]
    revisions: Mapping[uuid.UUID, tuple[Revision, ...]]
    structures: Mapping[uuid.UUID, StructureInput]
    default_structure: StructureInput | None
    working_dates: Mapping[uuid.UUID, tuple[date, ...]]
    attendance: Mapping[uuid.UUID, Mapping[date, AttendanceStatus]]
    unpaid_leave: Mapping[uuid.UUID, Mapping[date, Decimal]]
    leave_dates: Mapping[uuid.UUID, frozenset[date]]
    earlier: Mapping[uuid.UUID, tuple[EarlierPay, ...]]


async def count_people(session: AsyncSession, month: Month) -> int:
    """Return how many people a run of `month` pays."""
    count = await session.scalar(
        select(func.count()).select_from(Employee).where(*_employed_in(month))
    )
    return count or 0


async def load_inputs(
    session: AsyncSession, month: Month, as_of: date, *, history_from: Month
) -> RunInputs:
    """Load what a run of `month` needs, in a session that sees every row (the system's).

    Args:
        session: A session in a `system` context.
        month: The month to pay.
        as_of: Today in the company's time zone.
        history_from: The first month whose final payslips the engine reads (see
            `calculate.history_start`).
    """
    people = await _with_jobs(session, month, await _people(session, month))
    ids = [person.id for person in people]
    structures = await _structures(session)
    holidays = await _days_off(session, month, {person.location_id for person in people})
    unpaid_leave, leave_dates = await _leave(session, month, people, holidays)
    return RunInputs(
        month=month,
        as_of=as_of,
        people=people,
        revisions=await _revisions(session, month, ids),
        structures={structure.id: structure for structure, _ in structures},
        default_structure=next((structure for structure, default in structures if default), None),
        working_dates={
            location: working_dates_of(month, days_off) for location, days_off in holidays.items()
        },
        attendance=await _attendance(session, month, ids),
        unpaid_leave=unpaid_leave,
        leave_dates=leave_dates,
        earlier=await _earlier(session, month, history_from, ids),
    )


def working_dates_of(month: Month, days_off: Iterable[date]) -> tuple[date, ...]:
    """Return the working dates of a month at an office: no weekends, no days off."""
    off = frozenset(days_off)
    return tuple(
        day
        for day in dates_between(month.start, month.end)
        if not is_weekend(day) and day not in off
    )


def _employed_in(month: Month) -> tuple[ColumnElement[bool], ...]:
    """The conditions "the person's employment overlaps the month"."""
    return (
        Employee.join_date <= month.end,
        or_(Employee.exit_date.is_(None), Employee.exit_date >= month.start),
    )


async def _people(session: AsyncSession, month: Month) -> tuple[Person, ...]:
    rows = await session.execute(
        select(
            Employee,
            Department.name,
            Location.name,
            Location.state_code,
            EmployeePrivate.bank_masked,
            EmployeePrivate.pan_masked,
        )
        .join(Department, Department.id == Employee.department_id)
        .join(Location, Location.id == Employee.location_id)
        .outerjoin(EmployeePrivate, EmployeePrivate.employee_id == Employee.id)
        .where(*_employed_in(month))
        .order_by(Employee.code)
    )
    return tuple(
        Person(
            id=employee.id,
            code=employee.code,
            name=full_name(employee.first_name, employee.last_name),
            title=employee.title,
            grade=employee.grade,
            department_id=employee.department_id,
            department_name=department,
            location_id=employee.location_id,
            location_name=location,
            state=state,
            join_date=employee.join_date,
            exit_date=employee.exit_date,
            bank_masked=bank,
            pan_masked=pan,
        )
        for employee, department, location, state, bank, pan in rows
    )


async def _with_jobs(
    session: AsyncSession, month: Month, people: tuple[Person, ...]
) -> tuple[Person, ...]:
    """The people with the title and grade of their last job change by the month's end."""
    rows = await session.execute(
        select(JobHistory.employee_id, JobHistory.title, JobHistory.grade)
        .where(
            JobHistory.employee_id.in_([person.id for person in people]),
            JobHistory.effective_from <= month.end,
        )
        .order_by(JobHistory.effective_from, JobHistory.title, JobHistory.grade)
    )
    # Later changes come later, so each person keeps their last one.
    jobs = {person: (title, grade) for person, title, grade in rows}
    return tuple(
        replace(person, title=jobs[person.id][0], grade=jobs[person.id][1])
        if person.id in jobs
        else person
        for person in people
    )


async def _revisions(
    session: AsyncSession, month: Month, ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, tuple[Revision, ...]]:
    rows = await session.scalars(
        select(Compensation)
        .where(Compensation.employee_id.in_(ids), Compensation.effective_from <= month.end)
        .order_by(Compensation.employee_id, Compensation.effective_from)
    )
    revisions: defaultdict[uuid.UUID, list[Revision]] = defaultdict(list)
    for row in rows:
        revisions[row.employee_id].append(
            Revision(row.effective_from, row.annual_ctc, row.structure_id)
        )
    return {person: tuple(found) for person, found in revisions.items()}


async def _structures(session: AsyncSession) -> list[tuple[StructureInput, bool]]:
    rows = await session.scalars(select(SalaryStructure))
    return [
        (
            StructureInput(
                id=row.id,
                name=row.name,
                basic_pct=row.basic_pct,
                hra_pct_of_basic=row.hra_pct_of_basic,
                employer_pf_in_ctc=row.employer_pf_in_ctc,
            ),
            row.is_default,
        )
        for row in rows
    ]


async def _days_off(
    session: AsyncSession, month: Month, locations: set[uuid.UUID]
) -> dict[uuid.UUID, frozenset[date]]:
    """Each office's days off in the month; optional holidays are working days."""
    rows = await session.execute(
        select(Holiday.location_id, Holiday.date).where(
            Holiday.location_id.in_(locations),
            Holiday.date >= month.start,
            Holiday.date <= month.end,
            Holiday.optional.is_(False),
        )
    )
    days: dict[uuid.UUID, set[date]] = {location: set() for location in locations}
    for location, day in rows:
        days[location].add(day)
    return {location: frozenset(found) for location, found in days.items()}


async def _attendance(
    session: AsyncSession, month: Month, ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, dict[date, AttendanceStatus]]:
    rows = await session.execute(
        select(Attendance.employee_id, Attendance.work_date, Attendance.status).where(
            Attendance.employee_id.in_(ids),
            Attendance.work_date >= month.start,
            Attendance.work_date <= month.end,
        )
    )
    attendance: defaultdict[uuid.UUID, dict[date, AttendanceStatus]] = defaultdict(dict)
    for person, day, status in rows:
        attendance[person][day] = status
    return dict(attendance)


async def _leave(
    session: AsyncSession,
    month: Month,
    people: Sequence[Person],
    days_off: Mapping[uuid.UUID, frozenset[date]],
) -> tuple[dict[uuid.UUID, dict[date, Decimal]], dict[uuid.UUID, frozenset[date]]]:
    """Each person's approved unpaid leave by date, and the dates with approved leave of any type.

    A leave's working days are counted at the person's office, so its weekends and days off
    are not leave; a half day counts 0.5, and a date never more than one day.
    """
    offices = {person.id: person.location_id for person in people}
    rows = await session.execute(
        select(LeaveRequest, LeaveType.paid)
        .join(LeaveType, LeaveType.id == LeaveRequest.leave_type_id)
        .where(
            LeaveRequest.employee_id.in_(list(offices)),
            LeaveRequest.status == RequestStatus.APPROVED,
            LeaveRequest.start_date <= month.end,
            LeaveRequest.end_date >= month.start,
        )
    )
    unpaid: defaultdict[uuid.UUID, dict[date, Decimal]] = defaultdict(dict)
    on_leave: defaultdict[uuid.UUID, set[date]] = defaultdict(set)
    for request, paid in rows:
        holidays = days_off.get(offices[request.employee_id], frozenset())
        try:
            taken = working_days(
                request.start_date, request.start_half, request.end_date, request.end_half, holidays
            )
        except InvalidRangeError:  # pragma: no cover - the database keeps ranges in order
            continue
        for day in taken.working_dates:
            if not month.start <= day <= month.end:
                continue
            on_leave[request.employee_id].add(day)
            if not paid:
                days = unpaid[request.employee_id]
                days[day] = min(days.get(day, ZERO) + taken.portion(day), ONE_DAY)
    return dict(unpaid), {person: frozenset(days) for person, days in on_leave.items()}


async def _earlier(
    session: AsyncSession, month: Month, since: Month, ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, tuple[EarlierPay, ...]]:
    """The payslips of final runs from `since` to the month before, with their PT and TDS."""
    final_runs = select(PayrollRun.id).where(
        PayrollRun.status.in_(FINAL_STATUSES),
        PayrollRun.period >= since.key,
        PayrollRun.period < month.key,
    )
    payslips = await session.execute(
        select(
            Payslip.id,
            Payslip.employee_id,
            Payslip.period,
            Payslip.gross,
            Payslip.net,
            Payslip.esi_eligible,
        )
        .where(Payslip.run_id.in_(final_runs), Payslip.employee_id.in_(ids))
        .order_by(Payslip.employee_id, Payslip.period)
    )
    lines = await session.execute(
        select(PayslipLine.payslip_id, PayslipLine.code, PayslipLine.amount).where(
            PayslipLine.run_id.in_(final_runs), PayslipLine.code.in_((PT_CODE, TDS_CODE))
        )
    )
    amounts: dict[tuple[uuid.UUID, str], Decimal] = {
        (payslip, code): amount for payslip, code, amount in lines
    }
    earlier: defaultdict[uuid.UUID, list[EarlierPay]] = defaultdict(list)
    for payslip, person, period, gross, net, esi_eligible in payslips:
        earlier[person].append(
            EarlierPay(
                period=period,
                gross=gross,
                professional_tax=amounts.get((payslip, PT_CODE), ZERO),
                tds=amounts.get((payslip, TDS_CODE), ZERO),
                net=net,
                esi_eligible=esi_eligible,
            )
        )
    return {person: tuple(found) for person, found in earlier.items()}
