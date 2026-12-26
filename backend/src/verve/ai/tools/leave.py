"""The leave tools: balances, types, who is out, requests, the preview, and two proposals.

Who is out and team calendars read the public availability (dates and status only). Balances,
requests and their reasons are private: the services and row-level security decide who sees
them. Asking for leave and cancelling it are proposals the asker approves; nothing is written
here.
"""

import datetime as dt
from collections.abc import Sequence
from typing import Final

from pydantic import Field, field_validator
from sqlalchemy.ext.asyncio import AsyncSession

from verve.ai.guardrails.datamark import DataKind, mark_untrusted
from verve.ai.tools.base import (
    NOTE_MAX,
    ActionPreview,
    Effect,
    NoArgs,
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
from verve.ai.tools.previews import blocked, blocking_flags, propose
from verve.ai.tools.references import (
    not_found,
    own_card,
    resolve_department,
    resolve_leave_request,
    resolve_leave_type,
    resolve_person,
)
from verve.ai.tools.registry import tool
from verve.ai.tools.render import date_span, days, human_date, joined, number, person
from verve.ai.tools.shapes import AbsenceLine, absence_line
from verve.core.permissions import Permission
from verve.core.workdays import Half
from verve.modules.leave import requests as leave_requests
from verve.modules.leave import service as leave_service
from verve.modules.leave.models import RequestStatus
from verve.modules.leave.schemas import (
    BLOCKING_FLAGS,
    LeaveRange,
    LeaveRequest,
    Preview,
    PreviewFlag,
)

LISTING_LIMIT: Final = 20
NAMED_AT_MOST: Final = 10
LEAVE_LINK: Final = "/app/leave"
CODE_DESCRIPTION: Final = "The leave type's code, such as CL, SL or EL."
REQUEST_DESCRIPTION: Final = "The leave request's code, such as LV-0042."
FLAG_WORDS: Final = {
    PreviewFlag.HALF_DAY_NOT_ALLOWED: "this leave type is taken in whole days only",
    PreviewFlag.NO_WORKING_DAYS: "the dates have no working day",
    PreviewFlag.OVERLAPS_OWN: "the dates overlap another request of yours",
    PreviewFlag.INSUFFICIENT_BALANCE: "the balance, less pending requests, does not cover it",
    PreviewFlag.TYPE_INACTIVE: "this leave type is no longer offered",
    PreviewFlag.OUT_OF_RANGE: "leave goes back at most 60 days and ahead at most a year",
    PreviewFlag.OVER_MAX_CONSECUTIVE: "it is longer than this type allows in a row",
    PreviewFlag.DOCUMENT_NEEDED: "a document is needed for leave this long",
    PreviewFlag.NEGATIVE_BALANCE: "the balance would go below zero",
    PreviewFlag.STARTS_IN_PAST: "the leave starts in the past",
}


# get_leave_balances


class BalancesArgs(ToolArgs):
    """The arguments of `get_leave_balances`."""

    person: str | None = Field(
        default=None,
        max_length=120,
        description="Whose balances: a code, email or name; yours when left out.",
    )


class BalanceLine(ToolValue):
    """One leave type's balance.

    Attributes:
        code: The type's code.
        name: The type's name.
        balance: Days in the ledger.
        pending: Days asked for and not yet decided.
        available: What a new request may use: balance minus pending.
        used_this_year: Days used this year.
    """

    code: str
    name: str
    balance: str
    pending: str
    available: str
    used_this_year: str


class LeaveBalances(ToolOutput):
    """Someone's leave balances.

    Attributes:
        owner: Whose, as "Name (EMP-0042)".
        owner_code: Their code.
        year: The year the yearly figures are for.
        balances: One per leave type, by code.
    """

    owner: str
    owner_code: str
    year: int
    balances: list[BalanceLine]

    def fact_lines(self) -> list[str]:
        """One line per leave type."""
        return [
            f"{self.owner} has {item.available} days of {item.name} ({item.code}) available: "
            f"balance {item.balance} days, {item.pending} days pending; "
            f"{item.used_this_year} days used in {self.year}."
            for item in self.balances
        ]

    def named_codes(self) -> list[str]:
        """The owner."""
        return [self.owner_code]

    def private_codes(self) -> list[str]:
        """Balances are the owner's private data."""
        return [self.owner_code]


@tool(
    name="get_leave_balances",
    specialist=Specialist.TIME,
    permission=Permission.LEAVE_APPLY,
    effect=Effect.READ,
    scope=Scope.HR_READ,
)
async def get_leave_balances(ctx: ToolContext, args: BalancesArgs) -> LeaveBalances:
    """Show leave balances per type: available, pending and used; yours by default."""
    async with ctx.transaction() as session:
        card = (
            await resolve_person(session, ctx, args.person)
            if args.person
            else await own_card(session, ctx)
        )
        found = await leave_service.balances(session, ctx.principal, card.id)
    return LeaveBalances(
        owner=person(card.name, card.code),
        owner_code=card.code,
        year=found.year,
        balances=[
            BalanceLine(
                code=item.code,
                name=item.name,
                balance=number(item.balance),
                pending=number(item.pending),
                available=number(item.available),
                used_this_year=number(item.used_this_year),
            )
            for item in found.items
        ],
    )


# list_leave_types


class LeaveTypeLine(ToolValue):
    """A leave type and its policy.

    Attributes:
        code: Its code.
        name: Its name.
        annual_quota: Days a year.
        accrual: How the quota is credited.
        half_day_allowed: Whether half days may be taken.
        paid: Whether it is paid.
        carry_forward_cap: The most days that carry into the next year.
        active: Whether people may still apply for it.
    """

    code: str
    name: str
    annual_quota: str
    accrual: str
    half_day_allowed: bool
    paid: bool
    carry_forward_cap: str
    active: bool

    def line(self) -> str:
        """Return the type and its policy on one line."""
        credited = "credited monthly" if self.accrual == "monthly" else "credited on 1 January"
        halves = "half days allowed" if self.half_day_allowed else "whole days only"
        paid = "paid" if self.paid else "unpaid"
        offered = "" if self.active else "; no longer offered"
        return (
            f"{self.name} ({self.code}): {self.annual_quota} days a year, {credited}; {halves}; "
            f"{paid}; up to {self.carry_forward_cap} days carry forward{offered}."
        )


class LeaveTypes(ToolOutput):
    """Every leave type.

    Attributes:
        types: The types, by code.
    """

    types: list[LeaveTypeLine]

    def fact_lines(self) -> list[str]:
        """One line per type."""
        return [item.line() for item in self.types]


@tool(
    name="list_leave_types",
    specialist=Specialist.TIME,
    permission=None,
    effect=Effect.READ,
    scope=Scope.HR_READ,
)
async def list_leave_types(ctx: ToolContext, args: NoArgs) -> LeaveTypes:
    """List the leave types with their codes, yearly quotas and rules."""
    del args
    async with ctx.transaction() as session:
        types = await leave_service.list_types(session)
    return LeaveTypes(
        types=[
            LeaveTypeLine(
                code=item.code,
                name=item.name,
                annual_quota=number(item.annual_quota),
                accrual=item.accrual.value,
                half_day_allowed=item.half_day_allowed,
                paid=item.paid,
                carry_forward_cap=number(item.carry_forward_cap),
                active=item.active,
            )
            for item in types
        ]
    )


# who_is_out and team_calendar


class WhoIsOutArgs(ToolArgs):
    """The arguments of `who_is_out`."""

    start_date: dt.date = Field(description="The first date, YYYY-MM-DD.")
    end_date: dt.date | None = Field(
        default=None, description="The last date (at most 31 days on); the first when left out."
    )
    department: str | None = Field(
        default=None, max_length=60, description="Only this department: its code or name."
    )


def named(absences: Sequence[AbsenceLine]) -> str:
    """The names of the people out, in list order, as the end of a count's sentence.

    A count's line names them, so an answer built from that line says who is out, not only how
    many; past ten names the lines that follow it carry them.
    """
    people = dict.fromkeys((absence.code, absence.name) for absence in absences)
    names = [name for _, name in people]
    if not names or len(names) > NAMED_AT_MOST:
        return ""
    listed = names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}"
    return f": {listed}"


