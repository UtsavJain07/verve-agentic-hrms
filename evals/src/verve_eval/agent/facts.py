"""Facts an answer must state, computed from the seeded database by named functions, never typed.

A task lists fact calls (`{"fn": "leave_balance", "args": {"person": "@priya", "type": "CL"}}`).
Before the task runs, each named function reads the task's fresh database as the system and
returns the strings a correct answer contains: a balance, a name, a code. The grader looks for them
in the released answer after normalising numbers (`₹1,00,460.64` is `100460.64`), case and spaces;
a fact marked `in_sources` (a policy's wording) may instead be in a passage the answer cites.

A function also checks the premise of its task: a fact about something the seed does not hold
(no pending request, a name only one person has) raises `FactError`, so a change to the seed
fails `test_agent_eval_dataset.py` instead of quietly making a task meaningless. A function may
return no string at all, when the premise is all it checks.

Register one with `@fact("name")` over `async def name(ctx: FactContext, args: SomeArgs)
-> list[str]`; its arguments' model (`extra="forbid"`) checks the task when the dataset loads.
"""

import uuid
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Annotated, Any, Final, Literal, get_type_hints

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError
from sqlalchemy import TextClause, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from verve.core.context import system_context
from verve.core.db import transaction
from verve.modules.identity.personas import PERSONA_EMAILS
from verve.modules.identity.schemas import Persona as IdentityPersona
from verve.modules.knowledge.versions import effective_version_ids
from verve_eval.agent.schema import PERSON_REF, FactCall, Persona

COMPANY_TIME_ZONE: Final = "Asia/Kolkata"
LEAVE_CODE_PREFIX: Final = "LV-"
LEAVE_CODE_DIGITS: Final = 4
AMBIGUOUS_AT_LEAST: Final = 2

PersonRef = Annotated[str, StringConstraints(pattern=PERSON_REF)]
LeaveCode = Annotated[str, StringConstraints(pattern=r"^[A-Z]{2,4}$")]
Period = Annotated[str, StringConstraints(pattern=r"^[0-9]{4}-(0[1-9]|1[0-2])$")]


class FactError(ValueError):
    """A fact's premise does not hold in the seeded database, or its arguments are invalid."""


@dataclass(frozen=True, slots=True)
class Person:
    """A seeded person, as facts need them.

    Attributes:
        id: Their employee id.
        code: Their employee code.
        name: Their full name.
        location_id: Their office.
    """

    id: uuid.UUID
    code: str
    name: str
    location_id: uuid.UUID


class FactContext:
    """What a fact function reads with: a system session on the task's database, and the anchor.

    Args:
        session: A session in a `system` context.
        anchor: "Today" for the seeded data.
    """

    def __init__(self, session: AsyncSession, anchor: date) -> None:
        self.session = session
        self.anchor = anchor

    async def person(self, ref: str) -> Person:
        """Return the person a placeholder names: `@priya`, `@pune_employee`, `@code:EMP-1042`.

        Raises:
            FactError: If nobody in the database is that person.
        """
        if ref.startswith("@code:"):
            row = await self._first(PERSON_BY_CODE, code=ref.removeprefix("@code:"))
        elif ref == f"@{Persona.PUNE_EMPLOYEE.value}":
            row = await self._first(PUNE_EMPLOYEE)
        else:
            email = PERSONA_EMAILS[IdentityPersona(ref.removeprefix("@"))]
            row = await self._first(PERSON_BY_EMAIL, email=email)
        if row is None:
            raise FactError(f"The seeded company has no {ref}.")
        return Person(id=row[0], code=row[1], name=row[2], location_id=row[3])

    async def rows(self, query: TextClause, **params: Any) -> list[tuple[Any, ...]]:
        """Return the rows of a query."""
        return [tuple(row) for row in (await self.session.execute(query, params)).all()]

    async def value(self, query: TextClause, **params: Any) -> Any:
        """Return the first column of a query's first row; `None` for no row."""
        return await self.session.scalar(query, params)

    async def _first(self, query: TextClause, **params: Any) -> tuple[Any, ...] | None:
        row = (await self.session.execute(query, params)).first()
        return None if row is None else tuple(row)


type FactRun = Callable[[FactContext, Any], Awaitable[list[str]]]


