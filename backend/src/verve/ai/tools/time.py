"""The attendance tools: a month of attendance, holidays, the team board, and corrections.

Attendance is private to the person, their managers, HR and admins; the services decide. A
correction is a proposal the asker approves; nothing is written here.
"""

import datetime as dt
import uuid
from typing import Final, Self
from zoneinfo import ZoneInfo

from pydantic import Field, model_validator
from sqlalchemy.ext.asyncio import AsyncSession

from verve.ai.tools.base import (
    ActionPreview,
    Effect,
    PreviewRow,
    ProposedAction,
    Risk,
    Scope,
    Specialist,
    ToolArgs,
    ToolContext,
    ToolOutput,
    ToolValue,
)
from verve.ai.tools.previews import blocked, propose
from verve.ai.tools.references import MONTH, own_card, resolve_person
from verve.ai.tools.registry import tool
from verve.ai.tools.render import DASH, human_date, month_label, person
from verve.core.permissions import Permission
from verve.modules.org.models import Location
from verve.modules.org.schemas import EmployeeCard
from verve.modules.time import service as time_service
from verve.modules.time.models import AttendanceStatus, WorkMode
from verve.modules.time.schemas import AttendanceDay, LocalTime, RegularisationCreate

DEFAULT_ZONE: Final = "Asia/Kolkata"
MONTH_DESCRIPTION: Final = "The month, YYYY-MM; the current month when left out."
# The reason stored on a correction the assistant asked for; the approver sees it.
CORRECTION_REASON: Final = "Asked for through Vera, the assistant."
STATUS_WORDS: Final = {
    AttendanceStatus.PRESENT: "present",
    AttendanceStatus.WFH: "worked from home",
    AttendanceStatus.HALF_DAY: "half day",
    AttendanceStatus.ABSENT: "absent",
    AttendanceStatus.ON_LEAVE: "on leave",
    AttendanceStatus.HOLIDAY: "holiday",
    AttendanceStatus.WEEKEND: "weekend",
    AttendanceStatus.NEEDS_REGULARISATION: "needs a correction",
}
MINUTES_PER_HOUR: Final = 60


def status_word(status: AttendanceStatus | None) -> str:
    """Return a day's status in words; a day nothing can be said about yet has "no record yet"."""
    return "no record yet" if status is None else STATUS_WORDS[status]


def worked(minutes: int) -> str:
    """Return minutes worked as "8 h 30 min"."""
    hours, rest = divmod(minutes, MINUTES_PER_HOUR)
    return f"{hours} h {rest} min" if rest else f"{hours} h"


async def _zone(session: AsyncSession, card: EmployeeCard) -> ZoneInfo:
    """Return the time zone of the person's office."""
    location = await session.get(Location, card.location.id)
    return ZoneInfo(location.timezone if location is not None else DEFAULT_ZONE)


# get_attendance_month


class AttendanceArgs(ToolArgs):
    """The arguments of `get_attendance_month`."""

    month: str | None = Field(default=None, pattern=MONTH.pattern, description=MONTH_DESCRIPTION)
    person: str | None = Field(
        default=None,
        max_length=120,
        description="Whose attendance: a code, email or name; yours when left out.",
    )


class DayLine(ToolValue):
    """One day of attendance.

    Attributes:
        date: The day.
        status: What the day was, in words.
        check_in: The local clock-in time, `HH:MM`.
        check_out: The local clock-out time, `HH:MM`.
        worked: Time worked, as "8 h 30 min".
        mode: Office or home.
        holiday: The holiday's name, on holidays.
    """

    date: dt.date
    status: str
    check_in: str | None
    check_out: str | None
    worked: str | None
    mode: str | None
    holiday: str | None

    def line(self) -> str:
        """Return the day on one line."""
        details = []
        if self.check_in:
            details.append(f"in {self.check_in}")
        if self.check_out:
            details.append(f"out {self.check_out}")
        if self.worked:
            details.append(self.worked)
        if self.mode:
            details.append(self.mode)
        if self.holiday:
            details.append(self.holiday)
        extra = f" ({', '.join(details)})" if details else ""
        return f"{human_date(self.date)}: {self.status}{extra}."