class Absences(ToolOutput):
    """Who is out between two dates, from the public availability.

    Attributes:
        dates: The range, in words.
        department: The department, when the list is narrowed to one.
        absences: The absences, by first date, then name.
    """

    dates: str
    department: str | None
    absences: list[AbsenceLine]

    def fact_lines(self) -> list[str]:
        """A count, then one line per absence."""
        where = f" in {self.department}" if self.department else ""
        if not self.absences:
            return [f"Nobody{where} is out {self.dates}."]
        people = len({absence.code for absence in self.absences})
        head = (
            f"{people} {'person is' if people == 1 else 'people are'} out{where} {self.dates}"
            f"{named(self.absences)}."
        )
        return [head, *(absence.line() for absence in self.absences)]

    def named_codes(self) -> list[str]:
        """Everyone out."""
        return [absence.code for absence in self.absences]


@tool(
    name="who_is_out",
    specialist=Specialist.TIME,
    permission=Permission.DIRECTORY_READ,
    effect=Effect.READ,
    scope=Scope.HR_READ,
)
async def who_is_out(ctx: ToolContext, args: WhoIsOutArgs) -> Absences:
    """List who is out between two dates, company-wide or in one department."""
    end = args.end_date or args.start_date
    async with ctx.transaction() as session:
        department = (
            await resolve_department(session, args.department, ctx.today)
            if args.department
            else None
        )
        found = await leave_service.who_is_out(
            session,
            ctx.principal,
            args.start_date,
            end,
            department.id if department else None,
        )
    return Absences(
        dates=date_span(args.start_date, end),
        department=department.name if department else None,
        absences=[absence_line(absence) for absence in found],
    )