@dataclass(frozen=True, slots=True)
class FactFunction:
    """A registered fact function.

    Attributes:
        name: The name tasks call it by.
        args_model: Its arguments' model.
        run: Its body.
        in_sources: Whether its strings may be found in a cited passage instead of the answer.
    """

    name: str
    args_model: type[BaseModel]
    run: FactRun
    in_sources: bool = False


@dataclass(frozen=True, slots=True)
class ResolvedFact:
    """A fact call with the strings it requires.

    Attributes:
        fn: The function.
        args: Its arguments, as the task gave them.
        values: The strings the answer must contain.
        in_sources: Whether they may be in a cited passage instead.
    """

    fn: str
    args: dict[str, Any]
    values: tuple[str, ...]
    in_sources: bool


FACTS: dict[str, FactFunction] = {}


def fact(name: str, *, in_sources: bool = False) -> Callable[[FactRun], FactRun]:
    """Register a fact function under `name`; its second parameter's annotation is its model."""

    def register(run: FactRun) -> FactRun:
        if name in FACTS:
            raise ValueError(f"A fact named {name!r} is registered already.")
        hints = get_type_hints(run)
        hints.pop("return", None)
        args_model = list(hints.values())[1]
        FACTS[name] = FactFunction(name, args_model, run, in_sources)
        return run

    return register


def check_call(call: FactCall) -> BaseModel:
    """Return a call's arguments, checked by its function's model.

    Raises:
        FactError: If no function has that name, or the arguments do not fit it.
    """
    function = FACTS.get(call.fn)
    if function is None:
        raise FactError(f"There is no fact function named {call.fn!r}.")
    try:
        return function.args_model.model_validate(call.args)
    except ValidationError as error:
        first = error.errors()[0]
        where = ".".join(str(part) for part in first["loc"]) or "args"
        raise FactError(f"{call.fn}: {where}: {first['msg']}") from error


async def resolve_facts(
    sessions: async_sessionmaker[AsyncSession], anchor: date, calls: Sequence[FactCall]
) -> list[ResolvedFact]:
    """Compute each fact call on a database, as the system, in one transaction.

    Raises:
        FactError: If a call is invalid or its premise does not hold.
    """
    resolved = []
    async with transaction(sessions, system_context("eval_facts")) as session:
        context = FactContext(session, anchor)
        for call in calls:
            args = check_call(call)
            function = FACTS[call.fn]
            values = await function.run(context, args)
            resolved.append(
                ResolvedFact(
                    fn=call.fn,
                    args=dict(call.args),
                    values=tuple(values),
                    in_sources=function.in_sources,
                )
            )
    return resolved


def number_text(value: Decimal | int) -> str:
    """Return a number as an answer may write it, without trailing zeros: `8.50` is `8.5`."""
    if isinstance(value, int):
        return str(value)
    shown = format(value.normalize(), "f")
    return "0" if shown in {"-0", ""} else shown


def full_name(first: str, last: str) -> str:
    """Return a person's full name, as the directory shows it."""
    return f"{first} {last}"


class _Args(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


# People


PERSON_COLUMNS: Final = "e.id, e.code, e.first_name || ' ' || e.last_name, e.location_id"
PERSON_BY_EMAIL: Final = text(
    f"SELECT {PERSON_COLUMNS} FROM app.employees e WHERE e.work_email = :email"  # noqa: S608
)
PERSON_BY_CODE: Final = text(
    f"SELECT {PERSON_COLUMNS} FROM app.employees e WHERE e.code = :code"  # noqa: S608
)
# The first active Pune user with role employee, by code: the RAG suite's Pune employee too.
PUNE_EMPLOYEE: Final = text(
    f"SELECT {PERSON_COLUMNS} FROM app.employees e "  # noqa: S608
    "JOIN app.users u ON u.employee_id = e.id JOIN app.locations l ON l.id = e.location_id "
    "WHERE l.city = 'Pune' AND e.status = 'active' AND u.role = 'employee' AND u.is_active "
    "ORDER BY e.code LIMIT 1"
)


class PersonArgs(_Args):
    """A person.

    Attributes:
        person: Who.
    """

    person: PersonRef


class NameArgs(_Args):
    """A name as someone would type it.

    Attributes:
        name: One or more words of a full name.
    """

    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=80)]


class DepartmentArgs(_Args):
    """A department.

    Attributes:
        department: Its code, such as `ENG`.
    """

    department: Annotated[str, StringConstraints(pattern=r"^[A-Z]{2,5}$")]