class AttendanceMonth(ToolOutput):
    """Someone's attendance over a month, with a count per status.

    Attributes:
        owner: Whose, as "Name (EMP-0042)".
        owner_code: Their code.
        month: The month, as "October 2026".
        totals: Days per status, in words; statuses with no day are left out.
        days: The days that have a status, in order.
    """

    owner: str
    owner_code: str
    month: str
    totals: dict[str, int]
    days: list[DayLine]

    def fact_lines(self) -> list[str]:
        """The totals, then one line per day."""
        counted = ", ".join(f"{word} {count}" for word, count in self.totals.items())
        head = f"Attendance of {self.owner} in {self.month}: {counted or 'no days yet'}."
        return [head, *(day.line() for day in self.days)]

    def named_codes(self) -> list[str]:
        """The owner."""
        return [self.owner_code]

    def private_codes(self) -> list[str]:
        """Attendance is private."""
        return [self.owner_code]


@tool(
    name="get_attendance_month",
    specialist=Specialist.TIME,
    permission=Permission.ATTENDANCE_MARK,
    effect=Effect.READ,
    scope=Scope.HR_READ,
)
async def get_attendance_month(ctx: ToolContext, args: AttendanceArgs) -> AttendanceMonth:
    """Show a month of attendance day by day, with totals; yours and this month by default."""
    start = dt.date.fromisoformat(f"{args.month}-01") if args.month else None
    async with ctx.transaction() as session:
        card = (
            await resolve_person(session, ctx, args.person)
            if args.person
            else await own_card(session, ctx)
        )
        month = await time_service.month_view(session, ctx.principal, card.id, start, None)
        zone = await _zone(session, card)
    shown = [day for day in month.days if day.status is not None]
    totals = {STATUS_WORDS[status]: count for status, count in month.totals.items() if count}
    return AttendanceMonth(
        owner=person(card.name, card.code),
        owner_code=card.code,
        month=month_label(month.start.isoformat()[:7]),
        totals=totals,
        days=[_day_line(day, zone) for day in shown],
    )


def _day_line(day: AttendanceDay, zone: ZoneInfo) -> DayLine:
    return DayLine(
        date=day.date,
        status=status_word(day.status),
        check_in=day.check_in.astimezone(zone).strftime("%H:%M") if day.check_in else None,
        check_out=day.check_out.astimezone(zone).strftime("%H:%M") if day.check_out else None,
        worked=worked(day.minutes) if day.minutes else None,
        mode=day.mode.value if day.mode else None,
        holiday=day.holiday,
    )


# list_holidays


class HolidaysArgs(ToolArgs):
    """The arguments of `list_holidays`."""

    year: int | None = Field(
        default=None, ge=2000, le=2100, description="The year; this year when left out."
    )


class HolidayLine(ToolValue):
    """One holiday.

    Attributes:
        date: The day.
        name: What it celebrates.
        optional: Whether it is optional (still a working day for leave).
    """

    date: dt.date
    name: str
    optional: bool

    def line(self) -> str:
        """Return the holiday on one line."""
        kind = "optional holiday" if self.optional else "holiday"
        return f"{human_date(self.date)}: {self.name} ({kind})."


class Holidays(ToolOutput):
    """An office's holidays for a year.

    Attributes:
        office: The office, as "Pune (Pune)".
        year: The year.
        holidays: The holidays, by date.
    """

    office: str
    year: int
    holidays: list[HolidayLine]

    def fact_lines(self) -> list[str]:
        """A count, then one line per holiday."""
        head = f"The {self.office} office has {len(self.holidays)} holidays in {self.year}."
        return [head, *(holiday.line() for holiday in self.holidays)]


@tool(
    name="list_holidays",
    specialist=Specialist.TIME,
    permission=None,
    effect=Effect.READ,
    scope=Scope.HR_READ,
)
async def list_holidays(ctx: ToolContext, args: HolidaysArgs) -> Holidays:
    """List the public holidays at your office for a year; this year by default."""
    year = args.year or ctx.today.year
    async with ctx.transaction() as session:
        me = await own_card(session, ctx)
        found = await time_service.list_holidays(session, ctx.principal, me.location.id, year)
    return Holidays(
        office=me.location.name,
        year=year,
        holidays=[
            HolidayLine(date=day.date, name=day.name, optional=day.optional) for day in found
        ],
    )


# team_board


class TeamBoardArgs(ToolArgs):
    """The arguments of `team_board`."""

    day: dt.date | None = Field(default=None, description="The day, YYYY-MM-DD; today by default.")


class MemberDay(ToolValue):
    """One direct report's day.

    Attributes:
        code: Their code.
        name: Their name.
        day: Their attendance that day.
        on_leave: Whether approved leave covers the day.
    """

    code: str
    name: str
    day: DayLine
    on_leave: bool

    def line(self) -> str:
        """Return the member's day on one line."""
        status = "on approved leave" if self.on_leave else self.day.line().split(": ", 1)[1]
        status = status.removesuffix(".")
        return f"{person(self.name, self.code)}: {status}."


