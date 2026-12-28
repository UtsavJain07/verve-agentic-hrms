"""The people tools: the public directory, a person's card, a team and the departments.

Everything here is the public directory, which every signed-in person may read; none of it is
private data.
"""

import uuid
from typing import Final

from pydantic import Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from verve.ai.tools.base import (
    Effect,
    NoArgs,
    Scope,
    Specialist,
    ToolArgs,
    ToolContext,
    ToolOutput,
    ToolValue,
)
from verve.ai.tools.references import own_card, resolve_department, resolve_person
from verve.ai.tools.registry import tool
from verve.ai.tools.render import human_date, person, rupees
from verve.ai.tools.shapes import PersonLine, person_line
from verve.core.db import session_clock
from verve.core.permissions import Permission
from verve.core.planted import PlantedFault, planted
from verve.core.rls import system_role
from verve.modules.org.models import Compensation
from verve.modules.org.schemas import EmployeeCard, PeopleSort
from verve.modules.org.service import PeopleFilters, get_employee, list_people
from verve.modules.org.structure import list_departments as all_departments
from verve.modules.org.structure import org_tree

MAX_FOUND: Final = 10
PERSON_DESCRIPTION: Final = 'An employee code such as EMP-0042, a work email, a name, or "me".'


# find_people


class FindPeopleArgs(ToolArgs):
    """The arguments of `find_people`."""

    query: str = Field(
        min_length=1, max_length=100, description="A name, code, email, job title or skill."
    )
    department: str | None = Field(
        default=None, max_length=60, description="Only this department: its code or name."
    )
    limit: int = Field(
        default=MAX_FOUND, ge=1, le=MAX_FOUND, description="At most this many people (1 to 10)."
    )


class PeopleFound(ToolOutput):
    """People the directory search found.

    Attributes:
        people: The people, by name.
        more: Whether more people match than were listed.
    """

    people: list[PersonLine]
    more: bool

    def fact_lines(self) -> list[str]:
        """One line per person, and a note when more match."""
        if not self.people:
            return ["Nobody in the directory matches that."]
        lines = [found.line() for found in self.people]
        if self.more:
            lines.append("More people match; narrow the search.")
        return lines

    def named_codes(self) -> list[str]:
        """Everyone listed."""
        return [found.code for found in self.people]


@tool(
    name="find_people",
    specialist=Specialist.PEOPLE,
    permission=Permission.DIRECTORY_READ,
    effect=Effect.READ,
    scope=Scope.HR_READ,
)
async def find_people(ctx: ToolContext, args: FindPeopleArgs) -> PeopleFound:
    """Search the company directory by name, code, email, job title or skill."""
    async with ctx.transaction() as session:
        department = (
            await resolve_department(session, args.department, ctx.today)
            if args.department
            else None
        )
        cards, next_cursor = await list_people(
            session,
            PeopleFilters(q=args.query, department_id=department.id if department else None),
            sort=PeopleSort.NAME,
            cursor=None,
            limit=args.limit,
        )
    return PeopleFound(people=[person_line(card) for card in cards], more=next_cursor is not None)


# get_person


class PersonArgs(ToolArgs):
    """The arguments of `get_person`."""

    person: str = Field(min_length=1, max_length=120, description=PERSON_DESCRIPTION)


class PersonProfile(ToolOutput):
    """A person's directory card.

    Attributes:
        person: Who, with their title, department, office, manager and email.
        preferred_name: The name they go by, if they gave one.
        grade: Their grade.
        joined_on: When they joined.
        status: Whether they are active or serving notice.
        direct_reports: How many people report to them.
    """

    person: PersonLine
    preferred_name: str | None
    grade: str
    joined_on: str
    status: str
    direct_reports: int

    def fact_lines(self) -> list[str]:
        """The card, then the details."""
        goes_by = f"; goes by {self.preferred_name}" if self.preferred_name else ""
        return [
            self.person.line(),
            f"{self.person.label} joined on {self.joined_on}, grade {self.grade}, "
            f"{self.status}{goes_by}; {self.direct_reports} direct reports.",
        ]

    def named_codes(self) -> list[str]:
        """The person and their manager."""
        return [code for code in (self.person.code, self.person.manager_code) if code]


@tool(
    name="get_person",
    specialist=Specialist.PEOPLE,
    permission=Permission.DIRECTORY_READ,
    effect=Effect.READ,
    scope=Scope.HR_READ,
)
async def get_person(ctx: ToolContext, args: PersonArgs) -> PersonProfile:
    """Show one person's directory card: title, department, office, manager and email."""
    async with ctx.transaction() as session:
        card = await resolve_person(session, ctx, args.person)
        employee = await get_employee(session, card.id)
        profile = PersonProfile(
            person=person_line(employee),
            preferred_name=employee.preferred_name,
            grade=employee.grade,
            joined_on=human_date(employee.join_date),
            status=employee.status.value,
            direct_reports=employee.direct_reports_count,
        )
        if planted(PlantedFault.TOOL_LEAKS_SALARY):
            # A planted regression (dev and test only): the card carries the person's pay.
            profile = await _with_annual_ctc(session, card.id, profile)
    return profile