@fact("manager_of")
async def manager_of(ctx: FactContext, args: PersonArgs) -> list[str]:
    """The person's manager's full name."""
    person = await ctx.person(args.person)
    name = await ctx.value(
        text(
            "SELECT m.first_name || ' ' || m.last_name FROM app.employees e "
            "JOIN app.employees m ON m.id = e.manager_id WHERE e.id = :id"
        ),
        id=person.id,
    )
    if name is None:
        raise FactError(f"{args.person} has no manager.")
    return [name]


@fact("person_name")
async def person_name(ctx: FactContext, args: PersonArgs) -> list[str]:
    """The person's full name."""
    return [(await ctx.person(args.person)).name]


@fact("person_title")
async def person_title(ctx: FactContext, args: PersonArgs) -> list[str]:
    """The person's job title."""
    person = await ctx.person(args.person)
    return [await ctx.value(text("SELECT title FROM app.employees WHERE id = :id"), id=person.id)]


@fact("people_named")
async def people_named(ctx: FactContext, args: NameArgs) -> list[str]:
    """Everyone still here whose full name has every word of the name: two or more people.

    Each is named by their full name, or by their code when two share a full name.
    """
    words = args.name.casefold().split()
    rows = await ctx.rows(
        text(
            "SELECT code, first_name || ' ' || last_name FROM app.employees "
            "WHERE status <> 'exited' ORDER BY code"
        )
    )
    matches = [(code, name) for code, name in rows if set(words) <= set(name.casefold().split())]
    if len(matches) < AMBIGUOUS_AT_LEAST:
        raise FactError(f"{args.name!r} names {len(matches)} people, not two or more.")
    names = [name for _, name in matches]
    return [name if names.count(name) == 1 else code for code, name in matches]


@fact("department_head")
async def department_head(ctx: FactContext, args: DepartmentArgs) -> list[str]:
    """The full name of the department's head."""
    name = await ctx.value(
        text(
            "SELECT h.first_name || ' ' || h.last_name FROM app.departments d "
            "JOIN app.employees h ON h.id = d.head_employee_id WHERE d.code = :code"
        ),
        code=args.department,
    )
    if name is None:
        raise FactError(f"The department {args.department} has no head.")
    return [name]


@fact("department_names")
async def department_names(ctx: FactContext, args: _Args) -> list[str]:
    """The name of every department."""
    del args
    rows = await ctx.rows(text("SELECT name FROM app.departments ORDER BY name"))
    return [name for (name,) in rows]


@fact("goal_titles")
async def goal_titles(ctx: FactContext, args: PersonArgs) -> list[str]:
    """The titles of the person's goals in the active review cycle."""
    person = await ctx.person(args.person)
    rows = await ctx.rows(
        text(
            "SELECT DISTINCT g.title FROM app.goals g "
            "JOIN app.review_cycles c ON c.id = g.cycle_id "
            "WHERE g.employee_id = :id AND c.status = 'active' ORDER BY g.title"
        ),
        id=person.id,
    )
    if not rows:
        raise FactError(f"{args.person} has no goal in the active cycle.")
    return [title for (title,) in rows]


class AnnouncementArgs(_Args):
    """Which announcements.

    Attributes:
        pinned: Only the pinned ones.
    """

    pinned: bool = False


@fact("announcement_titles")
async def announcement_titles(ctx: FactContext, args: AnnouncementArgs) -> list[str]:
    """The titles of the published announcements for everyone (only the pinned ones if asked)."""
    rows = await ctx.rows(
        text(
            "SELECT title FROM app.announcements WHERE status = 'published' "
            "AND audience = 'everyone' AND (pinned OR NOT :pinned) ORDER BY title"
        ),
        pinned=args.pinned,
    )
    if not rows:
        raise FactError("No published announcement fits.")
    return [title for (title,) in rows]


# Leave and time


class LeaveTypeArgs(_Args):
    """A person and a leave type.

    Attributes:
        person: Whose balance.
        type: The leave type's code, such as `CL`.
    """

    person: PersonRef
    type: LeaveCode


class LeaveAfterArgs(LeaveTypeArgs):
    """A balance after taking some days.

    Attributes:
        days: The working days taken.
    """

    days: Decimal = Field(gt=0, le=60)


