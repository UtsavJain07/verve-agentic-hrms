"""The payroll part of the demo data: the months before the anchor, run and paid.

If a rules file covers the anchor's financial year, every month from April of that year to the
month before the anchor's gets a run, computed by the engine in month order, so each month's tax
builds on the months before it, and state insurance cover carries over from the earlier months
of its contribution period. Everyone is on the Standard structure, the default: basic at half
the CTC, HRA at 40% of basic, the employer's provident fund inside the CTC. Each run is computed
on the first day after its month. Months before the seeded attendance window count only leave
as loss of pay: their working days read as present, since nobody's attendance was recorded then.

Meera computed each run and submitted it for review, accepting its anomalies with a note; Rohan
approved and finalized it, and marked it paid, all but the latest, which waits to be paid. Each
run is written while in review, then its results, and only then is it finalized: the database
refuses results for a final run. Last, someone in Pune closes their salary account and asks HR
to pay them into a new one, so the anchor month's run finds no account to pay them into: a high
anomaly to review.

The functions up to `seeded_history` need no database: which months to seed, a person's month as
the engine takes it, and the history itself. `stored_people` reads everyone as the part pays
them, and `store_payroll` writes the part, with random and id streams of its own, so the earlier
parts' rows stay as they are. A database whose payroll is already in use, with a salary
structure or a run, is left alone.
"""

import random
import uuid
from collections import defaultdict
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from typing import Any, Final

from sqlalchemy import func, insert, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from verve.core.clock import COMPANY_TZ, FROZEN_START_TIME
from verve.core.config import PayrollRulesSettings
from verve.core.db import session_clock
from verve.core.ids import IdFactory
from verve.core.models import Base
from verve.core.payroll_rules import load_payroll_rules
from verve.core.workdays import dates_between, is_weekend, working_days
from verve.modules.approvals.engine import APPROVAL_SLA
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
from verve.modules.leave.models import LeaveRequest, LeaveType, RequestStatus
from verve.modules.org.cards import full_name
from verve.modules.org.models import (
    Compensation,
    Department,
    Employee,
    EmployeePrivate,
    EmployeeStatus,
    JobHistory,
    Location,
)
from verve.modules.payroll import models as tables
from verve.modules.payroll.engine.anomalies import detect_anomalies
from verve.modules.payroll.engine.attendance import summarise_attendance
from verve.modules.payroll.engine.payslip import compute_payslip
from verve.modules.payroll.engine.records import (
    basis_record,
    component_records,
    department_records,
    tax_record,
)
from verve.modules.payroll.engine.split import pay_changed, pay_segments
from verve.modules.payroll.engine.summary import summarise_run
from verve.modules.payroll.engine.tax import EarlierPayslip, tax_to_date
from verve.modules.payroll.engine.types import (
    Anomaly,
    AnomalyRule,
    AttendanceSummary,
    EmployeeFacts,
    LineCode,
    PayRevision,
    PayrollInputError,
    Payslip,
    Period,
    RunSummary,
    Structure,
)
from verve.modules.payroll.rules import Rules, RulesBook
from verve.modules.time.models import Attendance, AttendanceStatus, Holiday
from verve.seed.timeoff import ATTENDANCE_DAYS

# The Standard salary structure everyone is on. Its shares have the four places their columns
# store, so the rates in the seeded line bases read as a compute's, which reads the table.
STANDARD_NAME: Final = "Standard"
STANDARD_BASIC_PCT: Final = Decimal("0.5000")
STANDARD_HRA_PCT_OF_BASIC: Final = Decimal("0.4000")
STANDARD_EMPLOYER_PF_IN_CTC: Final = True


def standard_structure(structure_id: uuid.UUID) -> Structure:
    """Return the Standard structure as the engine takes it, under its stored id."""
    return Structure(
        structure_id,
        STANDARD_NAME,
        STANDARD_BASIC_PCT,
        STANDARD_HRA_PCT_OF_BASIC,
        STANDARD_EMPLOYER_PF_IN_CTC,
    )


def seeded_periods(anchor: date, book: RulesBook) -> tuple[Period, ...]:
    """Return the months to seed: April of the anchor's financial year to the month before it.

    Args:
        anchor: "Today" for the seeded data.
        book: The rules files; without one for the anchor's financial year, nothing is seeded.

    Returns:
        The months, oldest first; none in April, or when no rules file covers the year.
    """
    current = Period.of(anchor)
    if book.get(current.fy) is None:
        return ()
    first = current.fy_first
    return tuple(first.shift(ahead) for ahead in range(first.months_left(current) - 1))