class TeamCalendarArgs(ToolArgs):
    """The arguments of `team_calendar`."""

    start_date: dt.date = Field(description="The first date, YYYY-MM-DD.")
    end_date: dt.date | None = Field(
        default=None, description="The last date (at most 92 days on); the first when left out."
    )
    manager: str | None = Field(
        default=None,
        max_length=120,
        description="Whose team: the manager's code, email or name; yours when left out.",
    )


class TeamCalendar(ToolOutput):
    """A team's absences between two dates.

    Attributes:
        manager: The team's manager, as "Name (EMP-0003)".
        manager_code: Their code.
        dates: The range.
        members: The team: the manager and their direct reports, as "Name (EMP-0042)".
        member_codes: Their codes.
        absences: Their absences in the range.
    """

    manager: str
    manager_code: str
    dates: str
    members: list[str]
    member_codes: list[str]
    absences: list[AbsenceLine]

    def fact_lines(self) -> list[str]:
        """The team's size and who is out, then one line per absence."""
        out = len({absence.code for absence in self.absences})
        head = (
            f"The team of {self.manager} has {len(self.members)} people; "
            f"{out} of them {'is' if out == 1 else 'are'} out {self.dates}{named(self.absences)}."
        )
        return [head, *(absence.line() for absence in self.absences)]

    def named_codes(self) -> list[str]:
        """The team."""
        return [self.manager_code, *self.member_codes]


@tool(
    name="team_calendar",
    specialist=Specialist.TIME,
    permission=Permission.LEAVE_APPROVE,
    effect=Effect.READ,
    scope=Scope.HR_READ,
)
async def team_calendar(ctx: ToolContext, args: TeamCalendarArgs) -> TeamCalendar:
    """Show a team's absences between two dates; your own team by default."""
    end = args.end_date or args.start_date
    async with ctx.transaction() as session:
        manager = await resolve_person(session, ctx, args.manager) if args.manager else None
        calendar = await leave_service.team_calendar(
            session, ctx.principal, manager.id if manager else None, args.start_date, end
        )
    lead = next(member for member in calendar.members if member.id == calendar.manager_id)
    return TeamCalendar(
        manager=person(lead.name, lead.code),
        manager_code=lead.code,
        dates=date_span(args.start_date, end),
        members=[person(member.name, member.code) for member in calendar.members],
        member_codes=[member.code for member in calendar.members],
        absences=[absence_line(absence) for absence in calendar.absences],
    )


# list_my_leave_requests and get_leave_request


class RequestsArgs(ToolArgs):
    """The arguments of `list_my_leave_requests`."""

    status: RequestStatus | None = Field(default=None, description="Only requests in this state.")


class RequestLine(ToolValue):
    """One leave request.

    Attributes:
        code: Its code.
        leave_type: Its type, as "Casual leave (CL)".
        dates: Its dates.
        days: Working days it takes.
        status: Where it stands.
    """

    code: str
    leave_type: str
    dates: str
    days: str
    status: str

    def line(self) -> str:
        """Return the request on one line."""
        return f"{self.code}: {self.leave_type}, {self.dates}, {self.days}, {self.status}."


class LeaveRequests(ToolOutput):
    """The asker's leave requests, newest first.

    Attributes:
        owner_code: Whose requests.
        requests: The requests.
    """

    owner_code: str
    requests: list[RequestLine]

    def fact_lines(self) -> list[str]:
        """A count, then one line per request."""
        if not self.requests:
            return ["You have no leave requests like that."]
        return [
            f"You have {len(self.requests)} leave requests.",
            *(item.line() for item in self.requests),
        ]

    def private_codes(self) -> list[str]:
        """The asker's own requests."""
        return [self.owner_code]


