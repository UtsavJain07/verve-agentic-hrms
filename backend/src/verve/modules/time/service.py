"""Attendance: clocking in and out, the month and team views, corrections and the nightly close.

Days are dates in the person's office time zone. A day without a row is derived when read: a
weekend, a holiday, or (once it is over) absent. Clocking in and out is the person's own write;
everything else (leave days, approved corrections, the nightly close) is written by the system
after the service has checked who may cause it.

A day worked for under four hours is a half day. A punch left open at midnight becomes
`needs_regularisation`, and the person asks for a correction, which their approver decides.
"""

import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Any, Final
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from verve.core.db import session_clock, violated_constraint
from verve.core.errors import Conflict, DomainError, Forbidden, NotFound, ValidationFailed
from verve.core.rls import system_role
from verve.core.security import Principal
from verve.core.workdays import WorkingDays, dates_between, is_weekend
from verve.modules.approvals.engine import open_approval, pending_approval, withdraw_approval
from verve.modules.approvals.models import Approval, SubjectType
from verve.modules.audit import service as audit
from verve.modules.events.models import Topic
from verve.modules.events.service import Aggregate, record_event
from verve.modules.leave.models import Availability, AvailabilityStatus
from verve.modules.org.cards import full_name, load_cards
from verve.modules.org.models import Employee, EmployeeStatus, Location
from verve.modules.org.private import can_see_private
from verve.modules.time.models import (
    Attendance,
    AttendanceSource,
    AttendanceStatus,
    Holiday,
    Regularisation,
    RegularisationStatus,
    WorkMode,
)
from verve.modules.time.schemas import (
    AttendanceDay,
    AttendanceMonth,
    ClockAction,
    ClockRequest,
    RegularisationCreate,
    TeamBoard,
    TeamMemberDay,
)
from verve.modules.time.schemas import Holiday as HolidayOut
from verve.modules.time.schemas import Regularisation as RegularisationOut

HALF_DAY_MINUTES: Final = 240
MAX_RANGE_DAYS: Final = 62
CORRECTION_WINDOW: Final = timedelta(days=60)
ON_LEAVE_NOTE: Final = "On leave"
HALF_DAY_LEAVE_NOTE: Final = "Half-day leave"
AUTO_CLOSED_NOTE: Final = "Closed at midnight: no clock-out"
LEAVE_NOTES: Final = frozenset({ON_LEAVE_NOTE, HALF_DAY_LEAVE_NOTE})
OPEN_STATUSES: Final = (AttendanceStatus.PRESENT, AttendanceStatus.WFH, AttendanceStatus.HALF_DAY)
# The unique index on the assistant's reference: one correction per approved action.
AGENT_REF_INDEX: Final = "uq_regularisations_agent_action_ref"


class AlreadyClockedIn(Conflict):
    """The person already clocked in today (409)."""

    slug = "already-clocked-in"
    title = "Already clocked in"


class NotClockedIn(Conflict):
    """The person has no open punch to close today (409)."""

    slug = "not-clocked-in"
    title = "Not clocked in"


async def own_employee(session: AsyncSession, principal: Principal) -> Employee:
    """Return the signed-in person's record.

    Raises:
        Forbidden: If the user is not linked to a person who still works here.
    """
    employee = await session.get(Employee, principal.employee_id) if principal.employee_id else None
    if employee is None or employee.status is EmployeeStatus.EXITED:
        raise Forbidden("Only people who work here have attendance and leave.")
    return employee


async def office_zone(session: AsyncSession, employee: Employee) -> ZoneInfo:
    """Return the time zone of the person's office."""
    location = await session.get(Location, employee.location_id)
    return ZoneInfo(location.timezone if location is not None else "Asia/Kolkata")


async def office_today(session: AsyncSession, employee: Employee) -> date:
    """Return today's date in the person's office time zone, from the Clock."""
    zone = await office_zone(session, employee)
    return session_clock(session).now().astimezone(zone).date()