def attendance_window_start(anchor: date) -> date:
    """Return the first day the time-and-leave part seeds attendance for."""
    day = anchor
    for _ in range(ATTENDANCE_DAYS):
        day -= timedelta(days=1)
        while is_weekend(day):
            day -= timedelta(days=1)
    return day


def computed_on(period: Period) -> date:
    """Return the day a seeded run was computed: the first day after its month."""
    return period.end + timedelta(days=1)


def counted_on(period: Period, today: date | None = None) -> date:
    """Return the day a month's days are counted on: the first day after it, or `today` if earlier.

    A seeded month is computed the day after it ends. The anchor's own month has not ended: the
    compute job counts it on the clock's date, and so does the seed's check of that month.
    """
    after = computed_on(period)
    return after if today is None else min(after, today)


def working_dates(period: Period, holidays: Collection[date]) -> tuple[date, ...]:
    """Return a month's working dates at an office: weekdays that are not its holidays.

    Args:
        period: The month.
        holidays: The office's holidays; optional ones are working days and stay out.
    """
    return tuple(
        day
        for day in dates_between(period.start, period.end)
        if not is_weekend(day) and day not in holidays
    )


@dataclass(frozen=True, slots=True)
class SeedPerson:
    """A stored person, with everything the engine needs to pay them.

    Attributes:
        facts: Who they are, as the engine takes it.
        code: Their employee code; runs compute people in code order.
        revisions: Their pay revisions.
        attendance: Their attendance status by date.
        unpaid_leave: Their approved unpaid leave by date: 1 a whole day, 0.5 a half.
        leave_dates: Dates with approved leave of any type.
        holidays: Their office's holidays, optional ones left out.
    """

    facts: EmployeeFacts
    code: str
    revisions: tuple[PayRevision, ...]
    attendance: Mapping[date, AttendanceStatus]
    unpaid_leave: Mapping[date, Decimal]
    leave_dates: frozenset[date]
    holidays: frozenset[date]

    def employed_in(self, period: Period) -> bool:
        """Whether their employment overlaps `period`."""
        exit_date = self.facts.exit_date
        return self.facts.join_date <= period.end and (
            exit_date is None or exit_date >= period.start
        )

    def employed_on(self, day: date) -> bool:
        """Whether `day` is within their employment."""
        exit_date = self.facts.exit_date
        return self.facts.join_date <= day and (exit_date is None or day <= exit_date)


def person_month(
    person: SeedPerson,
    period: Period,
    *,
    window_start: date,
    rules: Rules,
    today: date | None = None,
) -> AttendanceSummary:
    """Count a person's month, reading their working days before the attendance window as present.

    Args:
        person: The person.
        period: The month.
        window_start: The first day with seeded attendance.
        rules: The rules of the month.
        today: The day it is counted on, when the month has not ended (see `counted_on`).

    Returns:
        The month's days, as the engine takes them.
    """
    working = working_dates(period, person.holidays)
    attendance = {
        day: AttendanceStatus.PRESENT
        for day in working
        if day < window_start and person.employed_on(day)
    }
    attendance.update(person.attendance)
    return summarise_attendance(
        period=period,
        as_of=counted_on(period, today),
        join_date=person.facts.join_date,
        exit_date=person.facts.exit_date,
        working_dates=working,
        attendance=attendance,
        unpaid_leave=person.unpaid_leave,
        leave_dates=person.leave_dates,
        rules=rules,
    )


@dataclass(frozen=True, slots=True)
class SeededMonth:
    """One seeded run's results.

    Attributes:
        period: The month.
        rules_version: The rules it was computed under.
        payslips: The payslips, in employee code order.
        anomalies: Every anomaly raised, people in code order.
        summary: The run's totals.
    """

    period: Period
    rules_version: str
    payslips: tuple[Payslip, ...]
    anomalies: tuple[Anomaly, ...]
    summary: RunSummary


