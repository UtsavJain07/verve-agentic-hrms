"""The "time and leave" part of the demo data.

Leave types, each office's holidays for 2026 and 2027, a balance lock row per person, opening
balances and this year's accruals up to the anchor date, about sixty working days of attendance,
and leave: taken in the past, people out today, plans for the coming weeks, and three requests
waiting in Arjun's inbox, one of them Priya's.

The part reads the people already stored, so a database seeded before leave existed gets it on
`verve seed --if-empty`. The same people, seed and anchor give the same rows. Everything is
written the way the services would have written it: approved leave has its ledger debit, its
availability row and its `on_leave` days; rejected and cancelled leave has none of them.
"""

import random
import uuid
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from typing import Any, Final

from sqlalchemy import insert, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from verve.core.clock import COMPANY_TZ, FROZEN_START_TIME, Clock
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
from verve.modules.leave.ledger import NewEntry, Policy, accrual_for, consume_entry, opening_entry
from verve.modules.leave.models import (
    AccrualKind,
    Availability,
    AvailabilityStatus,
    LeaveLock,
    LeaveRequest,
    LeaveType,
    LedgerEntry,
    RequestStatus,
)
from verve.modules.org.models import Employee, EmployeeStatus, Location
from verve.modules.time.models import (
    Attendance,
    AttendanceSource,
    AttendanceStatus,
    Holiday,
    WorkMode,
)
from verve.modules.time.service import (
    AUTO_CLOSED_NOTE,
    HALF_DAY_MINUTES,
    ON_LEAVE_NOTE,
    worked_status,
)

ATTENDANCE_DAYS: Final = 60  # weekdays of attendance before the anchor
PLANNING_DAYS: Final = 28  # how far ahead people have booked leave
OUT_TODAY_SHARE: Final = 0.05
UPCOMING_SHARE: Final = 0.08
UPCOMING_PENDING_SHARE: Final = 0.4
OPENING_EL_MAX_HALF_DAYS: Final = 40  # opening earned leave: 0 to 20 days, in half days
REQUEST_CODE_FORMAT: Final = "LV-{:04d}"
LEDGER_REF: Final = "leave_request"
REJECTION_NOTES: Final = (
    "Release week, can we find other dates?",
    "Two others are out that week.",
    "Please split this across two weeks.",
)
REASONS: Final = {
    "CL": ("Family function", "Personal errand", "Moving house", "Visiting family"),
    "SL": ("Fever", "Doctor's appointment", "Migraine", "Recovering from the flu"),
    "EL": ("Vacation", "Trip home", "Wedding in the family", "Time off to recharge"),
}


@dataclass(frozen=True, slots=True)
class LeaveTypeSpec:
    """A seeded leave type; see `LeaveType` for the fields."""

    code: str
    name: str
    annual_quota: Decimal
    accrual: AccrualKind
    carry_forward_cap: Decimal = Decimal(0)
    encashable: bool = False
    half_day_allowed: bool = True
    max_consecutive: int | None = None
    doc_after_days: int | None = None
    paid: bool = True
    allow_negative: bool = False


# Maternity and paternity leave have no yearly quota: HR grants the days with an adjustment
# when someone needs them.
LEAVE_TYPES: Final = (
    LeaveTypeSpec("CL", "Casual leave", Decimal(12), AccrualKind.MONTHLY, max_consecutive=3),
    LeaveTypeSpec("SL", "Sick leave", Decimal(12), AccrualKind.UPFRONT, doc_after_days=2),
    LeaveTypeSpec(
        "EL",
        "Earned leave",
        Decimal(18),
        AccrualKind.MONTHLY,
        carry_forward_cap=Decimal(30),
        encashable=True,
        max_consecutive=15,
    ),
    LeaveTypeSpec("ML", "Maternity leave", Decimal(0), AccrualKind.UPFRONT, half_day_allowed=False),
    LeaveTypeSpec("PL", "Paternity leave", Decimal(0), AccrualKind.UPFRONT, half_day_allowed=False),
    LeaveTypeSpec(
        "LOP",
        "Leave without pay",
        Decimal(0),
        AccrualKind.MONTHLY,
        paid=False,
        allow_negative=True,
    ),
)