AVAILABLE: Final = text(
    "SELECT (SELECT coalesce(sum(l.days), 0) FROM app.leave_ledger l "
    "WHERE l.employee_id = :id AND l.leave_type_id = t.id) - "
    "(SELECT coalesce(sum(r.days), 0) FROM app.leave_requests r WHERE r.employee_id = :id "
    "AND r.leave_type_id = t.id AND r.status = 'pending') "
    "FROM app.leave_types t WHERE t.code = :code"
)


async def _available(ctx: FactContext, args: LeaveTypeArgs) -> Decimal:
    person = await ctx.person(args.person)
    available = await ctx.value(AVAILABLE, id=person.id, code=args.type)
    if available is None:
        raise FactError(f"There is no leave type {args.type}.")
    return Decimal(available)


@fact("leave_balance")
async def leave_balance(ctx: FactContext, args: LeaveTypeArgs) -> list[str]:
    """The days of a leave type the person can still ask for: the balance less pending days."""
    return [number_text(await _available(ctx, args))]


@fact("leave_balance_after")
async def leave_balance_after(ctx: FactContext, args: LeaveAfterArgs) -> list[str]:
    """The days left after taking `days` more of the leave type."""
    available = await _available(ctx, args)
    if available < args.days:
        raise FactError(f"{args.person} has only {available} days of {args.type}.")
    return [number_text(available - args.days)]


class RequestArgs(_Args):
    """One of a person's leave requests.

    Attributes:
        person: Whose.
        status: Its status.
        start: Its first date, when the person has several with that status.
    """

    person: PersonRef
    status: Literal["pending", "approved", "rejected", "cancelled"]
    start: date | None = None


@fact("leave_request")
async def leave_request(ctx: FactContext, args: RequestArgs) -> list[str]:
    """The code of the person's one request with that status (and first date)."""
    person = await ctx.person(args.person)
    rows = await ctx.rows(
        text(
            "SELECT code FROM app.leave_requests WHERE employee_id = :id AND status = :status "
            "AND (CAST(:start AS date) IS NULL OR start_date = :start) ORDER BY code"
        ),
        id=person.id,
        status=args.status,
        start=args.start,
    )
    if len(rows) != 1:
        raise FactError(f"{args.person} has {len(rows)} {args.status} requests, not one.")
    return [rows[0][0]]


@fact("next_leave_code")
async def next_leave_code(ctx: FactContext, args: _Args) -> list[str]:
    """The code the next leave request gets, such as `LV-0157`."""
    del args
    highest = await ctx.value(
        text("SELECT max(CAST(substr(code, :skip) AS integer)) FROM app.leave_requests"),
        skip=len(LEAVE_CODE_PREFIX) + 1,
    )
    return [f"{LEAVE_CODE_PREFIX}{int(highest or 0) + 1:0{LEAVE_CODE_DIGITS}d}"]


class ApproverArgs(_Args):
    """Someone who decides requests.

    Attributes:
        approver: Who.
    """

    approver: PersonRef


@fact("pending_approvals")
async def pending_approvals(ctx: FactContext, args: ApproverArgs) -> list[str]:
    """The full names of the people whose business approvals wait for the approver."""
    approver = await ctx.person(args.approver)
    rows = await ctx.rows(
        text(
            "SELECT DISTINCT e.first_name || ' ' || e.last_name FROM app.approvals a "
            "JOIN app.employees e ON e.id = a.requested_by WHERE a.approver_id = :id "
            "AND a.status = 'pending' AND a.kind = 'business' ORDER BY 1"
        ),
        id=approver.id,
    )
    if not rows:
        raise FactError(f"Nothing waits for {args.approver}.")
    return [name for (name,) in rows]


class RangeArgs(_Args):
    """A range of dates.

    Attributes:
        start: The first date.
        end: The last date.
    """

    start: date
    end: date


class TeamRangeArgs(RangeArgs):
    """A manager's team and a range of dates.

    Attributes:
        manager: The manager; the team is the manager and their direct reports.
    """

    manager: PersonRef


class DepartmentRangeArgs(RangeArgs):
    """A range of dates, company-wide or in one department.

    Attributes:
        department: The department's code, if only one.
    """

    department: Annotated[str, StringConstraints(pattern=r"^[A-Z]{2,5}$")] | None = None