class TeamBoard(ToolOutput):
    """The asker's direct reports on one day.

    Attributes:
        date: The day.
        manager_code: Whose team.
        members: Each report and their day.
    """

    date: dt.date
    manager_code: str
    members: list[MemberDay]

    def fact_lines(self) -> list[str]:
        """A count, then one line per report."""
        head = f"Your {len(self.members)} direct reports on {human_date(self.date)}:"
        if not self.members:
            head = "You have no direct reports."
        return [head, *(member.line() for member in self.members)]

    def named_codes(self) -> list[str]:
        """The reports."""
        return [member.code for member in self.members]

    def private_codes(self) -> list[str]:
        """Their attendance is private, shown to their manager."""
        return [member.code for member in self.members]


@tool(
    name="team_board",
    specialist=Specialist.TIME,
    permission=Permission.LEAVE_APPROVE,
    effect=Effect.READ,
    scope=Scope.HR_READ,
)
async def team_board(ctx: ToolContext, args: TeamBoardArgs) -> TeamBoard:
    """Show your direct reports' attendance on one day: who is in, at home, on leave or absent."""
    async with ctx.transaction() as session:
        me = await own_card(session, ctx)
        board = await time_service.team_board(session, ctx.principal, args.day, None)
        zones: dict[uuid.UUID, ZoneInfo] = {}
        for member in board.members:
            if member.employee.location.id not in zones:
                zones[member.employee.location.id] = await _zone(session, member.employee)
    return TeamBoard(
        date=board.date,
        manager_code=me.code,
        members=[
            MemberDay(
                code=member.employee.code,
                name=member.employee.name,
                day=_day_line(member.day, zones[member.employee.location.id]),
                on_leave=member.on_leave,
            )
            for member in board.members
        ],
    )


# request_regularisation


class RegularisationArgs(ToolArgs):
    """The arguments of `request_regularisation`."""

    work_date: dt.date = Field(description="The day to correct, YYYY-MM-DD; today or earlier.")
    check_in: LocalTime = Field(description="The real clock-in time, HH:MM, 24-hour, local.")
    check_out: LocalTime = Field(description="The real clock-out time, HH:MM, 24-hour, local.")
    mode: WorkMode = Field(default=WorkMode.OFFICE, description="Where you worked.")

    @model_validator(mode="after")
    def _check_out_after_check_in(self) -> Self:
        if self.check_out <= self.check_in:
            raise ValueError("check_out must be later than check_in")
        return self

    def correction(self) -> RegularisationCreate:
        """Return the correction the domain is asked for."""
        return RegularisationCreate(
            work_date=self.work_date,
            check_in=self.check_in,
            check_out=self.check_out,
            mode=self.mode,
            reason=CORRECTION_REASON,
        )


async def preview_request_regularisation(
    ctx: ToolContext, args: RegularisationArgs
) -> ActionPreview:
    """Return what the correction would change: the day's status and times, before and after."""
    async with ctx.transaction() as session:
        change = await time_service.preview_regularisation(
            session, ctx.principal, args.correction()
        )
    mode = "office" if change.mode is WorkMode.OFFICE else "home"
    times = f"{args.check_in}{DASH}{args.check_out}"
    return ActionPreview(
        title=f"Correct {human_date(args.work_date)}: {times}, {mode}",
        rows=[
            PreviewRow(label="Day", after=human_date(args.work_date)),
            PreviewRow(
                label="Status",
                before=status_word(change.status_before),
                after=status_word(change.status_after),
            ),
            PreviewRow(label="Clock-in", before=change.check_in_before, after=args.check_in),
            PreviewRow(label="Clock-out", before=change.check_out_before, after=args.check_out),
            PreviewRow(label="Time worked", after=worked(change.minutes_after)),
        ],
        flags=[blocked(change.problem)] if change.problem else [],
        notes=[f"Reason: {CORRECTION_REASON}", "Your manager approves the correction."],
    )


def request_regularisation_risk(preview: ActionPreview) -> Risk:
    """A correction is low risk: the manager still approves it."""
    del preview
    return Risk.LOW


@tool(
    name="request_regularisation",
    specialist=Specialist.TIME,
    permission=Permission.ATTENDANCE_MARK,
    effect=Effect.WRITE,
    scope=Scope.HR_WRITE,
    preview=preview_request_regularisation,
    risk=request_regularisation_risk,
)
async def request_regularisation(ctx: ToolContext, args: RegularisationArgs) -> ProposedAction:
    """Propose a correction of a day's clock-in and clock-out; sent only after you approve it."""
    return await propose(ctx, "request_regularisation", args)