@dataclass(frozen=True, slots=True)
class HolidaySpec:
    """A holiday. `states` limits it to offices in those states; `None` means every office."""

    day: date
    name: str
    states: frozenset[str] | None = None
    optional: bool = False

    def applies_to(self, state: str) -> bool:
        """Whether offices in `state` observe it."""
        return self.states is None or state in self.states


def _national(day: date, name: str) -> HolidaySpec:
    return HolidaySpec(day, name)


def _state(day: date, name: str, *states: str) -> HolidaySpec:
    return HolidaySpec(day, name, frozenset(states))


def _optional(day: date, name: str) -> HolidaySpec:
    return HolidaySpec(day, name, optional=True)


HOLIDAYS: Final = (
    _state(date(2026, 1, 15), "Makara Sankranti", "KA"),
    _national(date(2026, 1, 26), "Republic Day"),
    _national(date(2026, 3, 4), "Holi"),
    _optional(date(2026, 3, 20), "Eid al-Fitr"),
    _national(date(2026, 4, 3), "Good Friday"),
    _state(date(2026, 5, 1), "May Day", "KA"),
    _state(date(2026, 5, 1), "Maharashtra Day", "MH"),
    _national(date(2026, 8, 15), "Independence Day"),
    _optional(date(2026, 8, 28), "Raksha Bandhan"),
    _optional(date(2026, 9, 4), "Janmashtami"),
    _state(date(2026, 9, 14), "Ganesh Chaturthi", "MH"),
    _national(date(2026, 10, 2), "Gandhi Jayanti"),
    _national(date(2026, 10, 20), "Dussehra"),
    _state(date(2026, 11, 1), "Kannada Rajyotsava", "KA"),
    _state(date(2026, 11, 1), "Haryana Day", "HR"),
    _national(date(2026, 11, 9), "Diwali"),
    _national(date(2026, 12, 25), "Christmas"),
    _state(date(2027, 1, 14), "Makara Sankranti", "KA"),
    _national(date(2027, 1, 26), "Republic Day"),
    _optional(date(2027, 3, 10), "Eid al-Fitr"),
    _national(date(2027, 3, 22), "Holi"),
    _national(date(2027, 3, 26), "Good Friday"),
    _state(date(2027, 5, 1), "May Day", "KA"),
    _state(date(2027, 5, 1), "Maharashtra Day", "MH"),
    _national(date(2027, 8, 15), "Independence Day"),
    _optional(date(2027, 8, 17), "Raksha Bandhan"),
    _optional(date(2027, 8, 25), "Janmashtami"),
    _state(date(2027, 9, 4), "Ganesh Chaturthi", "MH"),
    _national(date(2027, 10, 2), "Gandhi Jayanti"),
    _national(date(2027, 10, 29), "Diwali"),
    _state(date(2027, 11, 1), "Kannada Rajyotsava", "KA"),
    _state(date(2027, 11, 1), "Haryana Day", "HR"),
    _national(date(2027, 12, 25), "Christmas"),
)


@dataclass(frozen=True, slots=True)
class InboxRequest:
    """One of the requests waiting in Arjun's inbox.

    Attributes:
        code: The leave type asked for; another is tried when the balance is short.
        days_ahead: Days from the anchor to the first day of leave.
        length: Calendar days of leave.
        waiting: How long before 10:00 on the anchor date it was asked; over two days is late.
    """

    code: str
    days_ahead: int
    length: int
    waiting: timedelta


# Priya's comes first; the last has waited past the two-day deadline, so the inbox shows one
# overdue request.
INBOX: Final = (
    InboxRequest("CL", PLANNING_DAYS, 2, timedelta(hours=3)),
    InboxRequest("EL", PLANNING_DAYS + 7, 3, timedelta(hours=20)),
    InboxRequest("CL", PLANNING_DAYS + 14, 1, timedelta(hours=90)),
)