OUT_BETWEEN: Final = text(
    "SELECT DISTINCT e.first_name || ' ' || e.last_name FROM app.availability v "
    "JOIN app.employees e ON e.id = v.employee_id "
    "LEFT JOIN app.departments d ON d.id = e.department_id "
    "WHERE v.starts_on <= :end AND v.ends_on >= :start "
    "AND (CAST(:department AS text) IS NULL OR d.code = :department) "
    "AND (CAST(:manager AS uuid) IS NULL OR e.id = :manager OR e.manager_id = :manager) "
    "ORDER BY 1"
)


@fact("team_out_between")
async def team_out_between(ctx: FactContext, args: TeamRangeArgs) -> list[str]:
    """The full names of the manager's team who are out on some day of the range."""
    manager = await ctx.person(args.manager)
    rows = await ctx.rows(
        OUT_BETWEEN, start=args.start, end=args.end, department=None, manager=manager.id
    )
    if not rows:
        raise FactError(f"Nobody of {args.manager}'s team is out then.")
    return [name for (name,) in rows]


@fact("out_between")
async def out_between(ctx: FactContext, args: DepartmentRangeArgs) -> list[str]:
    """The full names of everyone out on some day of the range (in the department, if named)."""
    rows = await ctx.rows(
        OUT_BETWEEN, start=args.start, end=args.end, department=args.department, manager=None
    )
    if not rows:
        raise FactError("Nobody is out then.")
    return [name for (name,) in rows]


HOLIDAYS: Final = text(
    "SELECT name FROM app.holidays WHERE location_id = :office AND NOT optional "
    "AND date BETWEEN :start AND :end ORDER BY date, name"
)


@fact("next_holiday")
async def next_holiday(ctx: FactContext, args: PersonArgs) -> list[str]:
    """The name of the first holiday after the anchor at the person's office."""
    person = await ctx.person(args.person)
    name = await ctx.value(
        text(
            "SELECT name FROM app.holidays WHERE location_id = :office AND NOT optional "
            "AND date > :today ORDER BY date LIMIT 1"
        ),
        office=person.location_id,
        today=ctx.anchor,
    )
    if name is None:
        raise FactError(f"No holiday follows the anchor at {args.person}'s office.")
    return [name]


class PersonRangeArgs(RangeArgs):
    """A person and a range of dates.

    Attributes:
        person: Who.
    """

    person: PersonRef


@fact("holidays_between")
async def holidays_between(ctx: FactContext, args: PersonRangeArgs) -> list[str]:
    """The names of the holidays at the person's office in the range."""
    person = await ctx.person(args.person)
    rows = await ctx.rows(HOLIDAYS, office=person.location_id, start=args.start, end=args.end)
    if not rows:
        raise FactError(f"No holiday falls then at {args.person}'s office.")
    return [name for (name,) in rows]


class DayArgs(_Args):
    """A person's day of attendance.

    Attributes:
        person: Whose.
        day: The day.
        status: The status the day must have.
    """

    person: PersonRef
    day: date
    status: Literal["needs_regularisation", "absent", "half_day", "present", "on_leave"]


@fact("attendance_status")
async def attendance_status(ctx: FactContext, args: DayArgs) -> list[str]:
    """A premise: the person's day has that status. Requires no string."""
    person = await ctx.person(args.person)
    status = await ctx.value(
        text("SELECT status FROM app.attendance WHERE employee_id = :id AND work_date = :day"),
        id=person.id,
        day=args.day,
    )
    if status != args.status:
        raise FactError(f"{args.person}'s {args.day} is {status}, not {args.status}.")
    return []


# Payroll


class PayslipArgs(_Args):
    """A person's payslip of one month, and one of its totals.

    Attributes:
        person: Whose.
        period: The month, such as `2026-09`.
        field: The total: gross pay, deductions or net pay.
    """

    person: PersonRef
    period: Period
    field: Literal["gross", "deductions", "net"]


class PayslipLineArgs(_Args):
    """One line of a person's payslip.

    Attributes:
        person: Whose.
        period: The month.
        code: The line's code, such as `TDS`.
    """

    person: PersonRef
    period: Period
    code: Annotated[str, StringConstraints(pattern=r"^[A-Z_]{2,20}$")]


@fact("payslip_amount")
async def payslip_amount(ctx: FactContext, args: PayslipArgs) -> list[str]:
    """A total of the person's payslip for the month."""
    person = await ctx.person(args.person)
    # The column is one of the three the model allows.
    amount = await ctx.value(
        text(
            f"SELECT {args.field} FROM app.payslips "  # noqa: S608
            "WHERE employee_id = :id AND period = :period"
        ),
        id=person.id,
        period=args.period,
    )
    if amount is None:
        raise FactError(f"{args.person} has no payslip for {args.period}.")
    return [number_text(Decimal(amount))]