def seeded_history(
    people: Sequence[SeedPerson],
    periods: Sequence[Period],
    book: RulesBook,
    *,
    window_start: date,
    today: date | None = None,
) -> tuple[SeededMonth, ...]:
    """Compute the seeded months in order, each person's year to date carried from month to month.

    Args:
        people: Everyone stored; each month pays those employed in it.
        periods: The months, oldest first (see `seeded_periods`); the anchor's own month may
            follow them, to compute it as the compute job would.
        book: The rules files.
        window_start: The first day with seeded attendance (see `attendance_window_start`).
        today: The anchor, when the months include its own: that month is counted on it.

    Returns:
        One result per month. A person the engine refuses gets a `compute_error` anomaly and no
        payslip, as in a computed run.

    Raises:
        ValueError: If no rules file covers one of the months.
    """
    earlier: dict[uuid.UUID, list[EarlierPayslip]] = defaultdict(list)
    departments = {person.facts.id: person.facts.department_id for person in people}
    ordered = sorted(people, key=lambda person: person.code)
    months: list[SeededMonth] = []
    for period in periods:
        rules = book.get(period.fy)
        if rules is None:
            raise ValueError(f"No payroll rules cover {period}.")
        payslips: list[Payslip] = []
        anomalies: list[Anomaly] = []
        for person in ordered:
            if not person.employed_in(period):
                continue
            summary = person_month(
                person, period, window_start=window_start, rules=rules, today=today
            )
            so_far = tax_to_date(period, earlier[person.facts.id], rules)
            payslip: Payslip | None = None
            error: PayrollInputError | None = None
            try:
                payslip = compute_payslip(
                    person.facts,
                    pay_segments(person.revisions, period),
                    period,
                    summary,
                    rules,
                    tax_to_date=so_far,
                )
            except PayrollInputError as refused:
                error = refused
            anomalies.extend(
                detect_anomalies(
                    payslip,
                    error=error,
                    previous=so_far.previous,
                    comp_changed=pay_changed(person.revisions, period),
                    attendance=summary,
                    has_bank=person.facts.has_bank,
                    rules=rules,
                )
            )
            if payslip is not None:
                payslips.append(payslip)
                earlier[person.facts.id].append(_earlier(payslip))
        months.append(
            SeededMonth(
                period=period,
                rules_version=rules.version,
                payslips=tuple(payslips),
                anomalies=tuple(anomalies),
                summary=summarise_run(payslips, departments),
            )
        )
    return tuple(months)


def _earlier(payslip: Payslip) -> EarlierPayslip:
    return EarlierPayslip(
        period=payslip.period,
        gross=payslip.gross,
        professional_tax=payslip.amount(LineCode.PT),
        tds=payslip.amount(LineCode.TDS),
        net=payslip.net,
        esi_eligible=payslip.esi_eligible,
    )


# Writing the part

# Why HR accepted each kind of anomaly before sending the run for review.
ACCEPT_NOTES: Final = {
    AnomalyRule.NET_CHANGE: "Checked: the change follows the month's paid days and pay.",
    AnomalyRule.NET_NOT_POSITIVE: "Checked: nothing is due this month after the deductions.",
    AnomalyRule.LOP_OVER: "Checked: the unpaid days match the attendance and leave records.",
    AnomalyRule.TDS_JUMP: "Checked: the tax follows the year's projected income.",
    AnomalyRule.ESI_FLIP: "Checked: state insurance follows the contribution period.",
    AnomalyRule.MISSING_BANK: "Bank details are on their way; the pay waits for them.",
    AnomalyRule.PRORATION_MISMATCH: "Checked: the records outside employment were corrections.",
    AnomalyRule.COMPUTE_ERROR: "Left out of this run; paid separately once the record is fixed.",
}
BANK_CHANGE_CITY: Final = "Pune"
BANK_CHANGE_REASON: Final = "My old salary account is closed; please pay me into the new one."
MASKED_DIGITS: Final = 8  # the masked part of an account number


@dataclass(frozen=True, slots=True)
class StoredPerson:
    """A person as the database holds them, with what their payslips record besides pay.

    Attributes:
        person: Their pay, attendance and leave, as the history takes them.
        name: Their full name.
        status: Whether they are active, serving notice or gone.
        department_name: Their department's name.
        location_id: Their office.
        location_name: Its name.
        city: Its city.
        pan_masked: Their masked PAN.
        bank_masked: Their masked bank account, if one is on record.
        user_id: Their sign-in, if they have one.
        persona: Whether they are one of the demo personas.
        jobs: Their title and grade from each job change, oldest first.
        title: Their title today.
        grade: Their grade today.
    """

    person: SeedPerson
    name: str
    status: EmployeeStatus
    department_name: str
    location_id: uuid.UUID
    location_name: str
    city: str
    pan_masked: str | None
    bank_masked: str | None
    user_id: uuid.UUID | None
    persona: bool
    jobs: tuple[tuple[date, str, str], ...]
    title: str
    grade: str

    def job_on(self, day: date) -> tuple[str, str]:
        """Return their title and grade on `day`: the last job change by then, else today's."""
        held = [(title, grade) for since, title, grade in self.jobs if since <= day]
        return held[-1] if held else (self.title, self.grade)