@dataclass(slots=True)
class Person:
    """A stored person, with what the seed needs to know about them.

    Attributes:
        approves: Whether they can approve leave: still here, with an active approving user.
        booked: The date ranges of their seeded requests, so no two overlap.
    """

    id: uuid.UUID
    code: str
    email: str
    manager_id: uuid.UUID | None
    location_id: uuid.UUID
    join_date: date
    exit_date: date | None
    status: EmployeeStatus
    user_id: uuid.UUID | None
    approves: bool
    booked: list[tuple[date, date]] = field(default_factory=list)

    @property
    def current(self) -> bool:
        """Whether they still work here."""
        return self.status is not EmployeeStatus.EXITED

    def employed_on(self, day: date) -> bool:
        """Whether `day` is within their employment."""
        return self.join_date <= day and (self.exit_date is None or day <= self.exit_date)

    def is_free(self, start: date, end: date) -> bool:
        """Whether none of their seeded requests touches the range."""
        return all(end < first or start > last for first, last in self.booked)


@dataclass(frozen=True, slots=True)
class Approver:
    """Who decides a person's requests: the rule, and the person unless HR decides."""

    rule: ApproverRule
    person: Person | None


@dataclass(frozen=True, slots=True)
class PlannedLeave:
    """A leave request to write."""

    person: Person
    code: str
    start: date
    end: date
    working: WorkingDays
    status: RequestStatus
    asked_at: datetime
    approver: Approver