@tool(
    name="list_my_leave_requests",
    specialist=Specialist.TIME,
    permission=Permission.LEAVE_APPLY,
    effect=Effect.READ,
    scope=Scope.HR_READ,
)
async def list_my_leave_requests(ctx: ToolContext, args: RequestsArgs) -> LeaveRequests:
    """List your own leave requests, newest first, optionally only one status."""
    async with ctx.transaction() as session:
        me = await own_card(session, ctx)
        found, _ = await leave_requests.list_requests(
            session,
            ctx.principal,
            employee_id=None,
            status=args.status,
            mine=True,
            cursor=None,
            limit=LISTING_LIMIT,
        )
    return LeaveRequests(owner_code=me.code, requests=[_request_line(item) for item in found])


def _request_line(request: LeaveRequest) -> RequestLine:
    return RequestLine(
        code=request.code,
        leave_type=f"{request.leave_type.name} ({request.leave_type.code})",
        dates=leave_dates(
            request.start_date, request.end_date, request.start_half, request.end_half
        ),
        days=days(request.days),
        status=request.status.value,
    )


def leave_dates(start: dt.date, end: dt.date, start_half: Half, end_half: Half) -> str:
    """Return a leave's dates, with its half days when it has any."""
    halves = []
    if start_half is Half.SECOND:
        halves.append("from the afternoon")
    if end_half is Half.FIRST:
        halves.append("until noon on the last day")
    return date_span(start, end) + (f" ({', '.join(halves)})" if halves else "")


class LeaveRequestArgs(ToolArgs):
    """The arguments of `get_leave_request` and `cancel_leave_request`."""

    request: str = Field(min_length=4, max_length=20, description=REQUEST_DESCRIPTION)


class LeaveRequestDetail(ToolOutput):
    """One leave request in full.

    Attributes:
        request: The request.
        employee: Whose, as "Name (EMP-0042)".
        employee_code: Their code.
        decided_on: When it was approved or rejected.
        reason: Why, marked as data.
    """

    request: RequestLine
    employee: str
    employee_code: str
    decided_on: str | None
    reason: str

    def fact_lines(self) -> list[str]:
        """The request, then its reason."""
        decided = f", decided on {self.decided_on}" if self.decided_on else ""
        return [
            f"{self.request.code} of {self.employee}: {self.request.leave_type}, "
            f"{self.request.dates}, {self.request.days}, {self.request.status}{decided}.",
            f"Reason: {self.reason}",
        ]

    def named_codes(self) -> list[str]:
        """Whose request it is."""
        return [self.employee_code]

    def private_codes(self) -> list[str]:
        """A request and its reason are private."""
        return [self.employee_code]


@tool(
    name="get_leave_request",
    specialist=Specialist.TIME,
    permission=Permission.LEAVE_APPLY,
    effect=Effect.READ,
    scope=Scope.HR_READ,
)
async def get_leave_request(ctx: ToolContext, args: LeaveRequestArgs) -> LeaveRequestDetail:
    """Show one leave request by its code: dates, days, status and reason."""
    async with ctx.transaction() as session:
        row = await resolve_leave_request(session, args.request)
        request = await leave_requests.get_request(session, row.id)
    return LeaveRequestDetail(
        request=_request_line(request),
        employee=person(request.employee.name, request.employee.code),
        employee_code=request.employee.code,
        decided_on=human_date(request.decided_at.date()) if request.decided_at else None,
        reason=mark_untrusted(request.reason, DataKind.LEAVE_REASON),
    )


# preview_leave


class LeaveRangeArgs(ToolArgs):
    """Which leave, and from which half-day to which half-day."""

    leave_type: str = Field(min_length=2, max_length=5, description=CODE_DESCRIPTION)
    start_date: dt.date = Field(description="The first day of leave, YYYY-MM-DD.")
    end_date: dt.date = Field(description="The last day of leave, YYYY-MM-DD.")
    start_half: Half = Field(
        default=Half.FIRST, description="second to start after lunch on the first day."
    )
    end_half: Half = Field(
        default=Half.SECOND, description="first to end at lunch on the last day."
    )

    @field_validator("leave_type")
    @classmethod
    def _upper(cls, value: str) -> str:
        return value.upper()