@dataclass(frozen=True, slots=True)
class RunTimes:
    """When each step of a seeded run happened.

    Attributes:
        created: When Meera created the run.
        requested: When Meera asked for the compute.
        computed: When its results were written.
        reviewed: When Meera accepted its anomalies.
        submitted: When Meera sent it for review.
        finalized: When Rohan approved and finalized it.
        paid: When Rohan marked it paid; `None` for the latest run.
    """

    created: datetime
    requested: datetime
    computed: datetime
    reviewed: datetime
    submitted: datetime
    finalized: datetime
    paid: datetime | None


@dataclass(frozen=True, slots=True)
class HrUser:
    """An HR persona's user and employee record."""

    user_id: uuid.UUID
    employee_id: uuid.UUID


@dataclass(slots=True)
class _Days:
    """The months' attendance and approved leave, by employee id."""

    attendance: dict[uuid.UUID, dict[date, AttendanceStatus]] = field(
        default_factory=lambda: defaultdict(dict)
    )
    unpaid: dict[uuid.UUID, dict[date, Decimal]] = field(default_factory=lambda: defaultdict(dict))
    leave: dict[uuid.UUID, set[date]] = field(default_factory=lambda: defaultdict(set))


async def stored_people(
    session: AsyncSession, structure: Structure, periods: Sequence[Period]
) -> dict[uuid.UUID, StoredPerson]:
    """Read everyone in the database as the payroll part pays them, in employee code order.

    Args:
        session: A session that sees everyone, such as the schema owner's.
        structure: The structure every pay revision uses.
        periods: The months whose attendance and approved leave to read, oldest first.

    Returns:
        Everyone, by employee id, with their pay, jobs, office days, attendance and leave.
    """
    departments = dict((await session.execute(select(Department.id, Department.name))).all())
    offices = {
        row.id: row
        for row in await session.execute(
            select(Location.id, Location.name, Location.city, Location.state_code)
        )
    }
    holidays: dict[uuid.UUID, set[date]] = defaultdict(set)
    for location_id, day in await session.execute(
        select(Holiday.location_id, Holiday.date).where(Holiday.optional.is_(False))
    ):
        holidays[location_id].add(day)
    pay: dict[uuid.UUID, list[PayRevision]] = defaultdict(list)
    for employee_id, effective_from, annual_ctc in await session.execute(
        select(
            Compensation.employee_id, Compensation.effective_from, Compensation.annual_ctc
        ).order_by(Compensation.effective_from)
    ):
        pay[employee_id].append(PayRevision(effective_from, annual_ctc, structure))
    jobs: dict[uuid.UUID, list[tuple[date, str, str]]] = defaultdict(list)
    for employee_id, effective_from, title, grade in await session.execute(
        select(
            JobHistory.employee_id, JobHistory.effective_from, JobHistory.title, JobHistory.grade
        )
    ):
        jobs[employee_id].append((effective_from, title, grade))
    private = {
        row.employee_id: row
        for row in await session.execute(
            select(
                EmployeePrivate.employee_id, EmployeePrivate.bank_masked, EmployeePrivate.pan_masked
            )
        )
    }
    users = {
        row.employee_id: row
        for row in await session.execute(select(User.id, User.email, User.employee_id))
        if row.employee_id is not None
    }
    days = await _stored_days(session, periods, holidays)
    personas = set(PERSONA_EMAILS.values())
    people: dict[uuid.UUID, StoredPerson] = {}
    for row in await session.execute(
        select(
            Employee.id,
            Employee.code,
            Employee.first_name,
            Employee.last_name,
            Employee.title,
            Employee.grade,
            Employee.department_id,
            Employee.location_id,
            Employee.status,
            Employee.join_date,
            Employee.exit_date,
        ).order_by(Employee.code)
    ):
        office = offices[row.location_id]
        record = private.get(row.id)
        user = users.get(row.id)
        bank = None if record is None else record.bank_masked
        facts = EmployeeFacts(
            row.id,
            row.department_id,
            office.state_code,
            row.join_date,
            row.exit_date,
            has_bank=bank is not None,
        )
        people[row.id] = StoredPerson(
            person=SeedPerson(
                facts=facts,
                code=row.code,
                revisions=tuple(pay[row.id]),
                attendance=days.attendance[row.id],
                unpaid_leave=days.unpaid[row.id],
                leave_dates=frozenset(days.leave[row.id]),
                holidays=frozenset(holidays[row.location_id]),
            ),
            name=full_name(row.first_name, row.last_name),
            status=row.status,
            department_name=departments[row.department_id],
            location_id=row.location_id,
            location_name=office.name,
            city=office.city,
            pan_masked=None if record is None else record.pan_masked,
            bank_masked=bank,
            user_id=None if user is None else user.id,
            persona=user is not None and user.email in personas,
            jobs=tuple(sorted(jobs[row.id])),
            title=row.title,
            grade=row.grade,
        )
    return people