class TimeOffSeed:
    """Writes the time-and-leave part for the people in the session's database.

    Args:
        session: A session of the schema owner, in a `system` context.
        seed: The random seed.
        anchor: "Today" for the seeded data.
    """

    def __init__(self, session: AsyncSession, *, seed: int, anchor: date) -> None:
        self._session = session
        self._anchor = anchor
        self._now = datetime.combine(anchor, FROZEN_START_TIME, tzinfo=COMPANY_TZ)
        self._clock: Clock = session_clock(session)
        # Generators of its own, so this part's rows do not depend on what was seeded before.
        self._rng = random.Random(f"{seed}:time-and-leave")  # noqa: S311 - reproducible on purpose
        self._ids = IdFactory(self._clock, random.Random(f"{seed}:time-and-leave:ids"), "seed")  # noqa: S311
        self._types: dict[str, LeaveType] = {}
        self._days_off: dict[uuid.UUID, frozenset[date]] = {}
        self._available: dict[tuple[uuid.UUID, str], Decimal] = defaultdict(Decimal)
        self._people: dict[uuid.UUID, Person] = {}
        self._hr_users: list[uuid.UUID] = []
        self._ledger: list[dict[str, Any]] = []
        self._planned: list[PlannedLeave] = []

    async def store(self) -> int:
        """Write the part; return how many people it covers."""
        people = await self._load_people()
        await self._store_leave_types()
        await self._store_holidays()
        # A person hired since the upgrade already has their lock row.
        await self._session.execute(
            pg_insert(LeaveLock).on_conflict_do_nothing(),
            [{"employee_id": person.id} for person in people],
        )
        self._credit_balances(people)
        self._plan_leave(people)
        await self._store_leave()
        await self._store_attendance(people)
        return len(people)

    async def _load_people(self) -> list[Person]:
        users = {
            employee_id: (user_id, role in APPROVER_ROLES and active)
            for employee_id, user_id, role, active in (
                await self._session.execute(
                    select(User.employee_id, User.id, User.role, User.is_active)
                )
            )
        }
        people = []
        for row in await self._session.scalars(select(Employee).order_by(Employee.code)):
            user_id, approves = users.get(row.id, (None, False))
            people.append(
                Person(
                    id=row.id,
                    code=row.code,
                    email=row.work_email,
                    manager_id=row.manager_id,
                    location_id=row.location_id,
                    join_date=row.join_date,
                    exit_date=row.exit_date,
                    status=row.status,
                    user_id=user_id,
                    approves=approves and row.status is not EmployeeStatus.EXITED,
                )
            )
        self._people = {person.id: person for person in people}
        # HR decides as a group when nobody above someone can: Meera, or Rohan for Meera.
        by_email = {person.email: person for person in people}
        for persona in (Persona.MEERA, Persona.ROHAN):
            hr = by_email.get(PERSONA_EMAILS[persona])
            if hr is not None and hr.user_id is not None:
                self._hr_users.append(hr.user_id)
        return people

    async def _store_leave_types(self) -> None:
        for spec in LEAVE_TYPES:
            leave_type = LeaveType(
                id=self._ids.new(),
                code=spec.code,
                name=spec.name,
                annual_quota=spec.annual_quota,
                accrual=spec.accrual,
                carry_forward_cap=spec.carry_forward_cap,
                encashable=spec.encashable,
                half_day_allowed=spec.half_day_allowed,
                max_consecutive=spec.max_consecutive,
                doc_after_days=spec.doc_after_days,
                paid=spec.paid,
                allow_negative=spec.allow_negative,
                active=True,
            )
            self._session.add(leave_type)
            self._types[spec.code] = leave_type
        await self._session.flush()

    async def _store_holidays(self) -> None:
        offices = (await self._session.execute(select(Location.id, Location.state_code))).all()
        for office_id, state in sorted(offices):
            observed = [spec for spec in HOLIDAYS if spec.applies_to(state)]
            self._session.add_all(
                Holiday(
                    id=self._ids.new(),
                    location_id=office_id,
                    date=spec.day,
                    name=spec.name,
                    optional=spec.optional,
                )
                for spec in observed
            )
            # Optional holidays are still working days.
            self._days_off[office_id] = frozenset(s.day for s in observed if not s.optional)
        await self._session.flush()

    # Balances

    def _credit_balances(self, people: Sequence[Person]) -> None:
        """Opening earned-leave balances, and this year's accruals up to the anchor's month."""
        year = self._anchor.year
        for person in people:
            if person.join_date.year < year:
                half_days = self._rng.randint(0, OPENING_EL_MAX_HALF_DAYS)
                opening = opening_entry(Decimal(half_days) / 2, year)
                if opening is not None:
                    self._add_entry(person, "EL", opening)
            for code, leave_type in self._types.items():
                policy = Policy.of(leave_type)
                periods: set[str] = set()
                for month in range(1, self._anchor.month + 1):
                    entry = accrual_for(
                        policy, date(year, month, 1), person.join_date, person.exit_date
                    )
                    # An upfront credit is due once a year, in whichever month first finds it.
                    if entry is not None and entry.period not in periods:
                        periods.add(entry.period)
                        self._add_entry(person, code, entry)

    def _add_entry(
        self, person: Person, code: str, entry: NewEntry, request_id: uuid.UUID | None = None
    ) -> None:
        if request_id is None:
            # Credits; what requests take is reserved while planning them.
            self._available[(person.id, code)] += entry.days
        self._ledger.append(
            {
                "id": self._ids.new(),
                "employee_id": person.id,
                "leave_type_id": self._types[code].id,
                "entry_type": entry.entry_type,
                "days": entry.days,
                "period": entry.period,
                "ref_type": LEDGER_REF if request_id is not None else None,
                "ref_id": request_id,
                "note": None,
                "created_at": self._clock.now(),
            }
        )

    # Planning leave

    def _plan_leave(self, people: Sequence[Person]) -> None:
        """Plan Arjun's inbox first, so its requests get the balance they need, then the rest."""
        by_email = {person.email: person for person in people}
        personas = {by_email[email].id for email in PERSONA_EMAILS.values() if email in by_email}
        arjun = by_email.get(PERSONA_EMAILS[Persona.ARJUN])
        inbox = self._plan_inbox(people, arjun)
        window = self._weekdays_before(self._anchor, ATTENDANCE_DAYS)
        for person in people:
            if person.current:
                for _ in range(self._rng.randint(0, 2)):
                    self._plan_past(person, window)
        for person in people:
            if not person.current or person.id in personas or person.id in inbox:
                continue
            roll = self._rng.random()
            if roll < OUT_TODAY_SHARE:
                self._plan_out_today(person)
            elif roll < OUT_TODAY_SHARE + UPCOMING_SHARE:
                self._plan_upcoming(person, arjun)

    def _plan_inbox(self, people: Sequence[Person], arjun: Person | None) -> set[uuid.UUID]:
        """Plan the requests waiting for Arjun, from Priya and Arjun's other reports."""
        if arjun is None or not arjun.approves:
            return set()
        reports = [p for p in people if p.manager_id == arjun.id and p.current]
        reports.sort(key=lambda p: p.email != PERSONA_EMAILS[Persona.PRIYA])
        planned: set[uuid.UUID] = set()
        for spec in INBOX:
            start = self._next_working_day(self._anchor + timedelta(days=spec.days_ahead), reports)
            end = start + timedelta(days=spec.length - 1)
            codes = (spec.code, *(code for code in ("CL", "EL") if code != spec.code))
            asked_at = self._now - spec.waiting
            for person in (p for p in reports if p.id not in planned):
                if any(
                    self._plan(
                        person, code, start, end, status=RequestStatus.PENDING, asked_at=asked_at
                    )
                    for code in codes
                ):
                    planned.add(person.id)
                    break
        return planned

    def _next_working_day(self, day: date, people: Sequence[Person]) -> date:
        """Return `day`, or the first day after it that is a working day at everyone's office."""
        while is_weekend(day) or any(day in self._days_off[p.location_id] for p in people):
            day += timedelta(days=1)
        return day

    def _plan_past(self, person: Person, window: Sequence[date]) -> None:
        code = self._rng.choices(("CL", "SL", "EL"), weights=(5, 3, 2))[0]
        start = self._rng.choice(window)
        end = start + timedelta(days=self._rng.randint(0, 3 if code == "EL" else 1))
        status = self._rng.choices(
            (RequestStatus.APPROVED, RequestStatus.REJECTED, RequestStatus.CANCELLED),
            weights=(85, 10, 5),
        )[0]
        asked_at = self._asked(start - timedelta(days=self._rng.randint(2, 12)))
        if end < self._anchor:
            self._plan(person, code, start, end, status=status, asked_at=asked_at)

    def _plan_out_today(self, person: Person) -> None:
        start = self._anchor - timedelta(days=self._rng.randint(0, 2))
        end = self._anchor + timedelta(days=self._rng.randint(0, 3))
        asked_at = self._asked(start - timedelta(days=self._rng.randint(7, 14)))
        code = self._rng.choice(("CL", "EL"))
        self._plan(person, code, start, end, status=RequestStatus.APPROVED, asked_at=asked_at)

    def _plan_upcoming(self, person: Person, arjun: Person | None) -> None:
        start = self._anchor + timedelta(days=self._rng.randint(3, PLANNING_DAYS - 4))
        end = start + timedelta(days=self._rng.randint(0, 2))
        asked_at = self._asked(self._anchor - timedelta(days=self._rng.randint(1, 6)))
        code = self._rng.choice(("CL", "EL"))
        pending = self._rng.random() < UPCOMING_PENDING_SHARE
        # Arjun's inbox holds exactly the planned requests, so nothing else waits for Arjun.
        if pending and arjun is not None and self._approver(person).person is arjun:
            pending = False
        status = RequestStatus.PENDING if pending else RequestStatus.APPROVED
        self._plan(person, code, start, end, status=status, asked_at=asked_at)

    def _plan(  # noqa: PLR0913 - one argument per field of a request
        self,
        person: Person,
        code: str,
        start: date,
        end: date,
        *,
        status: RequestStatus,
        asked_at: datetime,
    ) -> bool:
        """Plan one request if it fits their employment, their other leave and their balance."""
        if not (person.employed_on(start) and person.employed_on(end)):
            return False
        if not person.is_free(start, end):
            return False
        days_off = self._days_off[person.location_id]
        working = working_days(start, Half.FIRST, end, Half.SECOND, days_off)
        if working.days == 0:
            return False
        if status in (RequestStatus.PENDING, RequestStatus.APPROVED):
            # Pending requests reserve their days, as the service does.
            if self._available[(person.id, code)] < working.days:
                return False
            self._available[(person.id, code)] -= working.days
        person.booked.append((start, end))
        approver = self._approver(person)
        self._planned.append(
            PlannedLeave(person, code, start, end, working, status, asked_at, approver)
        )
        return True

    def _approver(self, person: Person) -> Approver:
        """Their manager, else their manager's manager, else HR, as the approvals engine picks."""
        manager = self._people.get(person.manager_id) if person.manager_id else None
        if manager is not None and manager.approves:
            return Approver(ApproverRule.MANAGER, manager)
        above = self._people.get(manager.manager_id) if manager and manager.manager_id else None
        if above is not None and above.approves and above is not person:
            return Approver(ApproverRule.SKIP_LEVEL, above)
        return Approver(ApproverRule.HR, None)

    def _asked(self, day: date) -> datetime:
        """A moment in the morning of `day`, never later than an hour before the anchor's."""
        moment = _local(day, time(9, 0)) + timedelta(minutes=self._rng.randint(0, 50))
        return min(moment, self._now - timedelta(hours=1))

    @staticmethod
    def _weekdays_before(day: date, count: int) -> list[date]:
        """Return the `count` weekdays before `day`, oldest first."""
        days: list[date] = []
        while len(days) < count:
            day -= timedelta(days=1)
            if not is_weekend(day):
                days.append(day)
        return days[::-1]

    # Writing leave

    async def _store_leave(self) -> None:
        """Requests in the order they were asked, with their approvals, availability and debits."""
        planned = sorted(self._planned, key=lambda leave: (leave.asked_at, leave.person.code))
        open_requests: list[Availability] = []
        for number, leave in enumerate(planned, start=1):
            request_id = self._ids.new()
            decided_at = self._decided_at(leave)
            self._session.add(
                LeaveRequest(
                    id=request_id,
                    code=REQUEST_CODE_FORMAT.format(number),
                    employee_id=leave.person.id,
                    leave_type_id=self._types[leave.code].id,
                    start_date=leave.start,
                    end_date=leave.end,
                    start_half=Half.FIRST,
                    end_half=Half.SECOND,
                    days=leave.working.days,
                    reason=self._rng.choice(REASONS[leave.code]),
                    status=leave.status,
                    # Only an approval or a rejection is a decision; a withdrawal is not.
                    decided_at=None if leave.status is RequestStatus.CANCELLED else decided_at,
                    created_at=leave.asked_at,
                    updated_at=decided_at or leave.asked_at,
                )
            )
            self._session.add(self._approval(leave, request_id, decided_at))
            if leave.status in (RequestStatus.PENDING, RequestStatus.APPROVED):
                open_requests.append(
                    Availability(
                        request_id=request_id,
                        employee_id=leave.person.id,
                        starts_on=leave.start,
                        ends_on=leave.end,
                        half_day_start=False,
                        half_day_end=False,
                        status=AvailabilityStatus(leave.status.value),
                    )
                )
            if leave.status is RequestStatus.APPROVED:
                debit = consume_entry(leave.working.days, leave.start)
                self._add_entry(leave.person, leave.code, debit, request_id)
        await self._session.flush()
        # Availability rows refer to their requests, so they go in once the requests are written.
        self._session.add_all(open_requests)
        await self._session.flush()
        await self._session.execute(insert(LedgerEntry), self._ledger)

    def _decided_at(self, leave: PlannedLeave) -> datetime | None:
        """When it was decided, or withdrawn; `None` while it waits."""
        if leave.status is RequestStatus.PENDING:
            return None
        moment = leave.asked_at + timedelta(hours=self._rng.randint(2, 20))
        return min(moment, self._now - timedelta(minutes=30))

    def _approval(
        self, leave: PlannedLeave, request_id: uuid.UUID, decided_at: datetime | None
    ) -> Approval:
        status = ApprovalStatus(leave.status.value)
        if status is ApprovalStatus.CANCELLED:
            decided_by = leave.person.user_id  # they withdrew it
        elif decided_at is None:
            decided_by = None
        elif leave.approver.person is not None:
            decided_by = leave.approver.person.user_id
        else:
            decided_by = next((u for u in self._hr_users if u != leave.person.user_id), None)
        note = self._rng.choice(REJECTION_NOTES) if status is ApprovalStatus.REJECTED else None
        return Approval(
            id=self._ids.new(),
            subject_type=SubjectType.LEAVE_REQUEST,
            subject_id=request_id,
            kind=ApprovalKind.BUSINESS,
            requested_by=leave.person.id,
            approver_rule=leave.approver.rule,
            approver_id=leave.approver.person.id if leave.approver.person else None,
            status=status,
            decision_note=note,
            decided_by=decided_by,
            decided_at=decided_at,
            due_at=leave.asked_at + APPROVAL_SLA,
            reminded_on=None,
            created_at=leave.asked_at,
            updated_at=decided_at or leave.asked_at,
        )

    # Attendance

    async def _store_attendance(self, people: Sequence[Person]) -> None:
        """Worked days before the anchor, and `on_leave` days for all approved leave."""
        on_leave: dict[uuid.UUID, set[date]] = defaultdict(set)
        for leave in self._planned:
            if leave.status is RequestStatus.APPROVED:
                on_leave[leave.person.id].update(leave.working.working_dates)
        window = self._weekdays_before(self._anchor, ATTENDANCE_DAYS)
        rows = []
        for person in people:
            days_off = self._days_off[person.location_id] | on_leave[person.id]
            for day in window:
                if person.employed_on(day) and day not in days_off:
                    row = self._worked_day(person, day)
                    if row is not None:
                        rows.append(row)
            rows.extend(
                self._row(
                    person,
                    day,
                    AttendanceStatus.ON_LEAVE,
                    source=AttendanceSource.SYSTEM,
                    note=ON_LEAVE_NOTE,
                )
                for day in sorted(on_leave[person.id])
            )
        if rows:
            # Days someone clocked in on since the upgrade keep their real record.
            await self._session.execute(pg_insert(Attendance).on_conflict_do_nothing(), rows)

    def _worked_day(self, person: Person, day: date) -> dict[str, Any] | None:
        """A day at work: mostly in the office, some from home, a few half days or gaps."""
        roll = self._rng.random()
        if roll < 0.04:  # noqa: PLR2004 - share of days with no record, which read as absent
            return None
        mode = WorkMode.WFH if roll < 0.24 else WorkMode.OFFICE  # noqa: PLR2004 - share from home
        check_in = _local(day, time(9, 0)) + timedelta(minutes=self._rng.randint(0, 90))
        if roll > 0.98:  # noqa: PLR2004 - share left open, which the nightly close flagged
            return self._row(
                person,
                day,
                AttendanceStatus.NEEDS_REGULARISATION,
                check_in=check_in,
                mode=mode,
                note=AUTO_CLOSED_NOTE,
            )
        if roll > 0.94:  # noqa: PLR2004 - share of half days
            minutes = self._rng.randint(180, HALF_DAY_MINUTES - 5)
        else:
            minutes = self._rng.randint(480, 570)
        return self._row(
            person,
            day,
            worked_status(minutes, mode, half_day_leave=False),
            check_in=check_in,
            check_out=check_in + timedelta(minutes=minutes),
            mode=mode,
        )

    def _row(  # noqa: PLR0913 - one keyword per attendance column the seed varies
        self,
        person: Person,
        day: date,
        status: AttendanceStatus,
        *,
        check_in: datetime | None = None,
        check_out: datetime | None = None,
        mode: WorkMode | None = None,
        source: AttendanceSource = AttendanceSource.SEED,
        note: str | None = None,
    ) -> dict[str, Any]:
        worked = check_out - check_in if check_in and check_out else None
        stamped = self._clock.now()
        return {
            "id": self._ids.new(),
            "employee_id": person.id,
            "work_date": day,
            "status": status,
            "check_in": check_in,
            "check_out": check_out,
            "minutes": int(worked.total_seconds() // 60) if worked is not None else None,
            "mode": mode,
            "source": source,
            "note": note,
            "created_at": stamped,
            "updated_at": stamped,
            "version": 1,
        }


def _local(day: date, moment: time) -> datetime:
    """Return a company-time moment of `day` as an instant in UTC."""
    return datetime.combine(day, moment, tzinfo=COMPANY_TZ).astimezone(UTC)


async def store_time_and_leave(session: AsyncSession, *, seed: int, anchor: date) -> int:
    """Write the time-and-leave part for the people already in the database.

    Args:
        session: A session of the schema owner, in a `system` context.
        seed: The random seed.
        anchor: "Today" for the seeded data.

    Returns:
        How many people it covers.
    """
    return await TimeOffSeed(session, seed=seed, anchor=anchor).store()