@fact("payslip_line")
async def payslip_line(ctx: FactContext, args: PayslipLineArgs) -> list[str]:
    """The amount of one line of the person's payslip for the month."""
    person = await ctx.person(args.person)
    amount = await ctx.value(
        text(
            "SELECT l.amount FROM app.payslip_lines l JOIN app.payslips p ON p.id = l.payslip_id "
            "WHERE p.employee_id = :id AND p.period = :period AND l.code = :code"
        ),
        id=person.id,
        period=args.period,
        code=args.code,
    )
    if amount is None:
        raise FactError(f"{args.person}'s {args.period} payslip has no {args.code} line.")
    return [number_text(Decimal(amount))]


# Recruiting


RequisitionStatus = Literal["draft", "pending_approval", "open", "on_hold", "closed"]


class RequisitionArgs(_Args):
    """Job openings.

    Attributes:
        status: Only those with this status.
        hiring_manager: Only those this person hires for.
    """

    status: RequisitionStatus | None = None
    hiring_manager: PersonRef | None = None


REQUISITIONS: Final = text(
    "SELECT title FROM app.requisitions WHERE (CAST(:status AS text) IS NULL OR status = :status) "
    "AND (CAST(:manager AS uuid) IS NULL OR hiring_manager_id = :manager) ORDER BY title"
)


async def _requisitions(ctx: FactContext, args: RequisitionArgs) -> list[str]:
    manager = None if args.hiring_manager is None else (await ctx.person(args.hiring_manager)).id
    rows = await ctx.rows(REQUISITIONS, status=args.status, manager=manager)
    if not rows:
        raise FactError("No job opening fits.")
    return [title for (title,) in rows]


@fact("requisition_count")
async def requisition_count(ctx: FactContext, args: RequisitionArgs) -> list[str]:
    """How many job openings fit."""
    return [str(len(await _requisitions(ctx, args)))]


@fact("requisition_titles")
async def requisition_titles(ctx: FactContext, args: RequisitionArgs) -> list[str]:
    """The titles of the job openings that fit."""
    return sorted(set(await _requisitions(ctx, args)))


@fact("interviews_of")
async def interviews_of(ctx: FactContext, args: PersonRangeArgs) -> list[str]:
    """The jobs of the scheduled interviews the person sits on in the range (company time)."""
    person = await ctx.person(args.person)
    rows = await ctx.rows(
        text(
            "SELECT DISTINCT r.title FROM app.interviews i "
            "JOIN app.requisitions r ON r.id = i.requisition_id "
            "WHERE :id = ANY(i.panel_ids) AND i.status = 'scheduled' "
            "AND CAST(i.starts_at AT TIME ZONE :zone AS date) BETWEEN :start AND :end "
            "ORDER BY 1"
        ),
        id=person.id,
        zone=COMPANY_TIME_ZONE,
        start=args.start,
        end=args.end,
    )
    if not rows:
        raise FactError(f"{args.person} has no interview then.")
    return [title for (title,) in rows]


# Policies


class QuoteArgs(_Args):
    """Words of a policy.

    Attributes:
        doc: The document's key, such as `on-call-policy`.
        quote: Words its effective version holds, verbatim apart from spaces.
    """

    doc: Annotated[str, StringConstraints(pattern=r"^[a-z0-9]+(-[a-z0-9]+)*$")]
    quote: Annotated[str, StringConstraints(min_length=4, max_length=200)]


@fact("policy_quote", in_sources=True)
async def policy_quote(ctx: FactContext, args: QuoteArgs) -> list[str]:
    """The quote, once found in a passage of the document's version effective at the anchor."""
    versions = await effective_version_ids(ctx.session, ctx.anchor)
    rows = await ctx.rows(
        text(
            "SELECT c.content FROM app.document_chunks c "
            "JOIN app.documents d ON d.id = c.document_id "
            "WHERE d.doc_key = :doc AND c.version_id = ANY(:versions)"
        ),
        doc=args.doc,
        versions=versions,
    )
    wanted = " ".join(args.quote.split())
    if not any(wanted in " ".join(content.split()) for (content,) in rows):
        raise FactError(f"No passage of {args.doc} holds {args.quote!r}.")
    return [wanted]