async def _stored_days(
    session: AsyncSession, periods: Sequence[Period], holidays: Mapping[uuid.UUID, Collection[date]]
) -> _Days:
    """Read the months' attendance and approved leave; unpaid leave by the day, at most one."""
    days = _Days()
    if not periods:
        return days
    first, last = periods[0].start, periods[-1].end
    for employee_id, day, status in await session.execute(
        select(Attendance.employee_id, Attendance.work_date, Attendance.status).where(
            Attendance.work_date.between(first, last)
        )
    ):
        days.attendance[employee_id][day] = status
    offices = dict((await session.execute(select(Employee.id, Employee.location_id))).all())
    for request in await session.execute(
        select(
            LeaveRequest.employee_id,
            LeaveRequest.start_date,
            LeaveRequest.start_half,
            LeaveRequest.end_date,
            LeaveRequest.end_half,
            LeaveType.paid,
        )
        .join(LeaveType, LeaveType.id == LeaveRequest.leave_type_id)
        .where(
            LeaveRequest.status == RequestStatus.APPROVED,
            LeaveRequest.start_date <= last,
            LeaveRequest.end_date >= first,
        )
    ):
        taken = working_days(
            request.start_date,
            request.start_half,
            request.end_date,
            request.end_half,
            holidays.get(offices[request.employee_id], ()),
        )
        days.leave[request.employee_id].update(taken.working_dates)
        if not request.paid:
            unpaid = days.unpaid[request.employee_id]
            for day in taken.working_dates:
                unpaid[day] = min(unpaid.get(day, Decimal(0)) + taken.portion(day), Decimal(1))
    return days


def _local(day: date, moment: time) -> datetime:
    """Return a company-time moment of `day` as an instant in UTC."""
    return datetime.combine(day, moment, tzinfo=COMPANY_TZ).astimezone(UTC)