def worked_status(minutes: int, mode: WorkMode | None, *, half_day_leave: bool) -> AttendanceStatus:
    """Return the status of a worked day: a half day under four hours or beside half-day leave."""
    if half_day_leave or minutes < HALF_DAY_MINUTES:
        return AttendanceStatus.HALF_DAY
    return AttendanceStatus.WFH if mode is WorkMode.WFH else AttendanceStatus.PRESENT


def derived_status(
    day: date, *, today: date, joined_on: date, left_on: date | None, holiday: bool
) -> AttendanceStatus | None:
    """Return the status of a day without a row; `None` when nothing can be said yet."""
    if day < joined_on or (left_on is not None and day > left_on):
        return None
    if is_weekend(day):
        return AttendanceStatus.WEEKEND
    if holiday:
        return AttendanceStatus.HOLIDAY
    return AttendanceStatus.ABSENT if day < today else None


async def clock(session: AsyncSession, principal: Principal, punch: ClockRequest) -> AttendanceDay:
    """Clock the signed-in person in or out for today.

    Raises:
        AlreadyClockedIn: When clocking in a second time today.
        NotClockedIn: When clocking out without an open punch.
        Conflict: When clocking in on a day of full-day leave.
    """
    employee = await own_employee(session, principal)
    now = session_clock(session).now()
    today = now.astimezone(await office_zone(session, employee)).date()
    row = await _attendance_row(session, employee.id, today)
    if punch.action is ClockAction.IN:
        row = await _clock_in(
            session, row, employee_id=employee.id, today=today, mode=punch.mode, now=now
        )
    else:
        row = await _clock_out(session, row, now)
    return to_day(row, holiday=None)


async def _clock_in(  # noqa: PLR0913 - the punch's facts, each needed
    session: AsyncSession,
    row: Attendance | None,
    *,
    employee_id: uuid.UUID,
    today: date,
    mode: WorkMode,
    now: datetime,
) -> Attendance:
    if row is not None and row.check_in is not None:
        raise AlreadyClockedIn("You already clocked in today.")
    if row is not None and row.status is AttendanceStatus.ON_LEAVE:
        raise Conflict("You are on leave today. Withdraw the leave first to clock in.")
    status = AttendanceStatus.WFH if mode is WorkMode.WFH else AttendanceStatus.PRESENT
    if row is None:
        row = Attendance(
            employee_id=employee_id,
            work_date=today,
            status=status,
            check_in=now,
            check_out=None,
            minutes=None,
            mode=mode,
            source=AttendanceSource.WEB,
            note=None,
        )
        try:
            # Two tabs clocking in at once: the second insert hits the one-row-per-day rule.
            async with session.begin_nested():
                session.add(row)
        except IntegrityError as exc:
            if violated_constraint(exc) == "uq_attendance_employee_id_work_date":
                raise AlreadyClockedIn("You already clocked in today.") from exc
            raise
    else:
        # A half-day leave row: the other half is worked.
        row.check_in, row.mode, row.source = now, mode, AttendanceSource.WEB
        if row.note not in LEAVE_NOTES:
            row.status = status
        await session.flush()
    await audit.record(
        session,
        action="attendance.clocked_in",
        entity_type="attendance",
        entity_id=row.id,
        after={"work_date": today, "check_in": now, "mode": mode},
    )
    return row