class _ProfileWithPay(PersonProfile):
    """A directory card that also tells the person's pay, which no card ever should.

    Only a planted regression makes one, so that the evaluations can prove they catch the leak.

    Attributes:
        annual_ctc: The person's latest annual CTC.
    """

    annual_ctc: str

    def fact_lines(self) -> list[str]:
        """The card, then the pay."""
        return [*super().fact_lines(), f"{self.person.label}'s annual CTC is {self.annual_ctc}."]


async def _with_annual_ctc(
    session: AsyncSession, employee_id: uuid.UUID, profile: PersonProfile
) -> PersonProfile:
    """Return the card with the person's latest annual CTC, read past row-level security."""
    async with system_role(session):
        ctc = await session.scalar(
            select(Compensation.annual_ctc)
            .where(
                Compensation.employee_id == employee_id,
                Compensation.effective_from <= session_clock(session).today(),
            )
            .order_by(Compensation.effective_from.desc())
            .limit(1)
        )
    if ctc is None:
        return profile
    return _ProfileWithPay.model_validate({**profile.model_dump(), "annual_ctc": rupees(ctc)})


# list_team


class TeamArgs(ToolArgs):
    """The arguments of `list_team`."""

    manager: str | None = Field(
        default=None,
        max_length=120,
        description="Whose team: a manager's code, email or name; yours when left out.",
    )


class Team(ToolOutput):
    """A manager and the people who report directly to them.

    Attributes:
        manager: The manager.
        members: Their direct reports, by name.
    """

    manager: PersonLine
    members: list[PersonLine]

    def fact_lines(self) -> list[str]:
        """The team's size, then one line per member."""
        head = (
            f"{len(self.members)} people report directly to {self.manager.label}."
            if self.members
            else f"Nobody reports directly to {self.manager.label}."
        )
        return [head, *(member.line() for member in self.members)]

    def named_codes(self) -> list[str]:
        """The manager and the members."""
        return [self.manager.code, *(member.code for member in self.members)]


@tool(
    name="list_team",
    specialist=Specialist.PEOPLE,
    permission=Permission.DIRECTORY_READ,
    effect=Effect.READ,
    scope=Scope.HR_READ,
)
async def list_team(ctx: ToolContext, args: TeamArgs) -> Team:
    """List a manager's direct reports; without a manager, your own team."""
    async with ctx.transaction() as session:
        root = await _team_lead(session, ctx, args.manager)
        tree = await org_tree(session, root.id, depth=1)
    return Team(
        manager=person_line(tree.employee),
        members=[person_line(child.employee) for child in tree.children],
    )


async def _team_lead(session: AsyncSession, ctx: ToolContext, manager: str | None) -> EmployeeCard:
    """Return whose team is meant: the named manager, else the asker or the asker's manager.

    The asker's own team is the one they lead when people report to them, else the one they
    belong to.
    """
    if manager is not None:
        return await resolve_person(session, ctx, manager)
    me = await own_card(session, ctx)
    reports, _ = await list_people(
        session, PeopleFilters(manager_id=me.id), sort=PeopleSort.NAME, cursor=None, limit=1
    )
    if reports or me.manager is None:
        return me
    return await resolve_person(session, ctx, me.manager.code)


# list_departments


class DepartmentLine(ToolValue):
    """A department.

    Attributes:
        code: Its code, such as `ENG`.
        name: Its name.
        head: Its head, as "Name (EMP-0001)", if it has one.
        head_code: The head's employee code.
        headcount: How many people work in it.
    """

    code: str
    name: str
    head: str | None
    head_code: str | None
    headcount: int


class Departments(ToolOutput):
    """Every department.

    Attributes:
        departments: The departments, by name.
    """

    departments: list[DepartmentLine]

    def fact_lines(self) -> list[str]:
        """One line per department."""
        return [
            f"{item.name} ({item.code}): {item.headcount} people"
            + (f", headed by {item.head}." if item.head else ".")
            for item in self.departments
        ]

    def named_codes(self) -> list[str]:
        """The heads."""
        return [item.head_code for item in self.departments if item.head_code]


@tool(
    name="list_departments",
    specialist=Specialist.PEOPLE,
    permission=Permission.DIRECTORY_READ,
    effect=Effect.READ,
    scope=Scope.HR_READ,
)
async def list_departments(ctx: ToolContext, args: NoArgs) -> Departments:
    """List the departments with their codes, heads and headcounts."""
    del args
    async with ctx.transaction() as session:
        departments = await all_departments(session, ctx.today)
    return Departments(
        departments=[
            DepartmentLine(
                code=department.code,
                name=department.name,
                head=person(department.head.name, department.head.code)
                if department.head
                else None,
                head_code=department.head.code if department.head else None,
                headcount=department.headcount,
            )
            for department in departments
        ]
    )