class PayrollSeed:
    """Writes the payroll part for the people in the session's database.

    Args:
        session: A session of the schema owner, in a `system` context.
        seed: The random seed.
        anchor: "Today" for the seeded data.
    """

    def __init__(self, session: AsyncSession, *, seed: int, anchor: date) -> None:
        self._session = session
        self._anchor = anchor
        self._now = _local(anchor, FROZEN_START_TIME)
        # Generators of its own, so this part's rows do not depend on what was seeded before.
        self._rng = random.Random(f"{seed}:payroll")  # noqa: S311 - reproducible on purpose
        clock = session_clock(session)
        self._ids = IdFactory(clock, random.Random(f"{seed}:payroll:ids"), "seed")  # noqa: S311
        self._written = 0

    async def store(self) -> int:
        """Write the part; return how many rows it wrote."""
        if await self._in_use():
            return 0
        book = load_payroll_rules(PayrollRulesSettings().payroll_rules_dir)
        structure = standard_structure(self._ids.new())
        await self._insert(
            tables.SalaryStructure,
            [
                {
                    "id": structure.id,
                    "name": structure.name,
                    "basic_pct": structure.basic_pct,
                    "hra_pct_of_basic": structure.hra_pct_of_basic,
                    "employer_pf_in_ctc": structure.employer_pf_in_ctc,
                    "is_default": True,
                    "active": True,
                    "created_at": self._now,
                    "updated_at": self._now,
                    "version": 1,
                }
            ],
        )
        periods = seeded_periods(self._anchor, book)
        people = await stored_people(self._session, structure, periods)
        history = seeded_history(
            [stored.person for stored in people.values()],
            periods,
            book,
            window_start=attendance_window_start(self._anchor),
        )
        closed: datetime | None = None
        if history:
            meera, rohan = await self._hr_users()
            for number, month in enumerate(history, start=1):
                closed = await self._store_run(
                    month,
                    people,
                    structure,
                    preparer=meera,
                    finalizer=rohan,
                    paid=number < len(history),
                )
        await self._store_bank_change(people, after=closed)
        return self._written

    async def _in_use(self) -> bool:
        """Whether someone has used payroll: a salary structure or a run exists."""
        structures = select(func.count()).select_from(tables.SalaryStructure)
        runs = select(func.count()).select_from(tables.PayrollRun)
        return bool(await self._session.scalar(structures) or await self._session.scalar(runs))

    async def _insert(self, table: type[Base], rows: Sequence[Mapping[str, Any]]) -> None:
        if rows:
            await self._session.execute(insert(table), list(rows))
            self._written += len(rows)

    async def _hr_users(self) -> tuple[HrUser, HrUser]:
        """Return Meera's and Rohan's users: Meera prepares each run and Rohan finalizes it.

        Raises:
            LookupError: If either has no user with an employee record.
        """
        found: list[HrUser] = []
        for persona in (Persona.MEERA, Persona.ROHAN):
            row = (
                await self._session.execute(
                    select(User.id, User.employee_id).where(User.email == PERSONA_EMAILS[persona])
                )
            ).first()
            if row is None or row.employee_id is None:
                raise LookupError(f"The payroll seed needs {persona.value}'s user and employee.")
            found.append(HrUser(row.id, row.employee_id))
        meera, rohan = found
        return meera, rohan

    # Writing runs

    def _times(self, period: Period, *, paid: bool) -> RunTimes:
        """The run's steps on the morning after its month, before "now" for the latest run."""
        created = _local(computed_on(period), time(9, 0)) + timedelta(
            minutes=self._rng.randint(0, 20)
        )
        steps = [
            timedelta(minutes=2),
            timedelta(minutes=1),
            timedelta(minutes=self._rng.randint(10, 30)),
            timedelta(minutes=15),
            timedelta(minutes=self._rng.randint(60, 180)),
        ]
        moments = [created]
        for step in steps:
            moments.append(moments[-1] + step)
        # A month that ended just before the anchor was run this morning, before ten.
        late = moments[-1] - (self._now - timedelta(minutes=5))
        if late > timedelta(0):
            moments = [moment - late for moment in moments]
        created, requested, computed, reviewed, submitted, finalized = moments
        return RunTimes(
            created=created,
            requested=requested,
            computed=computed,
            reviewed=reviewed,
            submitted=submitted,
            finalized=finalized,
            paid=finalized + timedelta(days=1) if paid else None,
        )

    async def _store_run(  # noqa: PLR0913 - the month, its people and who did what
        self,
        month: SeededMonth,
        people: Mapping[uuid.UUID, StoredPerson],
        structure: Structure,
        *,
        preparer: HrUser,
        finalizer: HrUser,
        paid: bool,
    ) -> datetime:
        """Write a run in review, its results, then finalize it, and pay it unless `paid` is off.

        Returns:
            When the run was finalized.
        """
        times = self._times(month.period, paid=paid)
        run_id = self._ids.new()
        computed_people = len(month.payslips) + sum(
            1 for anomaly in month.anomalies if anomaly.rule is AnomalyRule.COMPUTE_ERROR
        )
        await self._insert(
            tables.PayrollRun,
            [
                {
                    "id": run_id,
                    "period": month.period.key,
                    "fy": f"FY{month.period.fy}",
                    "status": tables.PayrollRunStatus.IN_REVIEW,
                    "rules_version": month.rules_version,
                    "created_by": preparer.user_id,
                    "compute_requested_at": times.requested,
                    "compute_token": uuid.UUID(int=self._rng.getrandbits(128), version=4),
                    "computed_by": preparer.user_id,
                    "computed_at": times.computed,
                    "progress_done": computed_people,
                    "progress_total": computed_people,
                    "last_error": None,
                    "submitted_by": preparer.user_id,
                    "submitted_at": times.submitted,
                    "finalized_by": None,
                    "finalized_at": None,
                    "paid_by": None,
                    "paid_at": None,
                    "created_at": times.created,
                    "updated_at": times.submitted,
                    "version": 1,
                }
            ],
        )
        await self._store_results(
            run_id, month, people=people, structure=structure, times=times, preparer=preparer
        )
        await self._step(
            run_id,
            status=tables.PayrollRunStatus.FINALIZED,
            finalized_by=finalizer.user_id,
            finalized_at=times.finalized,
            updated_at=times.finalized,
        )
        if times.paid is not None:
            await self._step(
                run_id,
                status=tables.PayrollRunStatus.PAID,
                paid_by=finalizer.user_id,
                paid_at=times.paid,
                updated_at=times.paid,
            )
        await self._insert(
            Approval,
            [
                {
                    "id": self._ids.new(),
                    "subject_type": SubjectType.PAYROLL_RUN,
                    "subject_id": run_id,
                    "kind": ApprovalKind.BUSINESS,
                    "requested_by": preparer.employee_id,
                    "approver_rule": ApproverRule.HR,
                    "approver_id": None,
                    "status": ApprovalStatus.APPROVED,
                    "decision_note": None,
                    "decided_by": finalizer.user_id,
                    "decided_at": times.finalized,
                    "due_at": times.submitted + APPROVAL_SLA,
                    "reminded_on": None,
                    "created_at": times.submitted,
                    "updated_at": times.finalized,
                    "version": 1,
                }
            ],
        )
        return times.finalized

    async def _step(self, run_id: uuid.UUID, **values: Any) -> None:
        """Move a run on, as the services do: one statement that bumps its version."""
        await self._session.execute(
            update(tables.PayrollRun)
            .where(tables.PayrollRun.id == run_id)
            .values(version=tables.PayrollRun.version + 1, **values)
            .execution_options(synchronize_session=False)
        )

    async def _store_results(  # noqa: PLR0913 - a run's results need all of these
        self,
        run_id: uuid.UUID,
        month: SeededMonth,
        *,
        people: Mapping[uuid.UUID, StoredPerson],
        structure: Structure,
        times: RunTimes,
        preparer: HrUser,
    ) -> None:
        """Write a run's payslips with their lines, its totals and its accepted anomalies."""
        stamped = {"created_at": times.computed, "updated_at": times.computed, "version": 1}
        payslips: list[dict[str, Any]] = []
        lines: list[dict[str, Any]] = []
        for payslip in month.payslips:
            stored = people[payslip.employee_id]
            payslip_id = self._ids.new()
            payslips.append(
                {
                    "id": payslip_id,
                    "run_id": run_id,
                    **self._snapshot(stored, month.period, structure),
                    **_pay_columns(payslip),
                    **stamped,
                }
            )
            for group in (payslip.earnings, payslip.deductions, payslip.employer):
                lines.extend(
                    {
                        "id": self._ids.new(),
                        "run_id": run_id,
                        "payslip_id": payslip_id,
                        "kind": tables.LineKind(line.kind.value),
                        "code": line.code.value,
                        "label": line.label,
                        "amount": line.amount,
                        "basis": basis_record(line.basis),
                        "sort_order": place,
                        **stamped,
                    }
                    for place, line in enumerate(group, start=1)
                )
        await self._insert(tables.Payslip, payslips)
        await self._insert(tables.PayslipLine, lines)
        await self._insert(tables.PayrollRunTotals, [_totals(run_id, month, people, times)])
        await self._insert(
            tables.PayrollAnomaly,
            [
                {
                    "id": self._ids.new(),
                    "run_id": run_id,
                    "employee_id": anomaly.employee_id,
                    "rule": tables.AnomalyRule(anomaly.rule.value),
                    "severity": tables.AnomalySeverity(anomaly.severity.value),
                    "details": dict(anomaly.details),
                    "status": tables.AnomalyStatus.ACCEPTED,
                    "note": ACCEPT_NOTES[anomaly.rule],
                    "decided_by": preparer.user_id,
                    "decided_at": times.reviewed,
                    "created_at": times.computed,
                    "updated_at": times.reviewed,
                    "version": 1,
                }
                for anomaly in month.anomalies
            ],
        )

    @staticmethod
    def _snapshot(stored: StoredPerson, period: Period, structure: Structure) -> dict[str, Any]:
        """The person as their payslip of `period` records them."""
        facts = stored.person.facts
        title, grade = stored.job_on(period.end)
        return {
            "employee_id": facts.id,
            "period": period.key,
            "employee_code": stored.person.code,
            "employee_name": stored.name,
            "title": title,
            "grade": grade,
            "department_id": facts.department_id,
            "department_name": stored.department_name,
            "location_id": stored.location_id,
            "location_name": stored.location_name,
            "state": facts.state,
            "structure_id": structure.id,
            "structure_name": structure.name,
            "pan_masked": stored.pan_masked,
            "bank_masked": stored.bank_masked,
        }

    # The bank account

    async def _store_bank_change(
        self, people: Mapping[uuid.UUID, StoredPerson], *, after: datetime | None
    ) -> None:
        """Clear one Pune employee's bank account and file their change of it, waiting for HR.

        They ask the evening before the anchor, after the latest run was finalized, so its payslip
        keeps their old account. On the first of a month that run was finalized this morning, so
        they ask a few minutes after it instead.
        """
        month_start = Period.of(self._anchor).start
        candidates = [
            stored
            for stored in people.values()
            if stored.city == BANK_CHANGE_CITY
            and not stored.persona
            and stored.status is EmployeeStatus.ACTIVE
            and stored.person.facts.join_date < month_start
            and stored.user_id is not None
            and stored.bank_masked is not None
        ]
        if not candidates:
            return
        chosen = self._rng.choice(candidates)
        employee_id = chosen.person.facts.id
        asked = _local(self._anchor - timedelta(days=1), time(17, 0)) + timedelta(
            minutes=self._rng.randint(0, 90)
        )
        if after is not None and asked <= after:
            # Runs are finalized at least five minutes before "now".
            asked = after + timedelta(minutes=self._rng.randint(1, 4))
        change_id = self._ids.new()
        await self._insert(
            tables.BankChangeRequest,
            [
                {
                    "id": change_id,
                    "employee_id": employee_id,
                    "account_masked": "X" * MASKED_DIGITS + f"{self._rng.randrange(10_000):04d}",
                    "reason": BANK_CHANGE_REASON,
                    "status": tables.BankChangeStatus.PENDING,
                    "decided_at": None,
                    "created_at": asked,
                    "updated_at": asked,
                    "version": 1,
                }
            ],
        )
        await self._insert(
            Approval,
            [
                {
                    "id": self._ids.new(),
                    "subject_type": SubjectType.BANK_CHANGE,
                    "subject_id": change_id,
                    "kind": ApprovalKind.BUSINESS,
                    "requested_by": employee_id,
                    "approver_rule": ApproverRule.HR,
                    "approver_id": None,
                    "status": ApprovalStatus.PENDING,
                    "decision_note": None,
                    "decided_by": None,
                    "decided_at": None,
                    "due_at": asked + APPROVAL_SLA,
                    "reminded_on": None,
                    "created_at": asked,
                    "updated_at": asked,
                    "version": 1,
                }
            ],
        )
        await self._session.execute(
            update(EmployeePrivate)
            .where(EmployeePrivate.employee_id == employee_id)
            .values(bank_masked=None, updated_at=asked, version=EmployeePrivate.version + 1)
            .execution_options(synchronize_session=False)
        )
        self._written += 1