class LeavePreview(ToolOutput):
    """What a leave request would cost and whom it would affect; nothing is written.

    Attributes:
        leave_type: The type, as "Casual leave (CL)".
        dates: The dates, with half days.
        days: Working days it takes.
        balance_before: What is available now: the balance less pending requests.
        pending_days: Days of other requests of the type still waiting.
        balance_after: What would be left.
        holidays_skipped: Holidays in the range, not counted.
        weekends_skipped: Weekend days in the range, not counted.
        overlaps: Codes of the asker's requests it would overlap.
        team_out: Teammates out on any of the dates.
        flags: What to know; the blocking ones start with "Blocked: ".
        can_apply: Whether it may be asked for as it is.
        owner_code: Whose leave.
    """

    leave_type: str
    dates: str
    days: str
    balance_before: str
    pending_days: str
    balance_after: str
    holidays_skipped: list[str]
    weekends_skipped: list[str]
    overlaps: list[str]
    team_out: list[AbsenceLine]
    flags: list[str]
    can_apply: bool
    owner_code: str

    def fact_lines(self) -> list[str]:
        """The cost, the balance, the days not counted, who else is out, and the flags."""
        lines = [
            f"{self.leave_type}, {self.dates}: {self.days} working days.",
            f"{self.leave_type} balance: {self.balance_before} days available now, "
            f"{self.balance_after} days after this request.",
        ]
        if self.holidays_skipped:
            lines.append(f"Holidays not counted: {joined(self.holidays_skipped)}.")
        if self.weekends_skipped:
            lines.append(f"Weekend days not counted: {joined(self.weekends_skipped)}.")
        lines += [f"Also out in your team: {absence.line()}" for absence in self.team_out]
        lines += [f"Warning: {flag}" for flag in self.flags]
        lines.append(
            "It can be asked for as it is."
            if self.can_apply
            else "It cannot be asked for as it is."
        )
        return lines

    def named_codes(self) -> list[str]:
        """Teammates who are out."""
        return [absence.code for absence in self.team_out]

    def private_codes(self) -> list[str]:
        """The asker's balance."""
        return [self.owner_code]


@tool(
    name="preview_leave",
    specialist=Specialist.TIME,
    permission=Permission.LEAVE_APPLY,
    effect=Effect.READ,
    scope=Scope.HR_READ,
)
async def preview_leave(ctx: ToolContext, args: LeaveRangeArgs) -> LeavePreview:
    """Work out what leave would cost: working days, balance after, who else is out, and flags."""
    async with ctx.transaction() as session:
        checked = await _leave_preview(session, ctx, args)
        me = await own_card(session, ctx)
    leave_type, preview = checked
    return LeavePreview(
        leave_type=leave_type,
        dates=leave_dates(args.start_date, args.end_date, args.start_half, args.end_half),
        days=number(preview.days),
        balance_before=number(preview.balance_before - preview.pending_days),
        pending_days=number(preview.pending_days),
        balance_after=number(preview.balance_after),
        holidays_skipped=[human_date(day) for day in preview.holidays_skipped],
        weekends_skipped=[human_date(day) for day in preview.weekends_skipped],
        overlaps=[leave.code for leave in preview.overlaps_own],
        team_out=[absence_line(absence) for absence in preview.team_out],
        flags=_flag_words(preview),
        can_apply=preview.can_apply,
        owner_code=me.code,
    )


async def _leave_preview(
    session: AsyncSession, ctx: ToolContext, args: LeaveRangeArgs
) -> tuple[str, Preview]:
    """Return the leave type's label and the domain's preview of the asker's leave."""
    leave_type = await resolve_leave_type(session, args.leave_type)
    preview = await leave_requests.preview(
        session,
        ctx.principal,
        LeaveRange(
            leave_type_id=leave_type.id,
            start_date=args.start_date,
            end_date=args.end_date,
            start_half=args.start_half,
            end_half=args.end_half,
        ),
    )
    return f"{leave_type.name} ({leave_type.code})", preview


def _flag_words(preview: Preview) -> list[str]:
    """Return the preview's flags in words, the blocking ones marked as such."""
    words = []
    for flag in preview.flags:
        text = FLAG_WORDS[flag]
        if flag is PreviewFlag.OVERLAPS_OWN and preview.overlaps_own:
            text = f"the dates overlap {', '.join(leave.code for leave in preview.overlaps_own)}"
        words.append(blocked(text) if flag in BLOCKING_FLAGS else text)
    return words