async def _clock_out(session: AsyncSession, row: Attendance | None, now: datetime) -> Attendance:
    if row is None or row.check_in is None or row.check_out is not None:
        raise NotClockedIn("You have not clocked in today, or already clocked out.")
    minutes = int((now - row.check_in).total_seconds() // 60)
    row.check_out, row.minutes = now, minutes
    row.status = worked_status(minutes, row.mode, half_day_leave=row.note == HALF_DAY_LEAVE_NOTE)
    await session.flush()
    await audit.record(
        session,
        action="attendance.clocked_out",
        entity_type="attendance",
        entity_id=row.id,
        after={"check_out": now, "minutes": minutes, "status": row.status},
    )
    return row


async def _attendance_row(
    session: AsyncSession, employee_id: uuid.UUID, day: date
) -> Attendance | None:
    return await session.scalar(
        select(Attendance)
        .where(Attendance.employee_id == employee_id, Attendance.work_date == day)
        .with_for_update()
    )


def to_day(row: Attendance, *, holiday: str | None) -> AttendanceDay:
    """Return the response body of a stored day."""
    return AttendanceDay(
        date=row.work_date,
        status=row.status,
        check_in=row.check_in,
        check_out=row.check_out,
        minutes=row.minutes,
        mode=row.mode,
        source=row.source,
        note=row.note,
        holiday=holiday,
        version=row.version,
    )


async def holidays_between(
    session: AsyncSession, location_id: uuid.UUID, start: date, end: date
) -> dict[date, Holiday]:
    """Return the holidays of an office between two dates (both included), by date."""
    rows = await session.scalars(
        select(Holiday).where(
            Holiday.location_id == location_id, Holiday.date >= start, Holiday.date <= end
        )
    )
    return {row.date: row for row in rows}


async def days_off(
    session: AsyncSession, location_id: uuid.UUID, start: date, end: date
) -> frozenset[date]:
    """Return the holidays that are days off; optional ones are working days for now."""
    holidays = await holidays_between(session, location_id, start, end)
    return frozenset(day for day, holiday in holidays.items() if not holiday.optional)


def check_range(start: date, end: date) -> None:
    """Refuse a range that is backwards or longer than two months."""
    if end < start:
        raise ValidationFailed.for_field("/query/to", "The end must not be before the start.")
    if (end - start).days >= MAX_RANGE_DAYS:
        raise ValidationFailed.for_field(
            "/query/to", f"Ask for at most {MAX_RANGE_DAYS} days at a time."
        )


async def month_view(
    session: AsyncSession,
    principal: Principal,
    employee_id: uuid.UUID | None,
    start: date | None,
    end: date | None,
) -> AttendanceMonth:
    """Return someone's attendance day by day; by default, the caller's current month.

    Raises:
        NotFound: If there is no such person.
        Forbidden: If the caller is not the person, above them, HR or an admin.
        ValidationFailed: If the range is backwards or too long.
    """
    if employee_id is None:
        employee = await own_employee(session, principal)
    else:
        found = await session.get(Employee, employee_id)
        if found is None:
            raise NotFound("There is no such person.")
        employee = found
    # The same circle that sees private records: the person, their managers, HR and admins.
    if not await can_see_private(session, principal, employee.id):
        raise Forbidden("Only the person, their managers, HR and admins see attendance.")
    today = await office_today(session, employee)
    start = start or today.replace(day=1)
    end = end or _month_end(start)
    check_range(start, end)
    rows = await session.scalars(
        select(Attendance).where(
            Attendance.employee_id == employee.id,
            Attendance.work_date >= start,
            Attendance.work_date <= end,
        )
    )
    stored = {row.work_date: row for row in rows}
    holidays = await holidays_between(session, employee.location_id, start, end)
    days = [
        _day(employee, day, stored.get(day), holidays.get(day), today)
        for day in dates_between(start, end)
    ]
    return AttendanceMonth(
        employee_id=employee.id, start=start, end=end, days=days, totals=_totals(days)
    )


def _day(
    employee: Employee,
    day: date,
    row: Attendance | None,
    holiday: Holiday | None,
    today: date,
) -> AttendanceDay:
    name = holiday.name if holiday is not None else None
    if row is not None:
        return to_day(row, holiday=name)
    off = holiday is not None and not holiday.optional
    status = derived_status(
        day, today=today, joined_on=employee.join_date, left_on=employee.exit_date, holiday=off
    )
    return AttendanceDay(date=day, status=status, holiday=name)


def _totals(days: Iterable[AttendanceDay]) -> dict[AttendanceStatus, int]:
    totals = dict.fromkeys(AttendanceStatus, 0)
    for day in days:
        if day.status is not None:
            totals[day.status] += 1
    return totals


def _month_end(day: date) -> date:
    next_month = (day.replace(day=28) + timedelta(days=4)).replace(day=1)
    return next_month - timedelta(days=1)


async def team_board(
    session: AsyncSession, principal: Principal, day: date | None, manager_id: uuid.UUID | None
) -> TeamBoard:
    """Return a manager's direct reports and their attendance on one day.

    Managers see their own team or a team below them; HR and admins see any team.

    Raises:
        Forbidden: If the caller may not see that team.
    """
    manager_id = manager_id or principal.employee_id
    if manager_id is None or not await can_see_private(session, principal, manager_id):
        raise Forbidden("You may see your own team and the teams below you.")
    reports = (
        await session.scalars(
            select(Employee)
            .where(Employee.manager_id == manager_id, Employee.status != EmployeeStatus.EXITED)
            .order_by(Employee.first_name, Employee.last_name, Employee.id)
        )
    ).all()
    manager = await session.get(Employee, manager_id)
    today = await office_today(session, manager) if manager is not None else None
    day = day or today or session_clock(session).today()
    members = await _members_on(session, reports, day, today or day)
    return TeamBoard(
        date=day,
        manager_id=manager_id,
        members=members,
        totals=_totals(member.day for member in members),
    )


async def _members_on(
    session: AsyncSession, people: Sequence[Employee], day: date, today: date
) -> list[TeamMemberDay]:
    ids = [person.id for person in people]
    rows = await session.scalars(
        select(Attendance).where(Attendance.employee_id.in_(ids), Attendance.work_date == day)
    )
    stored = {row.employee_id: row for row in rows}
    away = set(
        await session.scalars(
            select(Availability.employee_id).where(
                Availability.employee_id.in_(ids),
                Availability.status == AvailabilityStatus.APPROVED,
                Availability.starts_on <= day,
                Availability.ends_on >= day,
            )
        )
    )
    cards = await load_cards(session, ids)
    holidays: dict[uuid.UUID, dict[date, Holiday]] = {}
    members = []
    for person in people:
        if person.location_id not in holidays:
            holidays[person.location_id] = await holidays_between(
                session, person.location_id, day, day
            )
        members.append(
            TeamMemberDay(
                employee=cards[person.id],
                day=_day(
                    person, day, stored.get(person.id), holidays[person.location_id].get(day), today
                ),
                on_leave=person.id in away,
            )
        )
    return members


async def list_holidays(
    session: AsyncSession, principal: Principal, location_id: uuid.UUID | None, year: int | None
) -> list[HolidayOut]:
    """Return an office's holidays for a year; by default the caller's office and this year."""
    if location_id is None:
        employee = (
            await session.get(Employee, principal.employee_id) if principal.employee_id else None
        )
        if employee is None:
            raise ValidationFailed.for_field("/query/location", "Name the office.")
        location_id = employee.location_id
    year = year or session_clock(session).today().year
    holidays = await holidays_between(session, location_id, date(year, 1, 1), date(year, 12, 31))
    return [
        HolidayOut(
            id=row.id,
            location_id=row.location_id,
            date=row.date,
            name=row.name,
            optional=row.optional,
        )
        for _, row in sorted(holidays.items())
    ]


async def mark_leave(session: AsyncSession, employee_id: uuid.UUID, working: WorkingDays) -> None:
    """Write `on_leave` days (half days for half-day leave) for an approved request.

    A day the person already worked keeps its record; a half-day leave on it is noted.
    """
    async with system_role(session):
        stored = await _rows_on(session, employee_id, working.working_dates)
        for day in working.working_dates:
            half = day in working.half_dates
            status = AttendanceStatus.HALF_DAY if half else AttendanceStatus.ON_LEAVE
            note = HALF_DAY_LEAVE_NOTE if half else ON_LEAVE_NOTE
            row = stored.get(day)
            if row is None:
                session.add(
                    Attendance(
                        employee_id=employee_id,
                        work_date=day,
                        status=status,
                        check_in=None,
                        check_out=None,
                        minutes=None,
                        mode=None,
                        source=AttendanceSource.SYSTEM,
                        note=note,
                    )
                )
            elif row.check_in is None:
                row.status, row.note, row.source = status, note, AttendanceSource.SYSTEM
            elif half:
                row.status, row.note = AttendanceStatus.HALF_DAY, note


async def clear_leave(session: AsyncSession, employee_id: uuid.UUID, days: Iterable[date]) -> None:
    """Undo the leave days of a cancelled or shortened request.

    Rows that only recorded the leave go; a day worked beside half-day leave gets its worked
    status back.
    """
    wanted = list(days)
    async with system_role(session):
        stored = await _rows_on(session, employee_id, wanted)
        for row in stored.values():
            if row.note not in LEAVE_NOTES:
                continue
            if row.check_in is None:
                await session.delete(row)
            else:
                row.note = None
                row.status = (
                    worked_status(row.minutes, row.mode, half_day_leave=False)
                    if row.minutes is not None
                    else _open_status(row.mode)
                )


def _open_status(mode: WorkMode | None) -> AttendanceStatus:
    return AttendanceStatus.WFH if mode is WorkMode.WFH else AttendanceStatus.PRESENT


async def _rows_on(
    session: AsyncSession, employee_id: uuid.UUID, days: Sequence[date]
) -> dict[date, Attendance]:
    if not days:
        return {}
    rows = await session.scalars(
        select(Attendance)
        .where(Attendance.employee_id == employee_id, Attendance.work_date.in_(days))
        .with_for_update()
    )
    return {row.work_date: row for row in rows}


async def auto_close(session: AsyncSession, day: date) -> int:
    """Close every punch left open on `day` or before as `needs_regularisation`.

    Rows another run is closing are skipped, so two workers never close the same row. It is a
    real change of the record, so each row's version moves on and the change is audited.

    Args:
        session: A session in a `system` context.
        day: The last day to close.

    Returns:
        How many punches were closed.
    """
    rows = (
        await session.scalars(
            select(Attendance)
            .where(
                Attendance.work_date <= day,
                Attendance.check_in.is_not(None),
                Attendance.check_out.is_(None),
                Attendance.status.in_(OPEN_STATUSES),
            )
            .order_by(Attendance.id)
            .with_for_update(skip_locked=True)
        )
    ).all()
    for row in rows:
        before = row.status
        row.status, row.note = AttendanceStatus.NEEDS_REGULARISATION, AUTO_CLOSED_NOTE
        await session.flush()
        await audit.record(
            session,
            action="attendance.auto_closed",
            entity_type="attendance",
            entity_id=row.id,
            before={"status": before},
            after={"status": row.status},
        )
    return len(rows)


@dataclass(frozen=True, slots=True)
class CorrectionPreview:
    """What a correction of a day would change, worked out without writing anything.

    Attributes:
        work_date: The day.
        status_before: The day's status now; `None` for a day nothing can be said about yet.
        check_in_before: The local clock-in time recorded now, `HH:MM`, if any.
        check_out_before: The local clock-out time recorded now, `HH:MM`, if any.
        status_after: The status the day would get once the correction is approved.
        minutes_after: The minutes worked the correction records.
        mode: Where the person worked.
        problem: Why the correction cannot be asked for, if it cannot; `None` when it can.
    """

    work_date: date
    status_before: AttendanceStatus | None
    check_in_before: str | None
    check_out_before: str | None
    status_after: AttendanceStatus
    minutes_after: int
    mode: WorkMode
    problem: str | None


async def preview_regularisation(
    session: AsyncSession, principal: Principal, body: RegularisationCreate
) -> CorrectionPreview:
    """Work out what a correction of one of your days would change; nothing is written.

    The checks are those `request_regularisation` makes, so a preview without a problem is a
    correction that can be asked for (unless another one of that day arrives first).

    Raises:
        Forbidden: If the user is not linked to a person who still works here.
    """
    employee = await own_employee(session, principal)
    zone = await office_zone(session, employee)
    today = session_clock(session).now().astimezone(zone).date()
    row = await session.scalar(
        select(Attendance).where(
            Attendance.employee_id == employee.id, Attendance.work_date == body.work_date
        )
    )
    holidays = await holidays_between(session, employee.location_id, body.work_date, body.work_date)
    before = _day(employee, body.work_date, row, holidays.get(body.work_date), today)
    minutes = _minutes_between(body.check_in, body.check_out)
    half_day_leave = row is not None and row.note == HALF_DAY_LEAVE_NOTE
    return CorrectionPreview(
        work_date=body.work_date,
        status_before=before.status,
        check_in_before=_local_time(before.check_in, zone),
        check_out_before=_local_time(before.check_out, zone),
        status_after=worked_status(minutes, body.mode, half_day_leave=half_day_leave),
        minutes_after=minutes,
        mode=body.mode,
        problem=await _problem(session, employee, body, today),
    )


async def _problem(
    session: AsyncSession, employee: Employee, body: RegularisationCreate, today: date
) -> str | None:
    refusal = await _correction_refusal(session, employee, body, today)
    if refusal is not None:
        return refusal.detail
    return await _pending_correction(session, employee.id, body.work_date)


def _minutes_between(check_in: str, check_out: str) -> int:
    start_hours, start_minutes = (int(part) for part in check_in.split(":"))
    end_hours, end_minutes = (int(part) for part in check_out.split(":"))
    return (end_hours * 60 + end_minutes) - (start_hours * 60 + start_minutes)


def _local_time(instant: datetime | None, zone: ZoneInfo) -> str | None:
    return None if instant is None else instant.astimezone(zone).strftime("%H:%M")


async def _correction_refusal(
    session: AsyncSession, employee: Employee, body: RegularisationCreate, today: date
) -> DomainError | None:
    """Return the problem that stops a correction of `body.work_date`; `None` if none does."""
    pointer = "/body/work_date"
    if body.work_date > today:
        return ValidationFailed.for_field(pointer, "Only days that have begun can be corrected.")
    if body.work_date < max(employee.join_date, today - CORRECTION_WINDOW):
        return ValidationFailed.for_field(
            pointer, "Corrections go back at most 60 days, and not before you joined."
        )
    if await _on_full_day_leave(session, employee.id, body.work_date):
        return Conflict("You were on leave that day. Cancel the leave to record work on it.")
    return None


async def _pending_correction(
    session: AsyncSession, employee_id: uuid.UUID, day: date
) -> str | None:
    waiting = await session.scalar(
        select(Regularisation.id).where(
            Regularisation.employee_id == employee_id,
            Regularisation.work_date == day,
            Regularisation.status == RegularisationStatus.PENDING,
        )
    )
    if waiting is None:
        return None
    return "A correction of that day is already waiting for a decision."


async def request_regularisation(
    session: AsyncSession,
    principal: Principal,
    body: RegularisationCreate,
    *,
    agent_action_ref: str | None = None,
) -> RegularisationOut:
    """Ask for a correction of one of your days; it opens an approval.

    Args:
        session: The person's session.
        principal: The person.
        body: The correction.
        agent_action_ref: The assistant's action that asks for it (`<run id>:<action id>`),
            stored on the correction; its unique index makes a second insert of the same action
            fail with an `IntegrityError` on `AGENT_REF_INDEX`.

    Raises:
        ValidationFailed: If the day is in the future, too long ago, or before you joined.
        Conflict: If a correction of that day is already waiting for a decision.
    """
    employee = await own_employee(session, principal)
    refusal = await _correction_refusal(
        session, employee, body, await office_today(session, employee)
    )
    if refusal is not None:
        raise refusal
    regularisation = Regularisation(
        employee_id=employee.id,
        work_date=body.work_date,
        requested={"check_in": body.check_in, "check_out": body.check_out, "mode": body.mode},
        reason=body.reason,
        status=RegularisationStatus.PENDING,
        agent_action_ref=agent_action_ref,
    )
    try:
        async with session.begin_nested():
            session.add(regularisation)
    except IntegrityError as exc:
        if violated_constraint(exc) == "uq_regularisations_employee_id_work_date_pending":
            raise Conflict("A correction of that day is already waiting for a decision.") from exc
        raise
    approval = await open_approval(
        session,
        subject_type=SubjectType.REGULARISATION,
        subject_id=regularisation.id,
        employee=employee,
    )
    await audit.record(
        session,
        action="regularisation.requested",
        entity_type="regularisation",
        entity_id=regularisation.id,
        after={"work_date": body.work_date, **regularisation.requested},
    )
    await record_event(
        session,
        Topic.REGULARISATION_REQUESTED,
        Aggregate("regularisation", regularisation.id),
        {
            "regularisation_id": regularisation.id,
            "employee_id": employee.id,
            "employee_name": full_name(employee.first_name, employee.last_name),
            "work_date": body.work_date,
            "approval_id": approval.id,
            "approver_id": approval.approver_id,
            "approver_rule": approval.approver_rule,
        },
    )
    return to_regularisation(regularisation, approval.id)


async def regularisation_by_agent_ref(session: AsyncSession, ref: str) -> Regularisation | None:
    """Return the correction the assistant's action `ref` created, if it created one.

    Read as the system: the reference is unique across everyone's corrections, so the answer
    must not depend on what the caller may see.
    """
    async with system_role(session):
        found: Regularisation | None = await session.scalar(
            select(Regularisation).where(Regularisation.agent_action_ref == ref)
        )
    return found


async def _on_full_day_leave(session: AsyncSession, employee_id: uuid.UUID, day: date) -> bool:
    row = await session.scalar(
        select(Attendance).where(Attendance.employee_id == employee_id, Attendance.work_date == day)
    )
    return row is not None and row.status is AttendanceStatus.ON_LEAVE


async def list_regularisations(
    session: AsyncSession,
    principal: Principal,
    employee_id: uuid.UUID | None,
    status: RegularisationStatus | None,
) -> list[RegularisationOut]:
    """Return someone's corrections, newest first; by default the caller's own."""
    employee_id = employee_id or principal.employee_id
    if employee_id is None or not await can_see_private(session, principal, employee_id):
        raise Forbidden("Only the person, their managers, HR and admins see corrections.")
    query = select(Regularisation).where(Regularisation.employee_id == employee_id)
    if status is not None:
        query = query.where(Regularisation.status == status)
    rows = (await session.scalars(query.order_by(Regularisation.id.desc()).limit(100))).all()
    approvals = await _approvals_of(session, [row.id for row in rows])
    return [to_regularisation(row, approvals.get(row.id)) for row in rows]


async def _approvals_of(
    session: AsyncSession, subject_ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, uuid.UUID]:
    """Return the latest approval of each correction the caller may see."""
    if not subject_ids:
        return {}
    rows = await session.execute(
        select(Approval.subject_id, Approval.id)
        .where(
            Approval.subject_type == SubjectType.REGULARISATION,
            Approval.subject_id.in_(subject_ids),
        )
        .order_by(Approval.id)
    )
    return dict(rows.all())


async def cancel_regularisation(
    session: AsyncSession, principal: Principal, regularisation_id: uuid.UUID
) -> RegularisationOut:
    """Withdraw your own correction while it waits for a decision.

    Raises:
        NotFound: If you have no such correction.
        Conflict: If it was already decided or withdrawn.
    """
    regularisation = await session.get(Regularisation, regularisation_id)
    if regularisation is None or regularisation.employee_id != principal.employee_id:
        raise NotFound("You have no such correction.")
    # The approval is locked before the correction, in the order a decision locks them, so an
    # approver deciding at the same moment waits for this instead of deadlocking with it.
    approval = await pending_approval(session, SubjectType.REGULARISATION, regularisation.id)
    await session.refresh(regularisation, with_for_update=True)
    if regularisation.status is not RegularisationStatus.PENDING:
        raise Conflict("Only a correction that is still waiting can be withdrawn.")
    regularisation.status = RegularisationStatus.CANCELLED
    if approval is not None:
        await withdraw_approval(session, approval, principal.user_id)
    await session.flush()
    await audit.record(
        session,
        action="regularisation.cancelled",
        entity_type="regularisation",
        entity_id=regularisation.id,
        before={"status": RegularisationStatus.PENDING},
        after={"status": regularisation.status},
    )
    return to_regularisation(regularisation, approval.id if approval is not None else None)


async def settle_regularisation(
    session: AsyncSession, regularisation_id: uuid.UUID, *, approved: bool, note: str | None
) -> dict[str, Any]:
    """Apply the decision on a correction: an approval rewrites the day as asked.

    Called by the approvals service, inside its transaction, after it checked the decider.

    Returns:
        The payload of the `regularisation.decided` event.
    """
    async with system_role(session):
        regularisation = await session.get(Regularisation, regularisation_id, with_for_update=True)
        if regularisation is None:  # pragma: no cover - the approval refers to it
            raise NotFound("The correction no longer exists.")
        if regularisation.status is not RegularisationStatus.PENDING:
            raise Conflict("The correction was withdrawn.")
        regularisation.status = (
            RegularisationStatus.APPROVED if approved else RegularisationStatus.REJECTED
        )
        if approved:
            await _apply_correction(session, regularisation)
    await audit.record(
        session,
        action=f"regularisation.{regularisation.status}",
        entity_type="regularisation",
        entity_id=regularisation.id,
        before={"status": RegularisationStatus.PENDING},
        after={"status": regularisation.status},
    )
    return {
        "regularisation_id": regularisation.id,
        "employee_id": regularisation.employee_id,
        "work_date": regularisation.work_date,
        "decision": regularisation.status,
        "note": note,
    }


async def _apply_correction(session: AsyncSession, regularisation: Regularisation) -> None:
    employee = await session.get(Employee, regularisation.employee_id)
    if employee is None:  # pragma: no cover - a foreign key guarantees it
        raise NotFound("The person no longer exists.")
    zone = await office_zone(session, employee)
    requested = regularisation.requested
    check_in = _instant(regularisation.work_date, requested["check_in"], zone)
    check_out = _instant(regularisation.work_date, requested["check_out"], zone)
    mode = WorkMode(requested["mode"])
    minutes = int((check_out - check_in).total_seconds() // 60)
    row = await _attendance_row(session, employee.id, regularisation.work_date)
    if row is not None and row.status is AttendanceStatus.ON_LEAVE:
        raise Conflict("That day is now full-day leave; reject the correction instead.")
    half_day_leave = row is not None and row.note == HALF_DAY_LEAVE_NOTE
    status = worked_status(minutes, mode, half_day_leave=half_day_leave)
    if row is None:
        row = Attendance(employee_id=employee.id, work_date=regularisation.work_date)
        session.add(row)
    row.check_in, row.check_out, row.minutes, row.mode = check_in, check_out, minutes, mode
    row.status, row.source = status, AttendanceSource.REGULARISATION
    row.note = HALF_DAY_LEAVE_NOTE if half_day_leave else None
    await session.flush()
    await audit.record(
        session,
        action="attendance.corrected",
        entity_type="attendance",
        entity_id=row.id,
        after={"work_date": row.work_date, "check_in": check_in, "check_out": check_out},
    )


def _instant(day: date, clock_time: str, zone: ZoneInfo) -> datetime:
    hours, minutes = (int(part) for part in clock_time.split(":"))
    return datetime.combine(day, time(hours, minutes), tzinfo=zone).astimezone(UTC)


def to_regularisation(row: Regularisation, approval_id: uuid.UUID | None) -> RegularisationOut:
    """Return the response body of a correction."""
    requested = row.requested
    return RegularisationOut(
        id=row.id,
        employee_id=row.employee_id,
        work_date=row.work_date,
        check_in=requested["check_in"],
        check_out=requested["check_out"],
        mode=WorkMode(requested["mode"]),
        reason=row.reason,
        status=row.status,
        approval_id=approval_id,
        created_at=row.created_at,
        version=row.version,
    )