def _pay_columns(payslip: Payslip) -> dict[str, Any]:
    """A payslip's days, money and tax projection, as its row stores them."""
    return {
        "working_days": payslip.working_days,
        "eligible_days": payslip.eligible_days,
        "lop_days": payslip.lop_days,
        "paid_days": payslip.paid_days,
        "monthly_ctc": payslip.monthly_ctc,
        "gross": payslip.gross,
        "deductions": payslip.total_deductions,
        "net": payslip.net,
        "employer": payslip.employer_total,
        "esi_eligible": payslip.esi_eligible,
        "tax": tax_record(payslip.tax),
        "rules_version": payslip.rules_version,
    }


def _totals(
    run_id: uuid.UUID,
    month: SeededMonth,
    people: Mapping[uuid.UUID, StoredPerson],
    times: RunTimes,
) -> dict[str, Any]:
    """A run's totals row."""
    summary = month.summary
    names = {
        stored.person.facts.department_id: stored.department_name for stored in people.values()
    }
    return {
        "run_id": run_id,
        "employees": summary.employees,
        "gross": summary.gross,
        "deductions": summary.deductions,
        "net": summary.net,
        "employer": summary.employer,
        "ctc": summary.ctc,
        "lop_days": summary.lop_days,
        "by_department": department_records(summary, names),
        "by_component": component_records(summary),
        "rules_version": month.rules_version,
        "created_at": times.computed,
    }


async def store_payroll(session: AsyncSession, *, seed: int, anchor: date) -> int:
    """Write the payroll part for the people already in the database.

    Args:
        session: A session of the schema owner, in a `system` context.
        seed: The random seed.
        anchor: "Today" for the seeded data.

    Returns:
        How many rows it wrote: those it inserted, and the private record whose bank account it
        cleared. None when payroll is already in use.
    """
    return await PayrollSeed(session, seed=seed, anchor=anchor).store()