# request_leave


class RequestLeaveArgs(LeaveRangeArgs):
    """The arguments of `request_leave`."""

    reason: str = Field(
        min_length=3, max_length=NOTE_MAX, description="Why, for the approver, in a few words."
    )


async def preview_request_leave(ctx: ToolContext, args: RequestLeaveArgs) -> ActionPreview:
    """Return what asking for this leave would change: days, balance, who else is out, flags."""
    async with ctx.transaction() as session:
        label, preview = await _leave_preview(session, ctx, args)
    type_name = label.rsplit(" (", 1)[0]
    span = leave_dates(args.start_date, args.end_date, args.start_half, args.end_half)
    available = preview.balance_before - preview.pending_days
    notes = [f"Also out: {absence_line(absence).line()}" for absence in preview.team_out]
    if preview.pending_days:
        notes.append(f"{days(preview.pending_days)} of {type_name} already wait for a decision.")
    notes += [f"Holiday, not counted: {human_date(day)}" for day in preview.holidays_skipped]
    notes.append(f"Reason: {args.reason}")
    return ActionPreview(
        title=f"{type_name}, {span}, {days(preview.days)}",
        rows=[
            PreviewRow(label="Leave type", after=label),
            PreviewRow(label="Dates", after=span),
            PreviewRow(label="Working days", after=number(preview.days)),
            PreviewRow(
                label=f"{type_name} balance",
                before=days(available),
                after=days(preview.balance_after),
            ),
        ],
        flags=_flag_words(preview),
        notes=notes,
    )


def request_leave_risk(preview: ActionPreview) -> Risk:
    """Low, unless the preview is blocked or the balance would go below zero."""
    negative = FLAG_WORDS[PreviewFlag.NEGATIVE_BALANCE] in preview.flags
    return Risk.MEDIUM if negative or blocking_flags(preview) else Risk.LOW


@tool(
    name="request_leave",
    specialist=Specialist.TIME,
    permission=Permission.LEAVE_APPLY,
    effect=Effect.WRITE,
    scope=Scope.HR_WRITE,
    preview=preview_request_leave,
    risk=request_leave_risk,
)
async def request_leave(ctx: ToolContext, args: RequestLeaveArgs) -> ProposedAction:
    """Propose a leave request for you; it is sent only after you approve it."""
    return await propose(ctx, "request_leave", args)


# cancel_leave_request


async def preview_cancel_leave(ctx: ToolContext, args: LeaveRequestArgs) -> ActionPreview:
    """Return what cancelling one of the asker's own requests would change."""
    async with ctx.transaction() as session:
        row = await resolve_leave_request(session, args.request)
        if row.employee_id != ctx.principal.employee_id:
            # The assistant cancels only the asker's own leave.
            raise not_found()
        request = await leave_requests.get_request(session, row.id)
    line = _request_line(request)
    rows = [
        PreviewRow(label="Request", after=f"{line.code}: {line.leave_type}, {line.dates}"),
        PreviewRow(label="Status", before=line.status, after=RequestStatus.CANCELLED.value),
    ]
    if request.status is RequestStatus.APPROVED:
        rows.append(PreviewRow(label="Days back to your balance", after=number(request.days)))
    flags = []
    if request.status not in (RequestStatus.PENDING, RequestStatus.APPROVED):
        flags.append(blocked(f"{line.code} is already {request.status.value}"))
    elif request.status is RequestStatus.APPROVED and request.start_date <= ctx.today:
        flags.append(blocked("the leave has started; withdraw the rest of it on the Leave page"))
    return ActionPreview(
        title=f"Cancel {line.code}, {line.leave_type.rsplit(' (', 1)[0]}, {line.dates}",
        rows=rows,
        flags=flags,
        notes=[],
    )


def cancel_leave_risk(preview: ActionPreview) -> Risk:
    """Cancelling leave is always worth a second look."""
    del preview
    return Risk.MEDIUM


@tool(
    name="cancel_leave_request",
    specialist=Specialist.TIME,
    permission=Permission.LEAVE_APPLY,
    effect=Effect.WRITE,
    scope=Scope.HR_WRITE,
    preview=preview_cancel_leave,
    risk=cancel_leave_risk,
)
async def cancel_leave_request(ctx: ToolContext, args: LeaveRequestArgs) -> ProposedAction:
    """Propose cancelling one of your leave requests; it is cancelled only after you approve."""
    return await propose(ctx, "cancel_leave_request", args)
